"""Tests for tools/release_check.py (stdlib only). Full runs use a throwaway copy of the repository."""
import json
import os
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import release_check as rc  # noqa: E402


def ignore(src, names):
    """The copy leaves out Git, caches and a private notes folder if the checkout has one (never part of a release)."""
    out = {n for n in names if n in (".git", "__pycache__") or n.endswith(".pyc")}
    if os.path.abspath(src) == REPO:
        out |= {n for n in names if n == "research"}
    return out


class Base(unittest.TestCase):
    """Every test works on a throwaway copy of the repository, never on the real tree."""
    template = None

    @classmethod
    def setUpClass(cls):
        cls.template = os.path.join(tempfile.mkdtemp(prefix="release-template-"), "repo")
        shutil.copytree(REPO, cls.template, ignore=ignore)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(os.path.dirname(cls.template), ignore_errors=True)

    def setUp(self):
        parent = tempfile.mkdtemp(prefix="release-test-")
        self.addCleanup(shutil.rmtree, parent, True)
        self.root = os.path.join(parent, "repo")
        shutil.copytree(self.template, self.root)

    def p(self, rel):
        return os.path.join(self.root, rel)

    def read(self, rel):
        with open(self.p(rel), encoding="utf-8", newline="") as fh:
            return fh.read()

    def write(self, rel, text):
        with open(self.p(rel), "w", encoding="utf-8", newline="") as fh:
            fh.write(text)

    def edit(self, rel, old, new, count=1):
        t = self.read(rel)
        self.assertIn(old, t, "test setup: %r not in %s" % (old[:50], rel))
        self.write(rel, t.replace(old, new, count))


class Parse(unittest.TestCase):
    def test_changelog_sections(self):
        text = "# Changelog\n\n## [Unreleased]\n\n## [0.3.0] - 2027-01-02\n\n- x\n\n## [0.2.0] - 2026-11-29\n"
        secs, unrel = rc.parse_changelog(text)
        self.assertEqual(secs, [("0.3.0", "2027-01-02"), ("0.2.0", "2026-11-29")])
        self.assertEqual(unrel, "")

    def test_unreleased_with_entries(self):
        _s, unrel = rc.parse_changelog("## [Unreleased]\n\n### Added\n- thing\n\n## [0.1.0] - 2026-01-01\n")
        self.assertIn("thing", unrel)

    def test_vkey_orders_numerically(self):
        self.assertGreater(rc.vkey("0.10.0"), rc.vkey("0.9.9"))

    def test_fake_hex(self):
        self.assertTrue(rc.is_fake_hex("0123456789abcdef" * 4))
        self.assertTrue(rc.is_fake_hex("fedcba9876543210" * 4))
        self.assertTrue(rc.is_fake_hex("a" * 64))
        self.assertFalse(rc.is_fake_hex("3f9c2b7a1d4e8f60" + "5a7c9e1b3d2f4a68" + "0b1c2d3e4f5a6b7c" + "8d9e0f1a2b3c4d5f"))


