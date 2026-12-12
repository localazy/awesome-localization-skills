"""Tests for tools/check.py (stdlib only). Every test builds a small fake root in a temp folder and passes --root, so the gate
never runs on the real repository and never starts itself."""
import sys
sys.dont_write_bytecode = True
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHECK = os.path.join(HERE, "check.py")


def load(name):
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ck = load("check")

def unittest_runner(*bodies):
    """A fake runner with one test method per body. The method lines are built here, not written out, so that a count of
    test methods in the repository does not count these fake tests."""
    out = ["import sys", "sys.dont_write_bytecode = True", "import os", "import unittest", "", "", "class T(unittest.TestCase):"]
    for i, body in enumerate(bodies):
        out += ["    def test_%d(self):" % i] + ["        " + line for line in body.splitlines()] + [""]
    out += ["", "unittest.main()", ""]
    return "\n".join(out)


PASSING = unittest_runner("pass", "pass")
FAILING = """\
import sys
sys.dont_write_bytecode = True
print("this runner fails")
sys.exit(1)
"""
ALONE = unittest_runner("skill = os.environ['SKILL_DIR']\n"
                        "self.assertEqual(os.listdir(os.path.dirname(skill)), [os.path.basename(skill)])\n"
                        "self.assertFalse(os.path.realpath(__file__).startswith(os.path.realpath(os.path.dirname(skill))))", "pass")
