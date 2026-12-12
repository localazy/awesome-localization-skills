#!/usr/bin/env python3
"""Install the skills with the real installer, `npx skills`, and check what a user gets (needs npm and the network).

  python3 tools/check_install.py                         # list, install one skill alone, run its tests against the copy
  python3 tools/check_install.py --skill i18n-scan-patterns --installer skills@1.10.1 --format json
  python3 tools/check_install.py --keep                  # keep the temp folders and print their paths

Four checks, in temp folders outside the repository:
  list     in folder L: `npx --yes <installer> add <root> --list`; the skill rows of its "Available Skills" section (a bar
           and four spaces, then one name; ANSI sequences removed), whatever their family, are exactly the names of
           skills/catalog.json, each once
  install  in project folder P: `npx --yes <installer> add <root> --skill <NAME> -a claude-code --copy -y`; then
           P/.claude/skills holds exactly <NAME> (the selector was obeyed), nothing under P is a symbolic link and every
           installed path resolves inside P, every installed file is a regular file with a single hard link (a copy, not a
           symbolic or hard link into any file of the checkout), the installed files are exactly those of skills/<NAME> (without __pycache__)
           with the same bytes and, on POSIX, the same owner execute bit, the install holds no folder named tests and no
           test_*.py (the tests live in the repository's tests/<NAME>/ and are never installed), and P and the root do not
           contain each other
  tests    only when the install check passed (else SKIP: a link would let the tests write into the checkout): the
           repository's tests/run.py, tests/_kit/ and tests/<NAME>/ copied to a temp folder of their own and run against the
           installed copy (`run.py NAME --skill-dir P/.claude/skills/NAME`, tools/check_standalone.py); they must pass and
           report at least one test
  smoke    only when the install check passed, in clean processes (`python3 -I`, PYTHONPATH, PYTHONHOME and
           PYTHONSTARTUP removed) started in an empty temp folder: every installed scripts/*.py imports alone, and every one
           with a shebang, started with --help, ends without a traceback (exit 0, or 2 for a module that says it is a
           library) and writes nothing there; so a script that needs the test kit, the repository or a file named by a
           relative path fails here
The default skill, i18n-lint-catalogs, carries the vendored shared copies (cldr_plurals.py, tokens.py and the plural data
beside them) and has tests that start its script as a child process on fixtures: the hardest case of the set. The default
installer is `skills`, the newest release, because that is what a user's `npx skills add` runs.
DISABLE_TELEMETRY=1 and DO_NOT_TRACK=1 are set for the installer, so a test install is not counted.

Exit codes: 0 every check passed, 1 a check failed, 2 usage error, 3 npx is not on PATH (nothing ran).
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import check_standalone  # noqa: E402

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
DEFAULT_SKILL = "i18n-lint-catalogs"
DEFAULT_INSTALLER = "skills"
ANSI_RX = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SKILL_ROW_RX = re.compile("^" + chr(0x2502) + r" {4}(\S+)$")    # a bar, four spaces, one name (a description has six spaces)
SECTION_START, SECTION_END = "Available Skills", chr(0x2514)       # the list section ends at the corner line
RAN_RX = re.compile(r"^Ran (\d+) tests?\b", re.M)
TIMEOUT = 900


def listed_names(text):
    """The skill names of the installer's --list output, in order: in the "Available Skills" section, every row that is a bar,
    four spaces and one name, whatever its family (bundle headings and descriptions are not names). [] without that section."""
    out, inside_section = [], False
    for line in ANSI_RX.sub("", text).splitlines():
        line = line.rstrip()
        if SECTION_START in line:
            inside_section = True
            continue
        if inside_section and line.startswith(SECTION_END):
            break
        m = SKILL_ROW_RX.match(line) if inside_section else None
        if m:
            out.append(m.group(1))
    return out


def catalog_names(root):
    with open(os.path.join(root, "skills", "catalog.json"), encoding="utf-8") as fh:
        return [s["name"] for s in json.load(fh)["skills"]]


def installer_env():
    env = dict(os.environ)
    env["DISABLE_TELEMETRY"] = "1"
    env["DO_NOT_TRACK"] = "1"
    return env


def run(cmd, cwd, env):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "timed out after %ds" % TIMEOUT
    return r.returncode, r.stdout.decode("utf-8", "replace")


def last_lines(text, n=5):
    return " | ".join(l.strip() for l in text.strip().splitlines()[-n:])


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def file_set(folder):
    out = set()
    for d, ds, fs in os.walk(folder):
        ds[:] = [x for x in ds if x != "__pycache__"]
        for f in fs:
            out.add(os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/"))
    return out


def check_list(npx, installer, root, folder, env):
    rc, out = run([npx, "--yes", installer, "add", root, "--list"], folder, env)
    if rc != 0:
        return "FAIL", "the installer failed (%s): %s" % ("exit %s" % rc if rc is not None else out, last_lines(out or ""))
    got, want = listed_names(out), catalog_names(root)
    dupes = sorted({n for n in got if got.count(n) > 1})
    missing = [n for n in want if n not in got]
    extra = sorted(set(got) - set(want))
    problems = (["not listed: " + ", ".join(missing)] if missing else []) + (["not in the catalog: " + ", ".join(extra)] if extra else []) \
        + (["listed twice: " + ", ".join(dupes)] if dupes else [])
    if problems:
        return "FAIL", "; ".join(problems)
    return "PASS", "%d skills, the names of skills/catalog.json" % len(got)


def check_install(npx, installer, root, skill, project, env):
    rc, out = run([npx, "--yes", installer, "add", root, "--skill", skill, "-a", "claude-code", "--copy", "-y"], project, env)
    if rc != 0:
        return "FAIL", "the installer failed (%s): %s" % ("exit %s" % rc if rc is not None else out, last_lines(out or ""))
    try:
        return inspect_install(root, skill, project)
    except OSError as exc:                     # an install that cannot even be inspected is a failed install, not a crash
        return "FAIL", "cannot inspect the install: %s" % exc


def inspect_install(root, skill, project):
    base = os.path.join(project, ".claude", "skills")
    installed = os.path.join(base, skill)
    problems = []
    if inside(project, root) or inside(root, project):
        problems.append("the project folder and the root contain each other")
    names = sorted(os.listdir(base)) if os.path.isdir(base) else []
    if names != [skill]:
        extra = [n for n in names if n != skill]
        problems.append(".claude/skills holds %s, not exactly %s%s" % (names or "nothing", skill,
                                                                      " (extra: %s)" % ", ".join(extra) if extra else ""))
    links = []
    for d, ds, fs in os.walk(project):
        links += [os.path.relpath(os.path.join(d, x), project) for x in ds + fs if os.path.islink(os.path.join(d, x))]
    if links:
        problems.append("a link, not a copy: %s" % ", ".join(sorted(links)[:5]))
        return "FAIL", "; ".join(problems)            # nothing behind a link is read
    if os.path.isdir(installed):
        outside = [p for p in [installed] + [os.path.join(installed, f) for f in file_set(installed)] if not inside(p, project)]
        if outside:
            problems.append("installed paths resolve outside the project folder: %s" % ", ".join(outside[:3]))
            return "FAIL", "; ".join(problems)
    if os.path.isdir(installed):
        source = os.path.join(root, "skills", skill)
        src, got = file_set(source), file_set(installed)
        if src - got:
            problems.append("files missing from the install: %s" % ", ".join(sorted(src - got)[:5]))
        if got - src:
            problems.append("files the source does not have: %s" % ", ".join(sorted(got - src)[:5]))
        linked, shared, special, differ, modes = [], [], [], [], []
        for rel in sorted(src & got):
            a, b = os.path.join(installed, rel), os.path.join(source, rel)
            st = os.lstat(a)
            if not stat.S_ISREG(st.st_mode):
                special.append(rel)
                continue
            if os.path.samefile(a, b):
                linked.append(rel)
                continue
            if os.name != "nt" and st.st_nlink > 1:     # a hard link to some other file, maybe one of the checkout
                shared.append(rel)
                continue
            with open(a, "rb") as fa, open(b, "rb") as fb:
                if fa.read() != fb.read():
                    differ.append(rel)
            if os.name != "nt" and (os.stat(a).st_mode & 0o100) != (os.stat(b).st_mode & 0o100):
                modes.append(rel)
        if special:
            problems.append("not a regular file: %s" % ", ".join(special[:5]))
        if linked:
            problems.append("a hard link to the source, not a copy: %s" % ", ".join(linked[:5]))
        if shared:
            problems.append("a file with more than one hard link, not an independent copy: %s" % ", ".join(shared[:5]))
        if differ:
            problems.append("installed files differ from the source: %s" % ", ".join(differ[:5]))
        if modes:
            problems.append("the executable bit differs from the source: %s" % ", ".join(modes[:5]))
        count = len(got)
    else:
        count = 0
        if not links:
            problems.append("%s was not installed" % skill)
    if os.path.isdir(installed):
        tests = sorted(os.path.relpath(os.path.join(d, x), installed).replace(os.sep, "/") for d, ds, fs in os.walk(installed)
                       for x in ds + fs if x == "tests" or (x.startswith("test_") and x.endswith(".py")))
        if tests:
            problems.append("the install holds tests (they live in the repository's tests/ and are never installed): %s"
                            % ", ".join(tests[:5]))
    if problems:
        return "FAIL", "; ".join(problems)
    return "PASS", "%s alone, copied (%d files, no link)" % (skill, count)


def check_tests(root, project, skill):
    installed = os.path.join(project, ".claude", "skills", skill)
    if not os.path.isdir(installed):
        return "FAIL", "%s is not installed" % skill
    if not (check_standalone.has_runner(root) and check_standalone.has_tests(root, skill)):
        return "FAIL", "the repository has no tests/run.py or no tests/%s" % skill
    tmp = tempfile.mkdtemp(prefix="check-install-tests-")
    try:
        cmd = check_standalone.runner_command(check_standalone.copy_tests(root, skill, os.path.join(tmp, "t")), skill, installed)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        rc, out = run(cmd, tmp, env)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ran = sum(int(x) for x in RAN_RX.findall(out or ""))
    if rc != 0:
        return "FAIL", "%s: the tests failed against the installed copy (%s): %s" % (skill, "exit %s" % rc if rc is not None else out,
                                                                                  last_lines(out or ""))
    if ran < 1:
        return "FAIL", "%s: the runner passed but no test ran (`Ran N tests` missing): %s" % (skill, last_lines(out or ""))
    return "PASS", "%s (%d tests, run against the installed copy)" % (skill, ran)


def smoke_scripts(installed):
    """Every scripts/*.py of an installed skill (sorted) whose first line is a shebang: the commands."""
    sdir = os.path.join(installed, "scripts")
    out = []
    for name in sorted(f for f in os.listdir(sdir) if f.endswith(".py")) if os.path.isdir(sdir) else []:
        with open(os.path.join(sdir, name), "rb") as fh:
            if fh.read(2) == b"#!":
                out.append(os.path.join(sdir, name))
    return out


def check_smoke(project, skill):
    installed = os.path.join(project, ".claude", "skills", skill)
    scripts = smoke_scripts(installed) if os.path.isdir(installed) else []
    modules = check_standalone.shipped_modules(installed) if os.path.isdir(installed) else []
    if not modules:
        return "SKIP", "%s has no scripts/*.py" % skill
    problems = check_standalone.import_problems(installed)
    for script in scripts:
        rel = os.path.relpath(script, installed).replace(os.sep, "/")
        empty = tempfile.mkdtemp(prefix="check-install-smoke-")
        try:
            rc, out = run([sys.executable, "-I", script, "--help"], empty, check_standalone.clean_env())
            leftovers = os.listdir(empty)
        finally:
            shutil.rmtree(empty, ignore_errors=True)
        if rc not in (0, 2) or "Traceback (most recent call last)" in (out or ""):
            problems.append("python3 -I %s --help from an empty folder: %s: %s" % (rel, "exit %s" % rc if rc is not None else out,
                                                                                   last_lines(out or "")))
        elif leftovers:
            problems.append("python3 -I %s --help wrote into the working folder: %s" % (rel, ", ".join(sorted(leftovers)[:5])))
    if problems:
        return "FAIL", "; ".join(problems)
    return "PASS", "%d module(s) import alone and %d command(s) answer --help, in clean processes from an empty folder" % (
        len(modules), len(scripts))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skill", default=DEFAULT_SKILL, help="the skill installed alone (default %(default)s)")
    ap.add_argument("--installer", default=DEFAULT_INSTALLER, help="the npm spec of the installer (default %(default)s, the newest; "
                                                                   "pin it, e.g. skills@1.10.1, only to debug)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--keep", action="store_true", help="keep the temp folders and print their paths")
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    a = ap.parse_args(argv)
    root = os.path.realpath(a.root)
    if not os.path.isfile(os.path.join(root, "skills", "catalog.json")):
        print("error: no skills/catalog.json under %s" % root, file=sys.stderr)
        return 2
    if a.skill not in catalog_names(root) or not os.path.isdir(os.path.join(root, "skills", a.skill)):
        print("error: %s is not a skill of %s" % (a.skill, root), file=sys.stderr)
        return 2
    npx = shutil.which("npx")
    if npx is None:
        print("npx not found: install Node.js and npm; this check did not run", file=sys.stderr)
        return 3
    env = installer_env()
    list_dir = tempfile.mkdtemp(prefix="check-install-list-")
    project = tempfile.mkdtemp(prefix="check-install-project-")
    checks = []
    try:
        checks.append(("list",) + check_list(npx, a.installer, root, list_dir, env))
        try:
            checks.append(("install",) + check_install(npx, a.installer, root, a.skill, project, env))
        except Exception as exc:                         # every run ends with its four rows, also in JSON
            checks.append(("install", "FAIL", "the install check could not run: %r" % (exc,)))
        if checks[-1][1] == "PASS":
            checks.append(("tests",) + check_tests(root, project, a.skill))
            checks.append(("smoke",) + check_smoke(project, a.skill))
        else:
            checks.append(("tests", "SKIP", "not run: the install check failed, and a linked install would run the tests in "
                                            "the checkout"))
            checks.append(("smoke", "SKIP", "not run: the install check failed"))
    finally:
        if a.keep:
            print("kept: %s %s" % (list_dir, project), file=sys.stderr)
        else:
            shutil.rmtree(list_dir, ignore_errors=True)
            shutil.rmtree(project, ignore_errors=True)
    failed = [c for c in checks if c[1] == "FAIL" or (c[1] == "SKIP" and c[0] != "smoke")]
    if a.format == "json":
        print(json.dumps({"installer": a.installer, "skill": a.skill,
                          "checks": [{"name": n, "status": s, "detail": d} for n, s, d in checks]}, indent=2))
    else:
        for n, s, d in checks:
            print("%-4s %-8s %s" % (s, n, d))
        print("check_install: %s" % ("ok" if not failed else "%d failed" % len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
