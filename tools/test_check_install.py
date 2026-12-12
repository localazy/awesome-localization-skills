"""Tests for tools/check_install.py, offline (stdlib only): a fake `npx` first on PATH prints a recorded `--list` sample or
copies a skill of a fake root, and can misbehave on purpose."""
import sys
sys.dont_write_bytecode = True
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(HERE, "check_install.py")
# `npx skills@1.10.1 add <checkout> --list`, recorded 2026-12-09 from the six skills (the checkout path replaced with
# /work/awesome-localization-skills)
SAMPLE = os.path.join(HERE, "fixtures", "npx-skills-list.txt")
SKILL = "i18n-lint-catalogs"


def load(name):
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ci = load("check_install")

FAKE_NPX = """#!/bin/sh
# fake npx for tools/test_check_install.py: `--yes SPEC add ROOT --list` or `... add ROOT --skill NAME -a claude-code --copy -y`
root=""; skill=""; list=0; prev=""
for a in "$@"; do
  [ "$prev" = "add" ] && root="$a"
  [ "$prev" = "--skill" ] && skill="$a"
  [ "$a" = "--list" ] && list=1
  prev="$a"
done
[ -n "${FAKE_NPX_ENV_OUT:-}" ] && env > "$FAKE_NPX_ENV_OUT"
if [ "$list" = 1 ]; then cat "$FAKE_NPX_SAMPLE"; exit 0; fi
mkdir -p .claude/skills
if [ "${FAKE_NPX_MODE:-}" = "link" ]; then ln -s "$root/skills/$skill" ".claude/skills/$skill"; exit 0; fi
if [ "${FAKE_NPX_MODE:-}" = "hardlink" ]; then
  dst="$PWD/.claude/skills/$skill"
  (cd "$root/skills/$skill" && find . -type d) | while read -r d; do mkdir -p "$dst/$d"; done
  (cd "$root/skills/$skill" && find . -type f) | while read -r f; do ln "$root/skills/$skill/$f" "$dst/$f"; done
  exit 0
fi
cp -R "$root/skills/$skill" ".claude/skills/$skill"
case "${FAKE_NPX_MODE:-}" in
  extra) cp -R "$root/skills/$skill" ".claude/skills/localazy-other-thing" ;;
  missing) rm ".claude/skills/$skill/SKILL.md" ;;
  extrafile) echo x > ".claude/skills/$skill/extra.txt" ;;
  truncate) : > ".claude/skills/$skill/scripts/tool.py" ;;
  otherlink) ln -f "$root/other/SKILL.md" ".claude/skills/$skill/SKILL.md" ;;
  dangling) rm ".claude/skills/$skill/SKILL.md"; ln -s "$root/nowhere" ".claude/skills/$skill/SKILL.md" ;;
  nox) chmod 644 ".claude/skills/$skill/scripts/tool.py" ;;
  tests) mkdir -p ".claude/skills/$skill/tests" && echo x > ".claude/skills/$skill/tests/test_x.py" ;;
esac
exit 0
"""
# The fake skill's outside test (tests/<skill>/test_fake.py, run by the real tests/run.py): it fails when asked to, and it
# asserts that the skill under test is the installed copy, not the fake root, and that its own folder is not the fake root's.
TEST_MODULE = """import os
import sys
sys.dont_write_bytecode = True
import unittest

import testkit
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = testkit.skill_dir()

# a run leaves traces: a marker beside the test and a line in the SKILL.md under test (in a linked install: the source)
open(os.path.join(HERE, "ran.marker"), "w").close()
with open(os.path.join(SKILL, "SKILL.md"), "a") as fh:
    fh.write("touched by a test run\\n")


class T(unittest.TestCase):
    def %s(self):
        root = os.path.realpath(os.environ["FAKE_ROOT"])
        self.assertFalse(os.path.realpath(SKILL).startswith(root))
        self.assertFalse(os.path.realpath(HERE).startswith(root))
        self.assertFalse(os.environ.get("FAKE_RUNNER_FAIL"))
""" % "test_runs_against_the_installed_copy"   # formatted, so a count of the repository's test methods skips this fake one
# The fake skill's script: a command with a shebang that prints its --help (the smoke row); KIT plants an import of the kit.
TOOL = """#!/usr/bin/env python3
import sys
sys.dont_write_bytecode = True
%simport argparse
argparse.ArgumentParser(description="a fake tool").parse_args()
"""
NO_TEST_RUNNER = """import sys
sys.dont_write_bytecode = True
sys.exit(0)
"""