# A stand-in for tests/run.py in the fake roots (the gate's behaviour is under test, not the runner's): it becomes
# tests/<skill>/runner.py (exec, so the runner is the step's own process, as a runner was before tests/run.py), with SKILL_DIR
# set from --skill-dir, else skills/<skill> beside tests/.
FAKE_RUN = """import os
import sys
sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
skill, args = sys.argv[1], sys.argv[2:]
skill_dir = args[args.index("--skill-dir") + 1] if "--skill-dir" in args else os.path.join(os.path.dirname(here), "skills", skill)
runner = os.path.join(here, skill, "runner.py")
if not os.path.isfile(runner):
    sys.exit("no %s" % runner)
os.execve(sys.executable, [sys.executable, runner], dict(os.environ, SKILL_DIR=skill_dir))
"""
CHECK_TOOLS = tuple(words[0] for _name, words in ck.CHECKS)      # the scripts of the group `checks`, stubbed in the fake roots


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="check-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        os.makedirs(os.path.join(self.root, "skills"))
        os.makedirs(os.path.join(self.root, "tools"))

    def put(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def runner(self, skill, text, root=None):
        """The fake root's skill `skill` with its outside tests: skills/<skill>/SKILL.md, the stand-in tests/run.py, an empty
        tests/_kit and tests/<skill>/runner.py with `text`."""
        root = root or self.root
        for rel, body in (("skills/%s/SKILL.md" % skill, "# %s\n" % skill), ("tests/run.py", FAKE_RUN), ("tests/%s/runner.py" % skill, text)):
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
        os.makedirs(os.path.join(root, "tests", "_kit"), exist_ok=True)
        return os.path.join(root, "tests", skill, "runner.py")

    def gate(self, *args, env=None):
        e = dict(os.environ)
        e.pop("UPDATE_GOLDEN", None)
        e.pop("REGEN_GOLDENS", None)
        e.update(env or {})
        r = subprocess.run([sys.executable, CHECK, "--root", self.root, "--quiet"] + list(args), capture_output=True, text=True, env=e)
        return r.returncode, r.stdout, r.stderr

    def gate_json(self, *args, env=None):
        rc, out, err = self.gate("--format", "json", *args, env=env)
        return rc, json.loads(out), err

    def statuses(self, data):
        """(name, status) of every step except tree-clean, which has its own tests below."""
        return [(s["name"], s["status"]) for s in data["steps"] if s["group"] != "after"]


class Groups(Base):
    def four_skills(self):
        self.runner("a", PASSING)
        self.runner("b", FAILING)
        os.makedirs(os.path.join(self.root, "skills", "c"))                  # no tests/c: SKIP
        os.makedirs(os.path.join(self.root, "skills", "d"))
        self.put("tests/d/fixtures/x.txt", "x\n")                                # tests/d without a test: FAIL

    def test_skill_statuses_and_test_counts(self):
        self.four_skills()
        rc, data, _err = self.gate_json("--only", "skills")
        self.assertEqual(rc, 1)
        self.assertEqual(self.statuses(data), [("a", "PASS"), ("b", "FAIL"), ("c", "SKIP"), ("d", "FAIL")])
        self.assertEqual(data["steps"][0]["tests"], 2)
        self.assertEqual(data["tests"], {"skills": 2})
        self.assertIn("this runner fails", "\n".join(data["steps"][1]["tail"]))

    def test_one_job_and_four_jobs_agree(self):
        self.four_skills()
        _rc, one, _e = self.gate_json("--only", "skills", "--jobs", "1")
        _rc, four, _e = self.gate_json("--only", "skills", "--jobs", "4")
        self.assertEqual([(s["name"], s["status"], s["tests"]) for s in one["steps"]],
                         [(s["name"], s["status"], s["tests"]) for s in four["steps"]])
        self.assertEqual((one["jobs"], four["jobs"]), (1, 4))

    def test_exit_codes_and_usage_errors(self):
        self.runner("a", PASSING)
        self.assertEqual(self.gate("--only", "skills")[0], 0)
        self.assertEqual(self.gate("--only", "skills", "--jobs", "0")[0], 2)
        self.assertEqual(self.gate("--only", "skills,nonsense")[0], 2)
        self.assertEqual(self.gate("no-such-skill")[0], 2)
        rc, data, _e = self.gate_json("a")                    # a skill name: only its skills and standalone steps
        self.assertEqual(rc, 0)
        self.assertEqual(self.statuses(data), [("a", "PASS"), ("standalone:a", "PASS")])
        self.assertEqual(self.gate("a", "--only", "checks")[0], 2)        # nothing of the selection could run: a usage error
        self.assertEqual(self.gate("a", "--only", "skills,checks")[0], 2)
        self.assertEqual(self.gate("a", "--only", "standalone")[0], 0)

    def test_a_tool_test_module_runs_without_unittest_main_and_must_run_a_test(self):
        body = "import unittest\n\n\nclass T(unittest.TestCase):\n    def %s(self):\n        %s\n"
        self.put("tools/test_widget.py", body % ("test_" + "broken", 'self.fail("widget broke")'))
        self.put("tools/test_fine.py", body % ("test_" + "fine", "pass"))
        self.put("tools/test_empty.py", "import unittest\n")
        rc, data, _e = self.gate_json("--only", "tool-tests")
        self.assertEqual(rc, 1)
        by = {s["name"]: s for s in data["steps"]}
        self.assertEqual((by["test_widget"]["status"], by["test_widget"]["tests"]), ("FAIL", 1))
        self.assertIn("widget broke", "\n".join(by["test_widget"]["tail"]))
        self.assertEqual((by["test_fine"]["status"], by["test_fine"]["tests"]), ("PASS", 1))
        self.assertEqual(by["test_empty"]["status"], "FAIL")
        self.assertIn("no test ran", "\n".join(by["test_empty"]["tail"]))

    def test_text_output(self):
        self.runner("a", PASSING)
        self.runner("b", PASSING)
        rc, out, _e = self.gate("--only", "skills")
        self.assertEqual(rc, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0].split(), ["STATUS", "GROUP", "STEP", "TESTS", "SECONDS"])
        self.assertEqual([l.split()[:4] for l in lines[1:3]], [["PASS", "skills", "a", "2"], ["PASS", "skills", "b", "2"]])
        self.assertIn("tests: skills=4", lines)
        self.assertTrue([l for l in lines if l.startswith("passed=3 failed=0 skipped=0 ")])      # a, b and tree-clean

    def test_list_runs_nothing(self):
        marker = os.path.join(self.tmp, "ran")
        self.runner("a", "open(%r, 'w').close()\n" % marker)
        rc, out, _e = self.gate("--list")
        self.assertEqual(rc, 0)
        self.assertIn("skills", out)
        self.assertIn("standalone:a", out)
        self.assertIn("plugin-validate", out)
        self.assertFalse(os.path.exists(marker))

    def test_standalone_copies_the_skill_alone(self):
        self.runner("a", ALONE)
        self.runner("b", PASSING)
        rc, data, _e = self.gate_json("--only", "standalone")
        self.assertEqual(rc, 0, data)
        self.assertEqual(self.statuses(data), [("standalone:a", "PASS"), ("standalone:b", "PASS")])
        self.assertEqual(data["tests"], {"standalone": 4})
        rc, data, _e = self.gate_json("--only", "skills")      # in the tree the sibling is there: the same test fails
        self.assertEqual(self.statuses(data)[0], ("a", "FAIL"))

    def test_bytecode_written_by_a_runner_fails_at_one_and_at_four_jobs(self):
        self.runner("a", PASSING.replace("import unittest\n", "import unittest\n"
                                         "os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), '__pycache__'), exist_ok=True)\n"
                                         "open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stray.pyc'), 'w').close()\n"))
        for jobs in ("1", "4"):
            rc, data, _e = self.gate_json("--only", "skills", "--jobs", jobs)
            self.assertEqual(rc, 1, jobs)
            clean = [s for s in data["steps"] if s["name"] == "tree-clean"][0]
            self.assertEqual((clean["group"], clean["status"]), ("after", "FAIL"), jobs)
            self.assertIn(os.path.join("tests", "a", "__pycache__"), "\n".join(clean["tail"]))
            self.assertIn(os.path.join("tests", "a", "stray.pyc"), "\n".join(clean["tail"]))
            left = [os.path.join(d, x) for d, ns, fs in os.walk(os.path.join(self.root, "tests")) for x in ns + fs
                    if x == "__pycache__" or x.endswith(".pyc")]
            self.assertEqual(left, [], jobs)                 # the caches are still removed at the end

    def test_a_clean_tree_passes_tree_clean(self):
        self.runner("a", PASSING)
        rc, data, _e = self.gate_json("--only", "skills")
        self.assertEqual(rc, 0)
        self.assertEqual([(s["name"], s["status"]) for s in data["steps"] if s["group"] == "after"], [("tree-clean", "PASS")])

    def test_plugin_validate_is_skipped_without_claude(self):
        self.runner("a", PASSING)
        empty = os.path.join(self.tmp, "empty-path")
        os.makedirs(empty)
        rc, data, _e = self.gate_json("--only", "plugin", env={"PATH": empty})
        self.assertEqual(rc, 0)
        self.assertEqual(self.statuses(data), [("plugin-validate", "SKIP")])


