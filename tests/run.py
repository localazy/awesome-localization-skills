#!/usr/bin/env python3
"""Run the tests of one skill: the one runner of tests/<skill>/.

  python3 tests/run.py i18n-lint-catalogs                     # every group of the skill in skills/i18n-lint-catalogs
  python3 tests/run.py i18n-lint-catalogs --skill-dir DIR     # the same tests against another copy (installed, or copied alone)
  python3 tests/run.py i18n-lint-catalogs --group .           # one group (`.`: the test_*.py files of tests/<skill> itself)
  python3 tests/run.py i18n-lint-catalogs -k plural           # only the tests whose name matches (unittest -k)
  python3 tests/run.py i18n-lint-catalogs --list              # the loaded tests, one line each: `<group> <module>.<Class>.<method>`
  python3 tests/run.py i18n-lint-catalogs -v                  # one line per test

A group is tests/<skill> itself when it holds a test_*.py (its name is `.`) and every direct subfolder that holds one (its
name is the folder name). Folders named fixtures, expected, node_modules or __pycache__, and names that start with `_` or
`.`, are never groups. Each group runs in its own child process, in sorted order:
`python3 -B tests/_kit/boot.py <group folder>`, which puts tests/_kit on sys.path inside that process and runs unittest
discovery with `-s <group> -t <group> -p 'test_*.py'` (one process per group, so module names cannot collide). The child
starts in a fresh empty folder (removed after it), never in the group or the repository: a test finds its fixtures by
absolute path (from `os.path.dirname(os.path.abspath(__file__))`), and a script it starts that reads a file by a relative
path fails here as it would where it is installed. Its environment is this one plus SKILL_DIR (the skill under test:
--skill-dir, else skills/<skill> next to tests/) and PYTHONDONTWRITEBYTECODE=1, without PYTHONPATH, PYTHONHOME and
PYTHONSTARTUP: a script that a test starts sees no kit and no repository. A test finds the skill with `testkit.skill_dir()`.

The golden switch: `UPDATE_GOLDEN=1 python3 tests/run.py <skill>` rewrites that skill's goldens (only the value 1).

Exit codes: 0 every group passed and every group ran at least one test; 1 a group failed, or a group loaded no test (with
-k: no group had a matching test); 2 usage error (an unknown skill or group, a skill folder that does not exist).
"""
import sys
sys.dont_write_bytecode = True
import argparse
import os
import shutil
import subprocess
import tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(TESTS, "_kit")
NOT_GROUPS = ("fixtures", "expected", "node_modules", "__pycache__")
NO_TESTS = 5                 # boot.py's exit code when the group loaded no test (the code unittest uses from 3.12 on)


def has_tests(folder):
    return any(f.startswith("test_") and f.endswith(".py") and os.path.isfile(os.path.join(folder, f)) for f in os.listdir(folder))


def groups(skill_tests):
    """[(name, folder)]: `.` for the skill's own folder when it holds a test_*.py, then each direct subfolder that does."""
    out = [(".", skill_tests)] if has_tests(skill_tests) else []
    for name in sorted(os.listdir(skill_tests)):
        folder = os.path.join(skill_tests, name)
        if (os.path.isdir(folder) and name not in NOT_GROUPS and not name.startswith(("_", ".")) and has_tests(folder)):
            out.append((name, folder))
    return out


def child_env(skill_dir):
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        env.pop(name, None)
    env["SKILL_DIR"] = skill_dir
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("skill", help="the skill: a folder under tests/")
    ap.add_argument("--skill-dir", metavar="DIR", help="the skill folder under test (default: skills/<skill> next to tests/)")
    ap.add_argument("--group", metavar="NAME", help="run only this group (`.` is the skill's own folder)")
    ap.add_argument("-k", dest="patterns", action="append", default=[], metavar="PATTERN",
                    help="only tests whose name matches (unittest -k; repeatable)")
    ap.add_argument("--list", action="store_true", help="print the loaded tests, `<group> <module>.<Class>.<method>`; run nothing")
    ap.add_argument("-v", "--verbose", action="store_true", help="one line per test")
    a = ap.parse_args(argv)
    skill_tests = os.path.join(TESTS, a.skill)
    if a.skill.startswith(("_", ".")) or os.sep in a.skill or "/" in a.skill or not os.path.isdir(skill_tests):
        print("error: no tests for %r: tests/%s is not a folder" % (a.skill, a.skill), file=sys.stderr)
        return 2
    skill_dir = os.path.abspath(a.skill_dir or os.path.join(os.path.dirname(TESTS), "skills", a.skill))
    if not os.path.isdir(skill_dir):
        print("error: the skill folder %s does not exist" % skill_dir, file=sys.stderr)
        return 2
    found = groups(skill_tests)
    if a.group is not None:
        found = [g for g in found if g[0] == a.group]
        if not found:
            print("error: tests/%s has no group %r" % (a.skill, a.group), file=sys.stderr)
            return 2
    if not found:
        print("FAILED: tests/%s holds no test_*.py, in itself or in a direct subfolder" % a.skill)
        return 1
    env = child_env(skill_dir)
    extra = [w for p in a.patterns for w in ("-k", p)]
    failed, empty = [], []
    for name, folder in found:
        cmd = [sys.executable, "-B", os.path.join(KIT, "boot.py"), folder] + extra + (["-v"] if a.verbose else [])
        cwd = tempfile.mkdtemp(prefix="run-group-")          # an empty folder: no group finds a file by a relative path
        try:
            if a.list:
                r = subprocess.run(cmd + ["--list"], cwd=cwd, env=env, stdout=subprocess.PIPE, universal_newlines=True)
                for line in r.stdout.splitlines():
                    print("%s %s" % (name, line))
                code = r.returncode
            else:
                print("== %s" % name, flush=True)
                code = subprocess.call(cmd, cwd=cwd, env=env)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)
        if code == NO_TESTS:
            empty.append(name)
        elif code != 0:
            failed.append(name)
    if a.patterns and empty and len(empty) < len(found):
        empty = []                          # with -k, a group without a matching test is not a failure, unless every one is
    for name in empty:
        print("FAILED: group %s of %s loaded no test" % (name, a.skill), file=sys.stderr)
    if failed:
        print("FAILED: %s" % ", ".join(failed), file=sys.stderr)
    if failed or empty:
        return 1
    if not a.list:
        print("all %d group(s) of %s passed" % (len(found), a.skill))
    return 0


if __name__ == "__main__":
    sys.exit(main())