class Parser(unittest.TestCase):
    def test_the_recorded_sample_gives_the_names(self):
        with open(SAMPLE, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("\x1b[", text)                         # the recording keeps its ANSI sequences and box characters
        self.assertIn("│", text)
        names = ci.listed_names(text)
        self.assertEqual(len(names), 6)
        self.assertEqual(len(set(names)), 6)
        self.assertEqual(names[0], "i18n-externalize-strings")
        self.assertIn(SKILL, names)
        self.assertNotIn("/work/awesome-localization-skills", names)
        bar = chr(0x2502)
        section = (chr(0x25c7) + "  Available Skills\nDemo Bundle\n" + bar + "\n" + bar + "    acme-start\n" + bar + "\n" + bar
                   + "      Inspects (use acme-check-status)\n" + bar + "    analytics-helper\n" + chr(0x2514)
                   + "  Use --skill <name>\n" + bar + "    after-the-section\n")
        self.assertEqual(ci.listed_names(section), ["acme-start", "analytics-helper"])     # any family; descriptions are not names
        self.assertEqual(ci.listed_names(bar + "    acme-start\n"), [])                  # no list section: no names


class Runs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="check-install-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        with open(SAMPLE, encoding="utf-8") as fh:
            self.names = ci.listed_names(fh.read())
        self.catalog(self.names)
        sd = os.path.join(self.root, "skills", SKILL)
        os.makedirs(os.path.join(sd, "scripts"))
        with open(os.path.join(sd, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nname: %s\ndescription: x\n---\n" % SKILL)
        self.tool(TOOL % "")
        tests = os.path.join(self.root, "tests")
        shutil.copytree(os.path.join(ROOT, "tests", "_kit"), os.path.join(tests, "_kit"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tests", "run.py"), os.path.join(tests, "run.py"))
        os.makedirs(os.path.join(tests, SKILL))
        with open(os.path.join(tests, SKILL, "test_fake.py"), "w", encoding="utf-8") as fh:
            fh.write(TEST_MODULE)
        self.source_skill_md = os.path.join(sd, "SKILL.md")
        with open(self.source_skill_md, encoding="utf-8") as fh:
            self.source_text = fh.read()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        npx = os.path.join(self.bin, "npx")
        with open(npx, "w", encoding="utf-8") as fh:
            fh.write(FAKE_NPX)
        os.chmod(npx, 0o755)
        self.own_tmp = os.path.join(self.tmp, "t")
        os.makedirs(self.own_tmp)

    def tool(self, text):
        path = os.path.join(self.root, "skills", SKILL, "scripts", "tool.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, 0o755)

    def catalog(self, names):
        os.makedirs(os.path.join(self.root, "skills"), exist_ok=True)
        with open(os.path.join(self.root, "skills", "catalog.json"), "w", encoding="utf-8") as fh:
            json.dump({"skills": [{"name": n} for n in names]}, fh)

    def check(self, mode="", path=None, **env):
        e = dict(os.environ, PATH=path if path is not None else self.bin + os.pathsep + os.environ.get("PATH", ""),
                 FAKE_NPX_SAMPLE=SAMPLE, FAKE_NPX_MODE=mode, FAKE_ROOT=self.root, TMPDIR=self.own_tmp)
        e.pop("DISABLE_TELEMETRY", None)
        e.pop("DO_NOT_TRACK", None)
        e.update(env)
        r = subprocess.run([sys.executable, SCRIPT, "--root", self.root], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr

    def test_a_full_run_passes(self):
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertEqual([l.split()[:2] for l in out.splitlines()[:4]],
                         [["PASS", "list"], ["PASS", "install"], ["PASS", "tests"], ["PASS", "smoke"]])
        self.assertIn("1 tests, run against the installed copy", out)
        self.assertIn("1 module(s) import alone and 1 command(s) answer --help, in clean processes from an empty folder", out)
        self.assertTrue(out.rstrip().endswith("check_install: ok"))
        self.assertEqual(os.listdir(self.own_tmp), [])               # both temp folders are removed

    def test_a_catalog_name_missing_from_the_list(self):
        self.catalog(self.names + ["localazy-extra-thing"])
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL list", out)
        self.assertIn("not listed: localazy-extra-thing", out)
        self.assertIn("check_install: 1 failed", out)

    def test_a_file_missing_from_the_install(self):
        rc, out = self.check("missing")
        self.assertEqual(rc, 1, out)
        self.assertIn("files missing from the install: SKILL.md", out)

    def test_the_installed_runner_fails(self):
        rc, out = self.check(FAKE_RUNNER_FAIL="1")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL tests", out)

    def test_no_npx_on_path(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        rc, out = self.check(path=empty)
        self.assertEqual(rc, 3, out)
        self.assertIn("npx not found", out)

    def test_the_installer_runs_without_telemetry(self):
        env_out = os.path.join(self.tmp, "npx-env.txt")
        rc, out = self.check(FAKE_NPX_ENV_OUT=env_out)
        self.assertEqual(rc, 0, out)
        with open(env_out, encoding="utf-8") as fh:
            seen = fh.read().splitlines()
        self.assertIn("DISABLE_TELEMETRY=1", seen)
        self.assertIn("DO_NOT_TRACK=1", seen)

    def test_an_installer_that_installs_another_skill_too(self):
        rc, out = self.check("extra")
        self.assertEqual(rc, 1, out)
        self.assertIn("extra: localazy-other-thing", out)

    def assert_source_untouched(self, out):
        self.assertFalse(os.path.exists(os.path.join(self.root, "tests", SKILL, "ran.marker")), out)
        with open(self.source_skill_md, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.source_text, out)

    @unittest.skipIf(os.name == "nt", "symbolic links")
    def test_a_link_is_not_a_copy_and_its_tests_do_not_run(self):
        rc, out = self.check("link")
        self.assertEqual(rc, 1, out)
        self.assertIn("a link, not a copy", out)
        self.assertIn("SKIP tests", out)
        self.assert_source_untouched(out)

    @unittest.skipIf(os.name == "nt", "hard links in the fake installer use ln")
    def test_a_hard_linked_install_is_not_a_copy(self):
        rc, out = self.check("hardlink")
        self.assertEqual(rc, 1, out)
        self.assertIn("a hard link to the source, not a copy", out)
        self.assertIn("SKIP tests", out)
        self.assert_source_untouched(out)

    @unittest.skipIf(os.name == "nt", "hard links in the fake installer use ln")
    def test_a_hard_link_to_another_file_of_the_checkout_is_not_a_copy(self):
        # the same bytes, an independent source path: only the link count shows that the install shares a checkout file
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        shutil.copy(self.source_skill_md, os.path.join(other, "SKILL.md"))
        rc, out = self.check("otherlink")
        self.assertEqual(rc, 1, out)
        self.assertIn("a file with more than one hard link, not an independent copy: SKILL.md", out)
        self.assertIn("SKIP tests", out)
        with open(os.path.join(other, "SKILL.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.source_text, out)          # nothing wrote through the link

    @unittest.skipIf(os.name == "nt", "symbolic links")
    def test_a_dangling_link_gives_four_rows_not_a_traceback(self):
        e = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""), FAKE_NPX_SAMPLE=SAMPLE, FAKE_NPX_MODE="dangling",
                 FAKE_ROOT=self.root, TMPDIR=self.own_tmp)
        r = subprocess.run([sys.executable, SCRIPT, "--root", self.root, "--format", "json"], capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        rows = [(c["name"], c["status"]) for c in json.loads(r.stdout)["checks"]]
        self.assertEqual(rows, [("list", "PASS"), ("install", "FAIL"), ("tests", "SKIP"), ("smoke", "SKIP")])
        self.assertIn("a link, not a copy: .claude/skills/%s/SKILL.md" % SKILL, json.loads(r.stdout)["checks"][1]["detail"])

    def test_an_installed_file_with_other_bytes(self):
        rc, out = self.check("truncate")
        self.assertEqual(rc, 1, out)
        self.assertIn("installed files differ from the source: scripts/tool.py", out)
        self.assertIn("SKIP tests", out)

    @unittest.skipIf(os.name == "nt", "no executable bit")
    def test_an_installed_file_that_lost_its_executable_bit(self):
        rc, out = self.check("nox")
        self.assertEqual(rc, 1, out)
        self.assertIn("the executable bit differs from the source: scripts/tool.py", out)

    def test_a_runner_that_runs_no_test(self):
        with open(os.path.join(self.root, "tests", "run.py"), "w", encoding="utf-8") as fh:
            fh.write(NO_TEST_RUNNER)                         # exits 0 and prints no `Ran N tests`
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("no test ran", out)

    def test_an_install_that_holds_tests(self):
        rc, out = self.check("tests")
        self.assertEqual(rc, 1, out)
        self.assertIn("the install holds tests (they live in the repository's tests/ and are never installed): tests, "
                      "tests/test_x.py", out)

    def test_a_script_that_needs_the_test_kit_fails_the_smoke_row(self):
        self.tool(TOOL % "import testkit  # planted: a shipped script that needs the test kit\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("PASS tests", out)                     # the test never starts the script
        self.assertIn("FAIL smoke", out)
        self.assertIn("No module named 'testkit'", out)

    def test_every_command_and_module_is_started_alone(self):
        # every command is started, not only the first: a later one that reads a file by a relative path, and a helper module
        # that needs the test kit, must fail
        path = os.path.join(self.root, "skills", SKILL, "scripts", "zdiag.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\nimport sys\nsys.dont_write_bytecode = True\n\n\ndef main():\n"
                     "    open('fixtures/real_errors.json').close()\n    return 0\n\n\nif __name__ == '__main__':\n"
                     "    sys.exit(main())\n")
        os.chmod(path, 0o755)
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL smoke", out)
        self.assertIn("scripts/zdiag.py --help from an empty folder", out)
        os.remove(path)
        with open(os.path.join(self.root, "skills", SKILL, "scripts", "helper.py"), "w", encoding="utf-8") as fh:
            fh.write("import sys\nsys.dont_write_bytecode = True\nimport testkit\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("scripts/helper.py: does not import in a clean process", out)

    def test_a_listed_skill_of_another_family(self):
        with open(SAMPLE, encoding="utf-8") as fh:
            text = fh.read()
        corner = text.index(chr(0x2514) + "  Use --skill")
        sample = os.path.join(self.tmp, "sample-extra.txt")
        with open(sample, "w", encoding="utf-8") as fh:
            fh.write(text[:corner] + chr(0x2502) + "    analytics-helper\n" + text[corner:])
        rc, out = self.check(FAKE_NPX_SAMPLE=sample)
        self.assertEqual(rc, 1, out)
        self.assertIn("not in the catalog: analytics-helper", out)

    def test_an_extra_file_in_the_install(self):
        rc, out = self.check("extrafile")
        self.assertEqual(rc, 1, out)
        self.assertIn("files the source does not have: extra.txt", out)


if __name__ == "__main__":
    unittest.main()
