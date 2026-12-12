#!/usr/bin/env python3
"""Simulate "installed alone": copy each skill and its outside tests to two separate temp folders and run the tests there.

The skill goes to $TMP/s/<skill> (alone in its parent, so a test that cross-checks a sibling skips) and tests/run.py,
tests/_kit/ and tests/<skill>/ go to $TMP/t/; then every shipped module of the copy is imported alone in a clean process
(import_problems: `python3 -I`, no PYTHONPATH, an empty working folder), so a module that needs the test kit, the repository
or a file named by a relative path fails here even when a test imports it in the kit's interpreter; then
`python3 $TMP/t/run.py <skill> --skill-dir $TMP/s/<skill>` runs with $TMP as the working folder (each group starts in an
empty folder of its own). Nothing of the repository is reachable by a relative path, so a test or a script that still reads
the repository fails here. Without tests/run.py every skill that has tests fails (the runner is missing, not the suite).
Usage: check_standalone.py [skill ...]     Exit 0 all pass, 1 any failure.
tools/check.py runs the same copies in parallel (group `standalone`) with the helpers below.
"""
import os
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def copy_skill(root, name, tmp):
    """Copy skills/<name> of `root` alone into the folder `tmp` (without __pycache__); return the copy's path."""
    dst = os.path.join(tmp, name)
    shutil.copytree(os.path.join(root, "skills", name), dst, ignore=IGNORE)
    return dst


def copy_tests(root, name, tmp):
    """Copy tests/run.py, tests/_kit/ and tests/<name>/ of `root` into the folder `tmp` (created); return `tmp`."""
    src = os.path.join(root, "tests")
    os.makedirs(tmp, exist_ok=True)
    shutil.copy2(os.path.join(src, "run.py"), os.path.join(tmp, "run.py"))
    shutil.copytree(os.path.join(src, "_kit"), os.path.join(tmp, "_kit"), ignore=IGNORE)
    shutil.copytree(os.path.join(src, name), os.path.join(tmp, name), ignore=IGNORE)
    return tmp


def has_tests(root, name):
    """True when the repository has a tests/<name> folder (whether the runner is there is has_runner's question)."""
    return os.path.isdir(os.path.join(root, "tests", name))


def has_runner(root):
    """True when the repository has the one runner, tests/run.py (its loss fails every suite, never skips it)."""
    return os.path.isfile(os.path.join(root, "tests", "run.py"))


NO_RUNNER = "tests/run.py is missing: the tests of tests/%s cannot run"
# The module's own folder first, as when it runs; sys.argv holds only its name, as in a fresh interpreter that imports it.
IMPORT_CODE = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); name = sys.argv[2]; "
               "sys.argv = [name]; __import__(name)")


def clean_env():
    """The environment of a clean process: no PYTHONPATH, PYTHONHOME or PYTHONSTARTUP, no bytecode."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        env.pop(name, None)
    return env


def shipped_modules(skill_dir):
    """(folder, module name, path relative to the skill) of every *.py under the skill's scripts/, sorted."""
    out = []
    for dp, dn, fn in os.walk(os.path.join(skill_dir, "scripts")):
        dn[:] = sorted(d for d in dn if d != "__pycache__")
        for f in sorted(fn):
            if f.endswith(".py"):
                out.append((dp, f[:-3], os.path.relpath(os.path.join(dp, f), skill_dir).replace(os.sep, "/")))
    return out


def import_problems(skill_dir, timeout=60):
    """Each shipped module imported alone in a clean process (python3 -I -B, clean_env) started in an empty folder: a module
    that imports the test kit, reads the repository or opens a file by a relative path when it is imported fails.
    Returns the problems, one line each; an import that writes into the working folder is one too."""
    problems = []
    empty = tempfile.mkdtemp(prefix="import-check-")
    try:
        for folder, module, rel in shipped_modules(skill_dir):
            try:
                r = subprocess.run([sys.executable, "-I", "-B", "-c", IMPORT_CODE, folder, module], cwd=empty, env=clean_env(),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                problems.append("%s: the import did not end within %d s" % (rel, timeout))
                continue
            if r.returncode:
                last = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["exit %d" % r.returncode]
                problems.append("%s: does not import in a clean process: %s" % (rel, last[0]))
        left = sorted(os.listdir(empty))
        if left:
            problems.append("importing the modules wrote into the working folder: %s" % ", ".join(left[:5]))
    finally:
        shutil.rmtree(empty, ignore_errors=True)
    return problems


def runner_command(tests_root, skill, skill_dir):
    """The command that runs the tests of `skill` (under `tests_root`) against `skill_dir`; None without tests_root/run.py or
    tests_root/<skill>."""
    if not (os.path.isfile(os.path.join(tests_root, "run.py")) and os.path.isdir(os.path.join(tests_root, skill))):
        return None
    return [sys.executable, os.path.join(tests_root, "run.py"), skill, "--skill-dir", skill_dir]


def stage(root, name, tmp):
    """Both copies in `tmp` (s/<name> and t/); return the command to run with `tmp` as the working folder."""
    skill_dir = copy_skill(root, name, os.path.join(tmp, "s"))
    tests_root = copy_tests(root, name, os.path.join(tmp, "t"))
    return runner_command(tests_root, name, skill_dir)


def main(argv):
    names = argv or sorted(d for d in os.listdir(os.path.join(ROOT, "skills")) if os.path.isdir(os.path.join(ROOT, "skills", d)))
    bad = []
    for n in names:
        if not has_tests(ROOT, n):
            print("SKIP %s (no tests/%s)" % (n, n))
            continue
        if not has_runner(ROOT):
            bad.append(n)
            print("FAIL %s\n%s" % (n, NO_RUNNER % n))
            continue
        tmp = tempfile.mkdtemp(prefix="standalone-")
        try:
            cmd = stage(ROOT, n, tmp)
            problems = import_problems(os.path.join(tmp, "s", n))
            if problems:
                bad.append(n)
                print("FAIL %s\n%s" % (n, "\n".join(problems)))
                continue
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp)
            if r.returncode:
                bad.append(n)
                print("FAIL %s\n%s" % (n, "\n".join((r.stdout + r.stderr).splitlines()[-20:])))
            else:
                print("PASS %s" % n)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print("standalone: %d skills, %d failed" % (len(names), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