class Environment(Base):
    def test_the_golden_switches_never_reach_a_child(self):
        self.runner("a", "import os, sys\nsys.exit(1 if os.environ.get('UPDATE_GOLDEN') or os.environ.get('REGEN_GOLDENS') else 0)\n")
        rc, _out, err = self.gate("--only", "skills", env={"UPDATE_GOLDEN": "1", "REGEN_GOLDENS": "1"})
        self.assertEqual(rc, 0)
        self.assertIn("UPDATE_GOLDEN is set: tools/check.py ignores it", err)
        self.assertIn("REGEN_GOLDENS is set", err)


class Timeouts(Base):
    def test_a_step_over_the_timeout_is_ended(self):
        self.runner("a", "import time\ntime.sleep(5)\n")
        start = time.time()
        rc, data, _e = self.gate_json("--only", "skills", "--timeout", "1")
        self.assertEqual(rc, 1)
        self.assertEqual(self.statuses(data), [("a", "TIMEOUT")])
        self.assertLess(time.time() - start, 5)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_grandchild_dies_with_its_step(self):
        for group in ("skills", "standalone"):
            marker = os.path.join(self.tmp, "marker-" + group)
            child = "import sys, time\ntime.sleep(3)\nopen(sys.argv[1], 'w').close()\n"
            self.runner("a", "import subprocess, sys\nsubprocess.call([sys.executable, '-c', %r, %r])\n" % (child, marker))
            own_tmp = os.path.join(self.tmp, "tmp-" + group)
            os.makedirs(own_tmp)
            rc, data, _e = self.gate_json("--only", group, "--timeout", "1", env={"TMPDIR": own_tmp})
            self.assertEqual(rc, 1, group)
            self.assertEqual(data["steps"][0]["status"], "TIMEOUT", group)
            time.sleep(4)
            self.assertFalse(os.path.exists(marker), "%s: the grandchild outlived its step" % group)
            self.assertEqual([x for x in os.listdir(own_tmp) if x.startswith("standalone-")], [], group)


