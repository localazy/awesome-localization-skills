#!/usr/bin/env python3
"""The one gate command: the tool tests, the repo checks, every skill's tests and every skill checked alone, in parallel.

  python3 tools/check.py                        # all five groups; exit 0 when every step passed
  python3 tools/check.py i18n-lint-catalogs     # only the skills and standalone steps of these skills
  python3 tools/check.py --only tool-tests,checks
  python3 tools/check.py --release              # then tools/release_check.py (it needs a clean, quiet tree)
  python3 tools/check.py --install              # then tools/check_install.py (npm and the network)
  python3 tools/check.py --py39                 # then tools/test_py39.sh (Docker)
  python3 tools/check.py --list                 # the steps and their commands; nothing runs
  python3 tools/check.py --jobs 1               # one step after the other, in list order (a timing test fails under load?)

Groups (each step is one child process; the table keeps this order):
  tool-tests  every tools/test_*.py, found by a glob, run with python3 -B -I -m unittest discover (a module that defines
              tests but never calls unittest.main() is still run); a module in which no test ran fails
  checks      lint-skillset (--strict --strict-except size), shared-copies, manifests, validate-skills, check-flags,
              ship-tree (tools/build_release.py --check: the tree an install carries)
  skills      each skill's tests: python3 tests/run.py <skill> (the tests live in tests/<skill>/, outside the skill folder);
              SKIP without tests/<skill>; FAIL when tests/run.py itself is missing
  standalone  each skill copied alone to one temp folder and its tests to another, every shipped module of the copy imported
              alone in a clean process, then the tests run against the copy (what check_standalone.py does)
  plugin      claude plugin validate . --strict; SKIP when `claude` is not on PATH
After the pool, one at a time: tree-clean (no __pycache__ or .pyc under skills/, shared/ or tests/ after the in-tree steps: a runner
that writes bytecode fails, whatever the number of jobs), then release-check (--release), install (--install), py39 (--py39).
Last, always: __pycache__ and *.pyc are removed under skills/, shared/, tests/ and tools/.

A child gets PYTHONDONTWRITEBYTECODE=1, and UPDATE_GOLDEN and REGEN_GOLDENS are removed from its environment: the gate never
rewrites a golden. On POSIX each step runs in its own process group; on a timeout, on Ctrl-C or on SIGTERM the whole group is
ended (SIGTERM, then SIGKILL after 5 s) and reaped, and a step whose leader finished while other processes of its group still
run has those ended too. A signal that arrives while a step is being started is acted on right after, with the step owned. A
gate started inside a step (a tool test runs nested gates) records the process groups of its own steps in the file named by
CHECK_PY_GROUPS, so the outer gate ends those groups too. After a group is ended the gate reads its output for at most 5 more
seconds; a process outside the group that still holds the pipe is left behind, and the step's output says so.
On Windows all of this is best effort: there are no process groups, only the direct child is killed, a grandchild may outlive
its step, and the time limit is not a promise (the gate may wait for a grandchild that holds the output, or leave it running).
Progress goes to stderr; the table, the notes (the lint's exempt warnings), the test counts and the summary line
(`passed=N failed=N skipped=N wall=S jobs=N`) go to stdout.

Exit codes: 0 every step passed or was skipped, 1 a step failed or timed out, 2 usage error, 130 interrupted.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import concurrent.futures
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import check_standalone  # noqa: E402

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
GROUPS = ("tool-tests", "checks", "skills", "standalone", "plugin")
TAIL = ("release-check", "install", "py39")
LINT_COMMAND = ("lint_skillset.py", "--strict", "--strict-except", "size")
CHECKS = (
    ("lint-skillset", LINT_COMMAND),
    ("shared-copies", ("sync_shared.py", "--check")),
    ("manifests", ("check_manifests.py",)),
    ("validate-skills", ("validate_skills.py",)),
    ("check-flags", ("check_flags.py",)),
    ("ship-tree", ("build_release.py", "--check")),
)
# A passing step may still have lines to show: the lint's warnings that --strict-except exempts.
NOTES = {"lint-skillset": lambda line: line.startswith("warn ")}
# Started first, so the longest steps do not end the run alone; the table keeps list order.
SLOW_FIRST = ("test_check", "i18n-extract-glossary", "standalone:i18n-extract-glossary", "i18n-lint-catalogs",
              "standalone:i18n-lint-catalogs")
GOLDEN_SWITCHES = ("UPDATE_GOLDEN", "REGEN_GOLDENS")
RAN_RX = re.compile(r"^Ran (\d+) tests?\b", re.M)
TAIL_LINES = 25
KILL_GRACE = 5.0
GROUPS_ENV = "CHECK_PY_GROUPS"     # files in which a gate records the process groups it starts (see Supervisor)
IN_TREE = ("tool-tests", "checks", "skills", "plugin")      # groups whose steps run in the checkout itself


class Step(object):
    """One planned step. kind: run (cmd in cwd), standalone (copy the skill, then run), skip or fail (decided at plan time)."""

    def __init__(self, name, group, kind, cmd=None, cwd=None, skill=None, reason=""):
        self.name, self.group, self.kind, self.cmd, self.cwd, self.skill, self.reason = name, group, kind, cmd, cwd, skill, reason
        self.status, self.seconds, self.tests, self.output, self.command = "SKIP", 0.0, None, "", ""


def skill_names(root):
    base = os.path.join(root, "skills")
    return sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []


def plan(root, groups, skills=None, tail=()):
    """The step list, in table order. `groups`: names from GROUPS; `skills`: restrict the skills and standalone groups;
    `tail`: names from TAIL (run after the pool). No side effect."""
    py = sys.executable
    steps = []
    if "tool-tests" in groups:
        for path in sorted(glob.glob(os.path.join(root, "tools", "test_*.py"))):
            cmd = [py, "-B", "-I", "-m", "unittest", "discover", "-s", os.path.dirname(path), "-p", os.path.basename(path)]
            steps.append(Step(os.path.basename(path)[:-3], "tool-tests", "run", cmd, root))
    if "checks" in groups:
        for name, words in CHECKS:
            steps.append(Step(name, "checks", "run", [py, "-I", os.path.join(root, "tools", words[0])] + list(words[1:]), root))
    names = [n for n in skill_names(root) if skills is None or n in skills]
    tests_root = os.path.join(root, "tests")
    runner = check_standalone.has_runner(root)
    if "skills" in groups:
        for n in names:
            if not check_standalone.has_tests(root, n):
                steps.append(Step(n, "skills", "skip", reason="no tests/%s folder" % n))
            elif not runner:
                steps.append(Step(n, "skills", "fail", reason=check_standalone.NO_RUNNER % n))
            else:
                steps.append(Step(n, "skills", "run", check_standalone.runner_command(tests_root, n, os.path.join(root, "skills", n)),
                                  root))
    if "standalone" in groups:
        for n in names:
            if not check_standalone.has_tests(root, n):
                steps.append(Step("standalone:" + n, "standalone", "skip", skill=n, reason="no tests/%s folder" % n))
            elif not runner:
                steps.append(Step("standalone:" + n, "standalone", "fail", skill=n, reason=check_standalone.NO_RUNNER % n))
            else:
                steps.append(Step("standalone:" + n, "standalone", "standalone", skill=n))
    if "plugin" in groups:
        if shutil.which("claude") is None:
            steps.append(Step("plugin-validate", "plugin", "skip", reason="claude not found"))
        else:
            steps.append(Step("plugin-validate", "plugin", "run", ["claude", "plugin", "validate", ".", "--strict"], root))
    if any(g in groups for g in IN_TREE):
        steps.append(Step("tree-clean", "after", "scan", reason="no __pycache__ or .pyc under skills/, shared/ or tests/ after the in-tree steps"))
    for name in TAIL:
        if name not in tail:
            continue
        if name == "release-check":
            steps.append(Step(name, "tail", "run", [py, os.path.join(root, "tools", "release_check.py")], root))
        elif name == "install":
            steps.append(Step(name, "tail", "run", [py, os.path.join(root, "tools", "check_install.py")], root))
        elif name == "py39":
            steps.append(Step(name, "tail", "run", ["bash", os.path.join(root, "tools", "test_py39.sh")], root))
    return steps


def show(cmd, root):
    """A command for the table and the JSON: paths relative to the root, python3 for this interpreter."""
    out = []
    for word in cmd or []:
        if word == sys.executable:
            word = "python3"
        elif word.startswith(root + os.sep):
            word = os.path.relpath(word, root)
        out.append(word)
    return " ".join(out)


def child_env():
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for name in GOLDEN_SWITCHES:
        env.pop(name, None)
    return env


def _read_groups(path):
    """The process groups recorded in a registry file and not yet released: lines `+PGID` and `-PGID`."""
    live = []
    try:
        with open(path, encoding="ascii") as fh:
            for line in fh:
                line = line.strip()
                if line[:1] in "+-" and line[1:].isdigit():
                    pgid = int(line[1:])
                    if line[0] == "+" and pgid not in live:
                        live.append(pgid)
                    elif line[0] == "-" and pgid in live:
                        live.remove(pgid)
    except OSError:
        pass
    return live


def _record_group(pgid, sign):
    """Tell every gate above this one (CHECK_PY_GROUPS) that this gate started (+) or reaped (-) the process group pgid."""
    for path in [p for p in os.environ.get(GROUPS_ENV, "").split(os.pathsep) if p]:
        try:
            with open(path, "a", encoding="ascii") as fh:
                fh.write("%s%d\n" % (sign, pgid))
        except OSError:
            pass


_DEFER = {"depth": 0, "pending": False}     # the main thread is starting and registering a step (see _on_signal)


def _on_signal(signum, frame):
    """SIGINT and SIGTERM in the main thread: raise KeyboardInterrupt. While the main thread starts and registers a step, the
    signal is only noted, and Supervisor.run raises it right after, when the step is owned and its cleanup path sees it."""
    if _DEFER["depth"]:
        _DEFER["pending"] = True
        return
    raise KeyboardInterrupt


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


class Supervisor(object):
    """Starts each step in its own process group and owns it: on a timeout, or on Ctrl-C or SIGTERM for every running step,
    the whole group gets SIGTERM, then SIGKILL after `grace` seconds, and is reaped before the step's temp folder is removed.
    The groups that a nested gate started inside the step (recorded in the step's CHECK_PY_GROUPS file) get the same.
    Without process groups (Windows) only the direct child is killed. Either way the output is read for at most `grace`
    seconds after that, so the time limit holds even when something outside the group keeps the pipe open."""

    def __init__(self, timeout, grace=KILL_GRACE, posix=None):
        self.timeout = timeout
        self.grace = grace
        self.posix = (os.name != "nt") if posix is None else posix
        self.lock = threading.Lock()
        self.running = {}            # proc -> its registry file
        self.stopping = False

    def end_group(self, proc, registry=None):
        if not self.posix:
            proc.kill()
            return
        nested = _read_groups(registry) if registry else []
        for pgid in [proc.pid] + nested:
            try:
                os.killpg(pgid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        deadline = time.time() + self.grace
        try:
            proc.wait(timeout=self.grace)
        except subprocess.TimeoutExpired:
            pass
        while any(_group_alive(g) for g in [proc.pid] + nested) and time.time() < deadline:
            time.sleep(0.05)              # the rest of the group, or a nested gate ending its own steps
        for pgid in [proc.pid] + nested:
            try:
                os.killpg(pgid, signal.SIGKILL)      # what is left: a process that ignored SIGTERM
            except (ProcessLookupError, PermissionError):
                pass

    def stop_all(self):
        with self.lock:
            self.stopping = True
            procs = list(self.running.items())
        for proc, registry in procs:
            self.end_group(proc, registry)

    def drain(self, proc):
        """The whole output of an ended step (communicate keeps what an earlier timed-out call read), waited for at most `grace`
        seconds. On POSIX the pipe is then closed. On Windows it is not: CPython's reader thread holds that stream, and closing
        it would wait for the thread; the thread is left behind (best effort)."""
        try:
            out, _ = proc.communicate(timeout=self.grace)
            return out or b"", ""
        except subprocess.TimeoutExpired as exc:
            if self.posix:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
                proc.wait()
                return (exc.output or b""), ("\n[tools/check.py] stopped reading after %ss: a process outside the step's process "
                                             "group still holds its output and may still run\n" % self.grace)
            try:
                proc.wait(timeout=self.grace)
            except subprocess.TimeoutExpired:
                pass
            return (exc.output or b""), ("\n[tools/check.py] stopped waiting after %ss (best effort without process groups: a "
                                         "grandchild may still hold the output and run)\n" % self.grace)

    def run(self, cmd, cwd, env):
        """Returns (status, output)."""
        fd, registry = tempfile.mkstemp(prefix="check-groups-")
        os.close(fd)
        step_env = dict(env)
        step_env[GROUPS_ENV] = os.pathsep.join([p for p in env.get(GROUPS_ENV, "").split(os.pathsep) if p] + [registry])
        main = threading.current_thread() is threading.main_thread()
        proc, note = None, ""
        try:
            if main:
                _DEFER["depth"] += 1          # a signal now is noted, not raised: the child must not start unowned
            try:
                with self.lock:
                    if self.stopping:
                        return "SKIP", "interrupted before it started"
                    proc = subprocess.Popen(cmd, cwd=cwd, env=step_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, start_new_session=self.posix)
                    self.running[proc] = registry
                    if self.posix:
                        _record_group(proc.pid, "+")
            finally:
                if main:
                    _DEFER["depth"] -= 1
            if main and _DEFER["pending"]:
                _DEFER["pending"] = False
                raise KeyboardInterrupt           # the signal that came while the step started, now that it is owned
            try:
                out, _ = proc.communicate(timeout=self.timeout)
                status = "PASS" if proc.returncode == 0 else "FAIL"
                if self.posix and _group_alive(proc.pid):
                    self.end_group(proc, registry)    # the leader finished, its group did not: end the rest before release
                    note = "\n[tools/check.py] the step left processes running in its process group; they were ended\n"
            except subprocess.TimeoutExpired:
                self.end_group(proc, registry)
                out, note = self.drain(proc)           # the whole output once: communicate keeps what it read before
                status = "TIMEOUT"
                note += "\n[tools/check.py] TIMEOUT after %ss: %s\n" % (self.timeout, "the process group was ended" if self.posix else
                                                                       "the direct child was killed (best effort)")
        except BaseException:                          # Ctrl-C or SIGTERM: end the step before giving up on it
            if proc is not None:
                self.end_group(proc, registry)
                self.drain(proc)
            raise
        finally:
            if proc is not None:
                with self.lock:
                    self.running.pop(proc, None)
                if self.posix:
                    _record_group(proc.pid, "-")
            try:
                os.remove(registry)
            except OSError:
                pass
        return status, (out or b"").decode("utf-8", "replace") + note


def execute(step, sup, root, env):
    start = time.time()
    step.command = show(step.cmd, root)
    try:
        _execute(step, sup, root, env)
    except Exception as exc:          # a step that cannot even start is a failed step, not a crash of the gate
        step.status, step.output = "FAIL", "[tools/check.py] the step could not run: %r" % (exc,)
    found = RAN_RX.findall(step.output)
    step.tests = sum(int(x) for x in found) if found else None
    if step.group == "tool-tests" and step.status in ("PASS", "FAIL") and not step.tests:
        # Python 3.9 exits 0 when discovery finds no test, 3.12 and later exit 5 (`NO TESTS RAN`): fail either way, with the reason
        step.status = "FAIL"
        step.output += "\n[tools/check.py] no test ran: a tool test module must define unittest.TestCase tests\n"
    step.seconds = time.time() - start
    return step


def bytecode_artifacts(root):
    """__pycache__ folders and .pyc files under skills/, shared/ and tests/ (relative paths)."""
    found = []
    for top in ("skills", "shared", "tests"):
        for dp, dn, fn in os.walk(os.path.join(root, top)):
            found += [os.path.relpath(os.path.join(dp, d), root) for d in dn if d == "__pycache__"]
            found += [os.path.relpath(os.path.join(dp, f), root) for f in fn if f.endswith(".pyc")]
            dn[:] = [d for d in dn if d != "__pycache__"]
    return sorted(found)


def _execute(step, sup, root, env):
    if step.kind == "skip":
        step.status, step.output = "SKIP", step.reason
    elif step.kind == "fail":
        step.status, step.output = "FAIL", step.reason
    elif step.kind == "run":
        step.status, step.output = sup.run(step.cmd, step.cwd, env)
    elif step.kind == "scan":
        found = bytecode_artifacts(root)
        step.status = "FAIL" if found else "PASS"
        step.output = ("bytecode written by an in-tree step (scripts must set sys.dont_write_bytecode = True):\n" + "\n".join(found)
                       if found else "")
    else:
        tmp = tempfile.mkdtemp(prefix="standalone-")
        try:
            cmd = check_standalone.stage(root, step.skill, tmp)
            step.command = "(skills/%s and its tests, copied apart) %s" % (step.skill, show(cmd, tmp))
            problems = check_standalone.import_problems(os.path.join(tmp, "s", step.skill))
            if problems:
                step.status, step.output = "FAIL", "\n".join(problems)
            else:
                step.status, step.output = sup.run(cmd, tmp, env)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)       # only after the group was reaped


def notes_of(step):
    keep = NOTES.get(step.name)
    return [l for l in step.output.splitlines() if keep(l)] if keep else []


def tail_of(step, verbose):
    lines = step.output.rstrip("\n").splitlines()
    return lines if verbose else lines[-TAIL_LINES:]


def clean_caches(root):
    for top in ("skills", "shared", "tests", "tools"):
        for dp, dn, fn in os.walk(os.path.join(root, top)):
            if "__pycache__" in dn:
                shutil.rmtree(os.path.join(dp, "__pycache__"), ignore_errors=True)
                dn.remove("__pycache__")
            for f in fn:
                if f.endswith(".pyc"):
                    try:
                        os.remove(os.path.join(dp, f))
                    except OSError:
                        pass


def run_steps(steps, jobs, sup, root, env, quiet):
    """The pool steps in parallel (slow steps first), then the tail steps one at a time, in list order."""
    pool = [s for s in steps if s.group not in ("after", "tail")]
    tail = [s for s in steps if s.group in ("after", "tail")]       # after: tree-clean; then the tail steps
    total, done = len(steps), [0]
    lock = threading.Lock()

    def finished(step):
        with lock:
            done[0] += 1
            if not quiet:
                print("[%d/%d] %s %s %.1fs" % (done[0], total, step.status, step.name, step.seconds), file=sys.stderr, flush=True)

    order = pool if jobs == 1 else sorted(pool, key=lambda s: (SLOW_FIRST.index(s.name) if s.name in SLOW_FIRST else len(SLOW_FIRST)))
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    try:
        futures = [ex.submit(execute, s, sup, root, env) for s in order]
        for fut in concurrent.futures.as_completed(futures):
            finished(fut.result())
    except KeyboardInterrupt:
        sup.stop_all()
        ex.shutdown(wait=True, cancel_futures=True)
        raise
    ex.shutdown(wait=True)
    for s in tail:                       # after every pool step was reaped: the tree is quiet; before the caches are removed
        finished(execute(s, sup, root, env))


def summary(steps, groups):
    counts = {}
    for g in ("tool-tests", "skills", "standalone"):
        if g in groups:
            counts[g] = sum(s.tests or 0 for s in steps if s.group == g)
    passed = sum(1 for s in steps if s.status == "PASS")
    failed = [s for s in steps if s.status in ("FAIL", "TIMEOUT")]
    skipped = sum(1 for s in steps if s.status == "SKIP")
    return counts, passed, failed, skipped


def print_text(steps, jobs, wall, groups, verbose):
    counts, passed, failed, skipped = summary(steps, groups)
    width = max([len(s.name) for s in steps] + [len("STEP")])
    print("%-8s %-11s %-*s %6s %8s" % ("STATUS", "GROUP", width, "STEP", "TESTS", "SECONDS"))
    for s in steps:
        extra = ("  " + s.output) if s.status == "SKIP" and s.output else ""
        print("%-8s %-11s %-*s %6s %8.1f%s" % (s.status, s.group, width, s.name, "-" if s.tests is None else s.tests, s.seconds, extra))
    for s in steps:
        notes = notes_of(s)
        if notes:
            print("notes: %s (%d)" % (s.name, len(notes)))
            for line in notes:
                print("    " + line)
    print("----")
    print("tests: " + (" ".join("%s=%d" % kv for kv in counts.items()) or "none"))
    print("passed=%d failed=%d skipped=%d wall=%.1fs jobs=%d" % (passed, len(failed), skipped, wall, jobs))
    if failed:
        print("failed: " + " ".join(s.name for s in failed))
        for s in failed:
            print("--- %s" % s.name)
            for line in tail_of(s, verbose):
                print("    " + line)


def print_json(steps, jobs, wall, groups, verbose):
    counts, passed, failed, skipped = summary(steps, groups)
    print(json.dumps({
        "jobs": jobs, "wall_seconds": round(wall, 1), "passed": passed, "failed": len(failed), "skipped": skipped, "tests": counts,
        "steps": [{"name": s.name, "group": s.group, "status": s.status, "seconds": round(s.seconds, 1), "tests": s.tests,
                   "command": s.command, "notes": notes_of(s),
                   "tail": tail_of(s, verbose) if s.status in ("FAIL", "TIMEOUT") else []} for s in steps],
    }, indent=2))


def default_jobs():
    return min(os.cpu_count() or 2, 8)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("skills", nargs="*", metavar="skill", help="run only the skills and standalone steps of these skills")
    ap.add_argument("--only", metavar="GROUPS", help="comma-separated groups: %s (default: all five)" % ",".join(GROUPS))
    ap.add_argument("--jobs", type=int, default=default_jobs(), help="parallel steps (default: min(cores, 8) = %(default)s); "
                                                                    "1 runs every step one after the other, in list order")
    ap.add_argument("--timeout", type=float, default=900, help="seconds per step (default 900); a longer step is TIMEOUT, a failure. "
                                                               "On Windows best effort only: the direct child is killed, a "
                                                               "grandchild may outlive the step or delay the gate")
    ap.add_argument("--release", action="store_true", help="after the pool: tools/release_check.py (needs a clean tree)")
    ap.add_argument("--install", action="store_true", help="after the pool: tools/check_install.py (npm and the network)")
    ap.add_argument("--py39", action="store_true", help="after the pool: tools/test_py39.sh (Docker)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--list", action="store_true", help="print every step with its group and command; run nothing")
    ap.add_argument("--verbose", action="store_true", help="print the whole output of a failed step (default: its last %d lines)" % TAIL_LINES)
    ap.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if not os.path.isdir(os.path.join(root, "skills")):
        print("error: no skills/ folder under %s" % root, file=sys.stderr)
        return 2
    if a.jobs < 1:
        print("error: --jobs must be 1 or more", file=sys.stderr)
        return 2
    groups = list(GROUPS)
    if a.only:
        groups = [g.strip() for g in a.only.split(",") if g.strip()]
        unknown = [g for g in groups if g not in GROUPS]
        if unknown or not groups:
            print("error: unknown group(s) %s; choose from %s" % (", ".join(unknown) or "(none)", ", ".join(GROUPS)), file=sys.stderr)
            return 2
    skills = None
    if a.skills:
        unknown = [n for n in a.skills if n not in skill_names(root)]
        if unknown:
            print("error: unknown skill(s) %s" % ", ".join(unknown), file=sys.stderr)
            return 2
        skills = set(a.skills)
        if a.only:
            other = [g for g in groups if g not in ("skills", "standalone")]
            if other:
                print("error: --only %s cannot run for single skills; with skill names use --only skills and/or standalone"
                      % ",".join(other), file=sys.stderr)
                return 2
        groups = [g for g in groups if g in ("skills", "standalone")]
    tail = [n for n, on in (("release-check", a.release), ("install", a.install), ("py39", a.py39)) if on]
    steps = plan(root, groups, skills, tail)
    if a.list:
        width = max([len(s.name) for s in steps] + [4])
        for s in steps:
            cmd = show(s.cmd, root) if s.kind == "run" else ("(skills/%s and its tests copied apart, then tests/run.py)" % s.skill
                                                             if s.kind == "standalone" else "(%s: %s)" % (s.kind, s.reason))
            print("%-11s %-*s %s" % (s.group, width, s.name, cmd))
        print("%d steps" % len(steps))
        return 0
    for name in GOLDEN_SWITCHES:
        if os.environ.get(name):
            print("%s is set: tools/check.py ignores it (update goldens by running one skill's runner by hand)" % name, file=sys.stderr)
    sup = Supervisor(a.timeout)
    if sup.posix:
        try:
            signal.signal(signal.SIGTERM, _on_signal)     # an outer gate ending this one: end our own steps first
            if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
                signal.signal(signal.SIGINT, _on_signal)  # Ctrl-C the same way (an inherited "ignore" is kept)
        except ValueError:
            pass                                          # not the main thread
    start = time.time()
    try:
        run_steps(steps, a.jobs, sup, root, child_env(), a.quiet)
    except KeyboardInterrupt:
        clean_caches(root)
        print("interrupted: every running step was ended", file=sys.stderr)
        return 130
    clean_caches(root)
    wall = time.time() - start
    (print_json if a.format == "json" else print_text)(steps, a.jobs, wall, groups, a.verbose)
    return 1 if any(s.status in ("FAIL", "TIMEOUT") for s in steps) else 0


if __name__ == "__main__":
    sys.exit(main())