class Full(Base):
    def check(self, **kw):
        return rc.run_checks(self.root, **kw)

    def statuses(self, res):
        return {c: s for c, s, _m in res.items}

    def test_clean_copy_is_ready(self):
        res = self.check()
        self.assertFalse(res.failed, res.items)
        st = self.statuses(res)
        self.assertEqual(st["git"], "skip")
        self.assertEqual(st["changelog"], "ok")

    def test_version_drift_changelog_and_expectation(self):
        self.write("VERSION", "0.2.1\n")
        res = self.check(only={"version", "changelog"})
        st = self.statuses(res)
        self.assertEqual(st["version"], "FAIL")
        self.assertEqual(st["changelog"], "FAIL")
        res = self.check(expect="9.9.9", only={"version"})
        self.assertIn("9.9.9", [m for c, s, m in res.items if c == "version"][0])

    def newest_heading(self):
        return next(l for l in self.read("CHANGELOG.md").splitlines(True) if l.startswith("## ["))

    def test_changelog_unreleased_entries_block_the_release(self):
        newest = self.newest_heading()
        self.edit("CHANGELOG.md", newest, "## [Unreleased]\n\n### Added\n- not yet released\n\n" + newest)
        self.assertEqual(self.statuses(self.check(only={"changelog"}))["changelog"], "FAIL")

    def test_a_link_that_compares_a_tag_with_main_is_flagged(self):
        warns = lambda: [m for c, s, m in self.check(only={"changelog"}).items if c == "changelog" and s == "warn"]
        self.assertEqual(warns(), [])
        text = self.read("CHANGELOG.md")
        old = next(l for l in text.splitlines() if l.startswith("[1.0.0]:"))
        self.edit("CHANGELOG.md", old, "[1.0.0]: https://example.com/compare/v1.0.0...HEAD")
        self.assertIn("shares no history with main", " ".join(warns()))

    def test_changelog_with_newer_version_fails(self):
        newest = self.newest_heading()
        self.edit("CHANGELOG.md", newest, "## [99.0.0] - 2099-01-01\n\n" + newest)
        self.assertEqual(self.statuses(self.check(only={"changelog"}))["changelog"], "FAIL")

    def test_the_checks_run_no_generator(self):
        self.assertNotIn("generated", rc.CHECKS)
        self.assertEqual(sorted(c for c, _s, _m in self.check().items), sorted(rc.CHECKS))

    def test_marketplace_entry_with_its_own_version_fails(self):
        mk = json.loads(self.read(".claude-plugin/marketplace.json"))
        mk["plugins"][0]["version"] = "0.2.0"
        self.write(".claude-plugin/marketplace.json", json.dumps(mk, indent=2) + "\n")
        self.assertEqual(self.statuses(self.check(only={"version"}))["version"], "FAIL")

    def test_secret_outside_fixtures_fails_and_fake_in_fixtures_passes(self):
        real = "123456-" + "3f9c2b7a1d4e8f60" + "5a7c9e1b3d2f4a68" + "0b1c2d3e4f5a6b7c" + "8d9e0f1a2b3c4d5f"
        self.write("notes.md", "key: %s\n" % real)
        res = self.check(only={"secrets"})
        self.assertEqual(self.statuses(res)["secrets"], "FAIL")
        msg = [m for c, s, m in res.items if c == "secrets" and s == "FAIL"][0]
        self.assertNotIn(real, msg, "a finding must never print the value")
        os.remove(self.p("notes.md"))
        os.makedirs(self.p("tests/demo-skill/fixtures"), exist_ok=True)
        self.write("tests/demo-skill/fixtures/k.txt", "fakekey 123456-%s\n" % ("0123456789abcdef" * 4))
        self.assertEqual(self.statuses(self.check(only={"secrets"}))["secrets"], "ok")

    def test_private_key_block_fails(self):
        self.write("x.pem", "-----BEGIN RSA " + "PRIVATE KEY-----\nabc\n")
        self.assertEqual(self.statuses(self.check(only={"secrets"}))["secrets"], "FAIL")

    def test_git_dirty_tree_and_taken_tag(self):
        def git(*a):
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(a), cwd=self.root, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("add", "-A")
        git("commit", "-qm", "init")
        res = self.check(only={"git"})
        self.assertEqual([c for c, _s, _m in res.items], ["git"])       # the version is read for the tags, but adds no row
        self.assertEqual(self.statuses(res)["git"], "ok")
        tag = "v" + self.read("VERSION").strip()
        git("tag", tag)
        self.assertEqual(self.statuses(self.check(only={"git"}))["git"], "FAIL")     # so the version reached check_git
        git("tag", "-d", tag)
        self.write("dirty.txt", "x")
        self.assertEqual(self.statuses(self.check(only={"git"}))["git"], "FAIL")


class Cli(unittest.TestCase):
    def test_help_and_usage(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "release_check.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("--tests", r.stdout)
        r = subprocess.run([sys.executable, os.path.join(HERE, "release_check.py"), "--version", "abc"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, os.path.join(HERE, "release_check.py"), "--root", tempfile.gettempdir()], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