class Ownership(Base):
    @unittest.skipIf(os.name == "nt", "signals and process groups are POSIX")
    def test_ctrl_c_or_sigterm_during_a_tail_step_ends_it(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            marker, pid_file = os.path.join(self.tmp, "tail-marker-%d" % sig), os.path.join(self.tmp, "tail-pid-%d" % sig)
            self.put("tools/release_check.py", "import os, time\nopen(%r, 'w').write(str(os.getpid()))\ntime.sleep(2)\nopen(%r, 'w').close()\n"
                     % (pid_file, marker))
            e = dict(os.environ)
            e.pop("UPDATE_GOLDEN", None)
            # SIGINT back to its default in the gate: a caller started in the background (`cmd &` in a script) ignores SIGINT,
            # and a child inherits that, so the gate would never see the Ctrl-C this test sends
            gate = subprocess.Popen([sys.executable, CHECK, "--root", self.root, "--only", "tool-tests", "--release", "--quiet"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e,
                                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
            deadline = time.time() + 10
            while not os.path.exists(pid_file) and time.time() < deadline:
                time.sleep(0.05)
            time.sleep(0.2)
            gate.send_signal(sig)
            out = gate.communicate(timeout=20)[0].decode()
            self.assertEqual(gate.returncode, 130, out)
            time.sleep(2.5)
            self.assertFalse(os.path.exists(marker), "signal %d: the tail step outlived the interrupted gate" % sig)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_an_outer_timeout_ends_the_steps_of_a_nested_gate(self):
        marker = os.path.join(self.tmp, "nested-marker")
        inner = os.path.join(self.tmp, "inner")
        self.runner("x", "import time\ntime.sleep(3)\nopen(%r, 'w').close()\n" % marker, root=inner)
        self.runner("a", "import subprocess, sys\nsubprocess.call([sys.executable, %r, '--root', %r, '--only', 'skills', '--quiet'])\n"
                    % (CHECK, inner))
        rc, data, _e = self.gate_json("--only", "skills", "--timeout", "1.5")
        self.assertEqual(rc, 1)
        self.assertEqual(self.statuses(data), [("a", "TIMEOUT")])
        time.sleep(4)
        self.assertFalse(os.path.exists(marker), "a step of the nested gate outlived the outer timeout")

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_end_group_ends_the_groups_a_nested_gate_recorded(self):
        # the registry alone (an inner gate killed before it could end its own steps): + records a group, - releases it
        def sleeper():
            return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        leader, recorded, released = sleeper(), sleeper(), sleeper()
        registry = os.path.join(self.tmp, "groups")
        with open(registry, "w", encoding="ascii") as fh:
            fh.write("+%d\n+%d\n-%d\n" % (recorded.pid, released.pid, released.pid))
        try:
            ck.Supervisor(1, grace=1).end_group(leader, registry)
            self.assertIsNotNone(leader.wait(timeout=5))
            self.assertIsNotNone(recorded.wait(timeout=5))
            self.assertIsNone(released.poll())                      # a released group is left alone
        finally:
            for p in (leader, recorded, released):
                if p.poll() is None:
                    p.kill()
                    p.wait()

    def test_without_process_groups_the_gate_stops_waiting_and_says_best_effort(self):
        # the path without process groups (Windows), simulated with POSIX pipes: only the direct child is killed and a grandchild
        # keeps the pipe open. On Windows itself this is best effort (no hard time limit is promised); not run there
        sup = ck.Supervisor(0.3, grace=0.5, posix=False)
        child = ("import subprocess, sys, time\n"
                 "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3); print(\"late\")'])\n"
                 "time.sleep(10)\n")
        start = time.time()
        status, out = sup.run([sys.executable, "-c", child], self.tmp, dict(os.environ))
        self.assertEqual(status, "TIMEOUT")
        self.assertLess(time.time() - start, 2.5)
        self.assertIn("stopped waiting after 0.5s (best effort", out)
        self.assertIn("the direct child was killed (best effort)", out)
        self.assertNotIn("late", out)

    @unittest.skipIf(os.name == "nt", "signals and process groups are POSIX")
    def test_a_signal_while_a_step_registers_ends_the_step(self):
        # deterministic: SIGTERM is delivered inside the registration call, between the start of the child and its ownership
        marker = os.path.join(self.tmp, "registering-marker")
        old_handler, real_record = signal.signal(signal.SIGTERM, ck._on_signal), ck._record_group

        def record_then_signal(pgid, sign):
            real_record(pgid, sign)
            if sign == "+":
                os.kill(os.getpid(), signal.SIGTERM)
        ck._record_group = record_then_signal
        try:
            with self.assertRaises(KeyboardInterrupt):
                ck.Supervisor(30, grace=1).run([sys.executable, "-c", "import time; time.sleep(1.5); open(%r, 'w').close()" % marker],
                                               self.tmp, dict(os.environ))
        finally:
            ck._record_group = real_record
            signal.signal(signal.SIGTERM, old_handler)
        self.assertEqual(ck._DEFER, {"depth": 0, "pending": False})
        time.sleep(2)
        self.assertFalse(os.path.exists(marker), "the child started while the signal came outlived the gate")

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_step_whose_leader_finished_has_the_rest_of_its_group_ended(self):
        marker = os.path.join(self.tmp, "helper-marker")
        helper = os.path.join(self.tmp, "helper.py")
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write("import time\ntime.sleep(1.5)\nopen(%r, 'w').close()\n" % marker)
        runner = os.path.join(self.tmp, "leader.py")
        with open(runner, "w", encoding="utf-8") as fh:       # the helper stays in the group; its output does not hold the pipe
            fh.write("import subprocess, sys\nsubprocess.Popen([sys.executable, %r], stdout=subprocess.DEVNULL, "
                     "stderr=subprocess.DEVNULL)\n" % helper)
        status, out = ck.Supervisor(30, grace=1).run([sys.executable, runner], self.tmp, dict(os.environ))
        self.assertEqual(status, "PASS")
        self.assertIn("left processes running in its process group; they were ended", out)
        time.sleep(2)
        self.assertFalse(os.path.exists(marker), "a process of a finished step's group outlived the step")

    def test_a_timed_out_step_reports_its_output_and_tests_once(self):
        step = ck.Step("slow", "skills", "run", [sys.executable, "-c", "import time; print('Ran 2 tests', flush=True); time.sleep(10)"],
                       self.tmp)
        ck.execute(step, ck.Supervisor(0.5, grace=1), self.tmp, dict(os.environ))
        self.assertEqual(step.status, "TIMEOUT")
        self.assertEqual(step.output.count("Ran 2 tests"), 1)
        self.assertEqual(step.tests, 2)


class Lint(Base):
    def test_the_checks_group_runs_no_generator(self):
        self.assertEqual([n for n, _w in ck.CHECKS], ["lint-skillset", "shared-copies", "manifests", "validate-skills", "check-flags",
                                                       "ship-tree"])
        self.assertTrue(all(os.path.isfile(os.path.join(os.path.dirname(HERE), "tools", name)) for name in CHECK_TOOLS))

    def stubs(self, lint_body):
        for name in CHECK_TOOLS:
            self.put("tools/" + name, "print('ok')\n")
        self.put("tools/lint_skillset.py", lint_body)

    def test_exempt_warnings_pass_and_are_shown(self):
        self.stubs("print('warn  size         skills/a/SKILL.md: SKILL.md is 20,001 bytes')\nprint('lint_skillset: 1 skills, 0 errors, 1 warnings')\n")
        rc, data, _e = self.gate_json("--only", "checks")
        self.assertEqual(rc, 0)
        lint = [s for s in data["steps"] if s["name"] == "lint-skillset"][0]
        self.assertEqual(lint["status"], "PASS")
        self.assertEqual(lint["notes"], ["warn  size         skills/a/SKILL.md: SKILL.md is 20,001 bytes"])
        rc, out, _e = self.gate("--only", "checks")
        self.assertIn("notes: lint-skillset (1)", out)
        self.assertIn("    warn  size         skills/a/SKILL.md: SKILL.md is 20,001 bytes", out)

    def test_other_warnings_and_size_errors_fail(self):
        for body in ("print('warn  description  a: every quoted trigger names Localazy')\nimport sys\nsys.exit(1)\n",
                     "print('ERROR size         skills/a/SKILL.md: SKILL.md is 32,001 bytes')\nimport sys\nsys.exit(1)\n"):
            self.stubs(body)
            rc, data, _e = self.gate_json("--only", "checks")
            self.assertEqual(rc, 1, body)
            self.assertEqual([s["status"] for s in data["steps"] if s["name"] == "lint-skillset"], ["FAIL"])

    def test_the_lint_step_runs_the_strict_form(self):
        lint = [s for s in ck.plan(ROOT, ["checks"]) if s.name == "lint-skillset"][0]
        self.assertEqual(lint.cmd[-3:], ["--strict", "--strict-except", "size"])


class RealPlan(unittest.TestCase):
    def test_plan_covers_every_skill_and_every_tool_test(self):
        steps = ck.plan(ROOT, list(ck.GROUPS))
        skills = sorted(d for d in os.listdir(os.path.join(ROOT, "skills")) if os.path.isdir(os.path.join(ROOT, "skills", d)))
        self.assertEqual([s.name for s in steps if s.group == "skills"], skills)
        self.assertEqual([s.name for s in steps if s.group == "standalone"], ["standalone:" + n for n in skills])
        tests = sorted(f[:-3] for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py"))
        self.assertEqual([s.name for s in steps if s.group == "tool-tests"], tests)
        self.assertTrue(all(s.cmd[1:6] == ["-B", "-I", "-m", "unittest", "discover"] for s in steps if s.group == "tool-tests"))
        for s in [s for s in steps if s.group == "skills"]:         # the one runner, against the skill in this repository
            self.assertEqual(s.cmd[1:], [os.path.join(ROOT, "tests", "run.py"), s.name, "--skill-dir", os.path.join(ROOT, "skills", s.name)])
        self.assertEqual([s.name for s in steps if s.group == "after"], ["tree-clean"])
        self.assertIn("test_check", tests)
        self.assertEqual([s.name for s in steps if s.group == "checks"], [c[0] for c in ck.CHECKS])
        self.assertEqual([s.name for s in ck.plan(ROOT, [], tail=("py39", "install", "release-check"))], ["release-check", "install", "py39"])


if __name__ == "__main__":
    unittest.main()
