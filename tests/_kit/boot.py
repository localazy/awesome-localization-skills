#!/usr/bin/env python3
"""Run one test group (started by tests/run.py; not meant to be run by hand).

  python3 -B tests/_kit/boot.py GROUP_FOLDER [-k PATTERN ...] [-v] [--list]

Puts tests/_kit on sys.path inside this process (never through PYTHONPATH, so a script that a test starts does not see the
kit), then runs unittest discovery with `-s GROUP -t GROUP -p 'test_*.py'`. --list prints the id of every loaded test,
`<module>.<Class>.<method>`, one per line, repeated when a test is loaded twice, and runs nothing.
Exit codes: 0 every test passed, 1 a test failed, a fixture (setUpClass, setUpModule) failed or a module could not be loaded
(whatever the number of tests that ran), 5 no test was loaded and nothing failed, 2 usage error.
"""
import sys
sys.dont_write_bytecode = True
import os
import unittest

KIT = os.path.dirname(os.path.abspath(__file__))
NO_TESTS = 5


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            for sub in flatten(test):
                yield sub
        else:
            yield test


def main(argv):
    args = list(argv)
    listing = "--list" in args
    verbose = "-v" in args
    args = [x for x in args if x not in ("--list", "-v")]
    if not args or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    group, rest = os.path.abspath(args[0]), args[1:]
    patterns = []
    while rest:
        if rest[0] == "-k" and len(rest) > 1:
            patterns.append(rest[1])
            rest = rest[2:]
        else:
            print("boot.py: unknown argument %r" % rest[0], file=sys.stderr)
            return 2
    if KIT not in sys.path:
        sys.path.insert(0, KIT)
    if listing:
        loader = unittest.TestLoader()
        if patterns:
            loader.testNamePatterns = ["*%s*" % p if "*" not in p else p for p in patterns]
        tests = list(flatten(loader.discover(group, pattern="test_*.py", top_level_dir=group)))
        for test in tests:
            print(test.id())
        if loader.errors or any(t.id().startswith("unittest.loader._FailedTest.") for t in tests):
            return 1
        return 0 if tests else NO_TESTS
    words = ["python3 -m unittest", "discover", "-s", group, "-t", group, "-p", "test_*.py"]
    words += [w for p in patterns for w in ("-k", p)] + (["-v"] if verbose else [])
    prog = unittest.main(module=None, argv=words, exit=False)
    result = prog.result
    if not result.wasSuccessful():
        return 1                          # a failed setUpClass runs no test, and it is a failure, not "no test"
    if result.testsRun == 0:
        print("boot.py: no test was loaded from %s" % group, file=sys.stderr)
        return NO_TESTS
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
