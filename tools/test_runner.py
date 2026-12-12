"""Tests for the one runner of the skills' tests (tests/run.py, tests/_kit/boot.py) and for what the gate builds on it
(tools/check_standalone.py, the skills and standalone steps of tools/check.py), in scratch roots that hold copies of the real
runner and kit (stdlib only): the working folder of a group, a fixture that fails under a filter, a missing runner, and a
shipped module that only imports in the kit's interpreter."""
import sys
sys.dont_write_bytecode = True
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import check  # noqa: E402
import check_standalone  # noqa: E402

# The fixtures' test methods are named by formatting (TEST_NAME), so a count of the repository's test methods does not
# take them for tests of this file.
# A command that reads its data by a relative path: it works only when started where that path happens to exist.
RELATIVE_COMMAND = """#!/usr/bin/env python3
import sys
sys.dont_write_bytecode = True
import json


def main():
    with open("fixtures/data.json") as fh:          # planted: a shipped command that needs the test's folder
        print(json.load(fh)["ok"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""
# Its test starts it as a child process without choosing a working folder, as a real skill's test may do.
RELATIVE_TEST = """import sys
sys.dont_write_bytecode = True
import os
import subprocess
import unittest

import testkit


class T(unittest.TestCase):
    def TEST_NAME(self):
        r = subprocess.run([sys.executable, os.path.join(testkit.skill_dir(), "scripts", "cmd.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
""".replace("TEST_NAME", "test_the_command_runs")
FIXTURE_FAILS = """import sys
sys.dont_write_bytecode = True
import unittest


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise RuntimeError("the fixture could not be built")

    def TEST_NAME(self):
        pass
""".replace("TEST_NAME", "test_selected")
PASSES = """import sys
sys.dont_write_bytecode = True
import unittest


class T(unittest.TestCase):
    def TEST_NAME(self):
        pass
""".replace("TEST_NAME", "test_selected")
# A library that only imports where the kit is on sys.path (a test that imports it in the group's interpreter passes).
NEEDS_KIT = """import sys
sys.dont_write_bytecode = True
import testkit  # noqa: F401  (planted)


def score():
    return 3
"""
NEEDS_KIT_TEST = """import sys
sys.dont_write_bytecode = True
import os
import unittest

import testkit
sys.path.insert(0, os.path.join(testkit.skill_dir(), "scripts"))
import score  # noqa: E402


class T(unittest.TestCase):
    def TEST_NAME(self):
        self.assertEqual(score.score(), 3)
""".replace("TEST_NAME", "test_score")


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="runner-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        tests = os.path.join(self.root, "tests")
        os.makedirs(tests)
        shutil.copy2(os.path.join(ROOT, "tests", "run.py"), os.path.join(tests, "run.py"))
        shutil.copytree(os.path.join(ROOT, "tests", "_kit"), os.path.join(tests, "_kit"), ignore=shutil.ignore_patterns("__pycache__"))

    def write(self, rel, text, mode=None):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode:
            os.chmod(p, mode)
        return p

    def skill(self, name):
        self.write("skills/%s/SKILL.md" % name, "---\nname: %s\ndescription: x\n---\n" % name)

    def run_py(self, *args, cwd=None):
        r = subprocess.run([sys.executable, "-B", os.path.join(self.root, "tests", "run.py")] + list(args), capture_output=True,
                           text=True, cwd=cwd or self.root, env=check_standalone.clean_env())
        return r.returncode, r.stdout + r.stderr

    def standalone(self, name):
        tmp = tempfile.mkdtemp(prefix="standalone-", dir=self.tmp)
        cmd = check_standalone.stage(self.root, name, tmp)
        problems = check_standalone.import_problems(os.path.join(tmp, "s", name))
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp, env=check_standalone.clean_env())
        return problems, r.returncode, r.stdout + r.stderr


class Runner(Scratch):
    def test_a_group_starts_in_an_empty_folder_so_a_relative_path_fails(self):
        # a group must not run in its own folder: a command that reads fixtures/ by a relative path would pass there
        self.skill("demo")
        self.write("skills/demo/scripts/cmd.py", RELATIVE_COMMAND, 0o755)
        self.write("tests/demo/test_cmd.py", RELATIVE_TEST)
        self.write("tests/demo/fixtures/data.json", '{"ok": "yes"}\n')
        code, out = self.run_py("demo")
        self.assertEqual(code, 1, out)
        self.assertIn("fixtures/data.json", out)
        problems, code, out = self.standalone("demo")
        self.assertEqual(problems, [])                       # the command only reads the file when it runs
        self.assertEqual(code, 1, out)
        # the same command that finds its data by its own location passes in both
        self.write("skills/demo/scripts/data.json", '{"ok": "yes"}\n')
        self.write("skills/demo/scripts/cmd.py", RELATIVE_COMMAND.replace(
            'open("fixtures/data.json")', 'open(__import__("os").path.join(__import__("os").path.dirname(__file__), "data.json"))'), 0o755)
        self.assertEqual(self.run_py("demo")[0], 0)
        self.assertEqual(self.standalone("demo")[1], 0)

    def test_a_fixture_that_fails_under_a_filter_fails_the_run(self):
        # a failed setUpClass runs no test: the group's failure must not be taken for "no matching test"
        self.skill("demo")
        self.write("tests/demo/a/test_a.py", FIXTURE_FAILS)
        self.write("tests/demo/b/test_b.py", PASSES)
        code, out = self.run_py("demo", "-k", "selected")
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED: a", out)
        self.assertNotIn("passed", out.splitlines()[-1])
        code, out = self.run_py("demo", "-k", "nothing_matches_this")
        self.assertEqual(code, 1, out)                       # still: no group had a matching test
        self.write("tests/demo/a/test_a.py", PASSES)
        self.assertEqual(self.run_py("demo", "-k", "selected")[0], 0)

    def test_a_missing_runner_fails_every_suite_and_a_missing_suite_skips(self):
        # without tests/run.py the gate must fail every skill, not skip them and pass
        for name in ("demo", "lonely"):
            self.skill(name)
        self.write("tests/demo/test_x.py", PASSES)
        steps = {s.name: s for s in check.plan(self.root, ("skills", "standalone"))}
        self.assertEqual((steps["demo"].kind, steps["standalone:demo"].kind), ("run", "standalone"))
        self.assertEqual((steps["lonely"].kind, steps["standalone:lonely"].kind), ("skip", "skip"))
        os.remove(os.path.join(self.root, "tests", "run.py"))
        steps = {s.name: s for s in check.plan(self.root, ("skills", "standalone"))}
        self.assertEqual((steps["demo"].kind, steps["standalone:demo"].kind), ("fail", "fail"))
        self.assertIn("tests/run.py is missing", steps["demo"].reason)
        self.assertEqual((steps["lonely"].kind, steps["standalone:lonely"].kind), ("skip", "skip"))

    def test_a_shipped_module_that_needs_the_kit_fails_alone(self):
        # the test imports the module in the group's interpreter, where the kit is on sys.path, and passes there
        self.skill("demo")
        self.write("skills/demo/scripts/score.py", NEEDS_KIT)
        self.write("skills/demo/scripts/clean.py", PASSES)
        self.write("tests/demo/test_score.py", NEEDS_KIT_TEST)
        self.assertEqual(self.run_py("demo")[0], 0)
        problems, code, _out = self.standalone("demo")
        self.assertEqual(code, 0)                            # the copied tests still pass: only the import check sees it
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("scripts/score.py: does not import in a clean process", problems[0])
        self.assertIn("No module named 'testkit'", problems[0])



if __name__ == "__main__":
    unittest.main()
