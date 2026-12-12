"""Tests for tools/textguard.py (stdlib only). Every test builds a small Git repository in a temp folder, with no user or system
Git configuration, and runs the guard on it with --root. The planted machine paths are built from pieces, because the guard
itself reads every changed file of this repository, this one too."""
import sys
sys.dont_write_bytecode = True
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "textguard.py")
MAC_HOME = "/" + "Users" + "/someone/project"
LINUX_HOME = "/" + "home" + "/someone/project"
MAC_TEMP = "/" + "private" + "/" + "tmp" + "/x"
VAR_TEMP = "/" + "var" + "/" + "folders" + "/ab/x"
NOTES = "re" + "search"        # a folder name the public scan would flag in this file's own text with a slash after it

SKILL_A = ("---\nname: skill-a\ndescription: Does a thing.\n---\n# A\n\nBody.\n\n## Files\n\n"
           "- `tests/run_tests.py`: the tests.\n- `scripts/x.py`: the script.\n")
REF_A = "Line one.\nSee `tests/fixtures/` for cases, then go on.\nLast line.\n"


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="textguard-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(self.root)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        HOME=self.tmp, XDG_CONFIG_HOME=os.path.join(self.tmp, "xdg"))
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(name, None)
        self.git("init", "-q")
        self.put("skills/skill-a/SKILL.md", SKILL_A)
        self.put("skills/skill-a/references/r.md", REF_A)
        self.put("skills/skill-a/references/my notes.md", "Keep.\nRun `tests/run_tests.py` first.\n")
        self.put("skills/skill-b/SKILL.md", "---\nname: skill-b\ndescription: Other.\n---\n# B\n")
        self.put("tools/x.py", "print(1)\n")
        self.base = self.commit("base")

    def git(self, *args):
        r = subprocess.run(["git", "-C", self.root] + list(args), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def commit(self, msg):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", "commit", "-q",
                 "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def put(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def guard(self, *args):
        r = subprocess.run([sys.executable, "-B", GUARD, "--root", self.root] + list(args), env=self.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        return r.returncode, r.stdout, r.stderr

    def assertClean(self, *args):
        code, out, err = self.guard(*args)
        self.assertEqual((code, out), (0, ""), err)


class Frontmatter(Repo):
    def test_a_body_change_is_clean(self):
        self.put("skills/skill-a/SKILL.md", SKILL_A.replace("Body.", "Another body."))
        self.commit("body")
        self.assertClean("frontmatter", self.base)

    def test_a_changed_description_fails(self):
        self.put("skills/skill-a/SKILL.md", SKILL_A.replace("Does a thing.", "Does a thing well."))
        code, out, _ = self.guard("frontmatter", self.base)
        self.assertEqual(code, 1)
        self.assertIn("skills/skill-a/SKILL.md:1: the frontmatter differs", out)

    def test_the_set_of_skills_must_be_equal(self):
        shutil.rmtree(os.path.join(self.root, "skills", "skill-b"))
        self.put("skills/skill-c/SKILL.md", "---\nname: skill-c\ndescription: New.\n---\n")
        code, out, _ = self.guard("frontmatter", self.base)
        self.assertEqual(code, 1)
        self.assertIn("skills/skill-b/SKILL.md: missing now", out)
        self.assertIn("skills/skill-c/SKILL.md: new", out)

    def test_an_unreadable_file_and_an_unknown_revision_are_exit_2(self):
        os.remove(os.path.join(self.root, "skills", "skill-a", "SKILL.md"))
        os.makedirs(os.path.join(self.root, "skills", "skill-a", "SKILL.md"))       # a folder where the file was: open() fails
        code, out, err = self.guard("frontmatter", self.base)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read skills/skill-a/SKILL.md", err)
        self.assertEqual(self.guard("frontmatter", "no-such-revision")[0], 2)


class Lines(Repo):
    RX = ("--only-old-matching", "tests/")

    def test_deleted_lines_and_deleted_clauses_are_clean(self):
        self.put("skills/skill-a/SKILL.md", SKILL_A.replace("- `tests/run_tests.py`: the tests.\n", ""))
        self.put("skills/skill-a/references/r.md", REF_A.replace("See `tests/fixtures/` for cases, then go on.", "See cases, then go on."))
        self.put("skills/skill-a/references/my notes.md", "Keep.\n")
        self.put("tools/x.py", "print(2)\n")                       # outside the protected paths: not checked
        self.commit("clean")
        self.assertClean("lines", self.base, *self.RX)

    def test_an_added_word_and_a_removed_line_without_the_pattern_fail(self):
        self.put("skills/skill-a/references/r.md", "Line one.\nSee `tests/fixtures/` for more cases, then go on.\n")
        code, out, _ = self.guard("lines", self.base, *self.RX)
        self.assertEqual(code, 1)
        self.assertIn("r.md:2: an added line that is not a removed line of its hunk", out)
        self.assertIn("r.md:3: a removed line that does not match 'tests/': Last line.", out)

    def test_one_removed_line_pays_for_one_added_line_only(self):
        self.put("skills/skill-a/references/r.md", REF_A.replace("See `tests/fixtures/` for cases, then go on.\n", "See cases.\nthen go on.\n"))
        code, out, _ = self.guard("lines", self.base, *self.RX)
        self.assertEqual(code, 1)
        self.assertIn("r.md:3: an added line", out)

    def test_a_hunk_is_matched_one_to_one_not_greedily(self):
        # a greedy match would let "alpha" take "tests/alpha beta", leaving "alpha beta" without its only predecessor
        self.put("skills/skill-a/references/r.md", "Line one.\ntests/alpha beta\ntests/alpha\nLast line.\n")
        base = self.commit("two lines")
        self.put("skills/skill-a/references/r.md", "Line one.\nalpha\nalpha beta\nLast line.\n")
        self.commit("deletions only")
        self.assertClean("lines", base, *self.RX)

    def test_a_path_with_a_space_a_new_file_and_an_untracked_file(self):
        self.put("skills/skill-a/references/my notes.md", "Keep.\nRun first.\n")
        self.put("skills/skill-a/references/new.md", "Fresh text.\n")
        self.commit("new file")
        self.put("skills/skill-a/references/sub/untracked.md", "Not committed.\n")
        code, out, _ = self.guard("lines", self.base, *self.RX)
        self.assertEqual(code, 1)
        self.assertNotIn("my notes.md", out)                       # `Run first.` is the old line with characters deleted
        self.assertIn("skills/skill-a/references/new.md:1: an added line", out)
        self.assertIn("skills/skill-a/references/sub/untracked.md:1: an added line", out)

    def test_a_deleted_file_counts_its_lines(self):
        os.remove(os.path.join(self.root, "skills", "skill-a", "references", "r.md"))
        code, out, _ = self.guard("lines", self.base, *self.RX)
        self.assertEqual(code, 1)
        self.assertIn("r.md:1: a removed line", out)
        self.assertNotIn("r.md:2:", out)
        self.assertEqual(self.guard("lines", self.base, "--only-old-matching", ".")[0], 0)

    def test_a_bad_expression_and_an_unknown_revision_are_exit_2(self):
        self.assertEqual(self.guard("lines", self.base, "--only-old-matching", "(")[0], 2)
        self.assertEqual(self.guard("lines", "no-such-revision", *self.RX)[0], 2)


class Paths(Repo):
    def test_no_changed_path_and_a_harmless_change_are_clean(self):
        self.assertClean("paths", self.base)
        self.put("tools/x.py", "print('/tmp is not on the list')\n")
        self.commit("harmless")
        self.assertClean("paths", self.base)

    def test_each_pattern_is_found_in_a_changed_file(self):
        for i, path in enumerate((MAC_HOME, LINUX_HOME, MAC_TEMP, VAR_TEMP)):
            self.put("docs/n%d.md" % i, "line\nsee %s here\n" % path)
        self.commit("planted")
        code, out, _ = self.guard("paths", self.base)
        self.assertEqual(code, 1)
        for i in range(4):
            self.assertIn("docs/n%d.md:2: " % i, out)

    def test_a_path_with_a_space_in_its_name(self):
        self.put("docs/my notes.md", "cd %s\n" % MAC_HOME)
        self.commit("space")
        code, out, _ = self.guard("paths", self.base)
        self.assertEqual(code, 1)
        self.assertIn("docs/my notes.md:1: a macOS home-folder path", out)

    def test_a_line_that_stands_at_the_base_is_not_counted(self):
        self.put("docs/old.md", "history: %s\n" % LINUX_HOME)
        base = self.commit("history")
        self.put("docs/old.md", "history: %s\nmore\n" % LINUX_HOME)
        self.commit("touched")
        self.assertClean("paths", base)
        self.put("docs/old.md", "history: %s\nmore\nhistory: %s\n" % (LINUX_HOME, LINUX_HOME))
        self.commit("added twice")
        code, out, _ = self.guard("paths", base)
        self.assertEqual(code, 1)
        self.assertIn("docs/old.md:3: a home-folder path", out)

    def test_a_deleted_file_is_not_read(self):
        self.put("docs/gone.md", "x %s\n" % VAR_TEMP)
        base = self.commit("planted before")
        os.remove(os.path.join(self.root, "docs", "gone.md"))
        self.commit("deleted")
        self.assertClean("paths", base)

    def test_the_commit_is_read_not_the_working_tree(self):
        # the bytes come from the commit too, not from the working tree: an edit that was never committed must not hide a
        # committed line
        self.put("docs/n.md", "see %s here\n" % MAC_HOME)
        self.commit("planted")
        self.put("docs/n.md", "clean now, but only on disk\n")
        code, out, _ = self.guard("paths", self.base)
        self.assertEqual(code, 1)
        self.assertIn("docs/n.md:1: a macOS home-folder path", out)
        self.commit("cleaned")
        self.assertClean("paths", self.base)
        self.put("docs/n.md", "on disk only: %s\n" % MAC_HOME)                  # not committed: not what HEAD certifies
        self.assertClean("paths", self.base)

    def test_a_path_that_head_does_not_hold_as_a_file_is_exit_2(self):
        self.git("update-index", "--add", "--cacheinfo", "160000,%s,docs/sub" % ("1" * 40))   # a submodule entry
        self.git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "sub")
        code, out, err = self.guard("paths", self.base)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read docs/sub at HEAD", err)

    def test_skip_leaves_a_file_or_a_folder_out(self):
        self.put(NOTES + "/plan.md", "the pattern is %s\n" % MAC_TEMP)
        self.put(NOTES + "/sub/review.md", "and %s\n" % MAC_TEMP)
        self.commit("quotes")
        self.assertEqual(self.guard("paths", self.base)[0], 1)
        self.assertEqual(self.guard("paths", self.base, "--skip", NOTES + "/plan.md")[0], 1)
        self.assertClean("paths", self.base, "--skip", NOTES + "/plan.md", "--skip", NOTES + "/sub/")

    def test_the_guard_does_not_match_its_own_source(self):
        sys.path.insert(0, HERE)
        try:
            import textguard
        finally:
            sys.path.remove(HERE)
        for path in (GUARD, os.path.abspath(__file__)):
            with open(path, "rb") as fh:
                data = fh.read()
            self.assertEqual([n for n, rx in textguard.PATH_PATTERNS if rx.search(data)], [], path)



# The planted items of mode `public`, built from pieces: this file ships, and the scan reads it too.
KT_NAME = "Locale" + "Provider" + ".kt"
SERVER_REPO = "server" + "-backend"
PACKAGE = "src/main/kotlin/com" + "/localazy/" + "mcp/Tool.java"
RESOURCE = "src/main/resources/" + "locales" + "/plurals.json"
INTERNAL = "/" + "internal" + "/notes.md"
STAGING = "staging.corp" + ".example"
UNLISTED = "https://" + STAGING + "/api"
HOSTS = {"hosts": ["example.com", "docs.example.com", "localazy.com", "127.0.0.1", "github.com"]}
NAMES = {"localazy_names": ["localazy-notes"], "repositories": ["public-repo"]}
BACKEND_CLASS = "backend " + "Tags" + "Check"
PRIVATE_NAME = "localazy" + "-skills"
PRIVATE_REPO = "github.com/localazy/" + "secret-repo"
APP_PHRASES = ("the S" + "PA run", "a ground" + " truth round", "apps/product" + "-web", "measured" + " on three apps")


class Public(unittest.TestCase):
    """Mode `public` on a plain folder: the patterns, the decoded JSON values, the asset pins and the host list."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="textguard-public-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.tree = os.path.join(self.tmp, "tree")
        self.put("README.md", "See https://docs.example.com/x and write to team@localazy.com.\n"
                              "An Android app keeps strings in app/src/main/res/values/strings.xml; server-side code is out of scope.\n"
                              "Source: https://github.com/example/some-repo and java.net.URI; notes in localazy-notes.md.\n")
        self.put("skills/a/SKILL.md", "---\nname: a\n---\nCalls http://127.0.0.1:8080/ in a test.\n")
        self.icon = os.urandom(64) + b"\0"
        with open(os.path.join(self.tree, "icon.png"), "wb") as fh:
            fh.write(self.icon)
        self.pins = {"icon.png": {"mode": "100644", "sha256": __import__("hashlib").sha256(self.icon).hexdigest()}}
        self.lists()

    def put(self, rel, text):
        p = os.path.join(self.tree, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def lists(self, hosts=None, names=None):
        import json
        self.put("tools/public_assets.json", json.dumps({"files": self.pins}))
        self.put("tools/public_hosts.json", json.dumps(hosts if hosts is not None else HOSTS))
        self.put("tools/public_names.json", json.dumps(names if names is not None else NAMES))

    def run_public(self, *extra):
        r = subprocess.run([sys.executable, "-B", GUARD, "public", "--tree", self.tree] + list(extra), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        return r.returncode, r.stdout, r.stderr

    def assertFinds(self, rel, text, what):
        self.put(rel, text)
        code, out, err = self.run_public()
        self.assertEqual(code, 1, err)
        self.assertIn(what, out)
        os.remove(os.path.join(self.tree, rel))
        self.assertEqual(self.run_public()[:2], (0, ""))

    def test_a_clean_tree_passes(self):
        code, out, err = self.run_public("--hosts-report")
        self.assertEqual((code, out), (0, ""), err)
        for host in ("docs.example.com", "localazy.com", "127.0.0.1", "github.com"):
            self.assertIn(host, err)          # the report names every host found, listed or not

    def test_each_server_pattern_fails(self):
        self.assertEqual(self.run_public()[:2], (0, ""))
        self.assertFinds("docs/a.md", "Read in %s.\n" % KT_NAME, "a server source file")
        self.assertFinds("docs/a.md", "The %s repository.\n" % SERVER_REPO, "a server repository name")
        self.assertFinds("docs/a.md", "See %s\n" % PACKAGE, "a server package path")
        self.assertFinds("docs/a.md", "From %s\n" % RESOURCE, "a server resource folder")
        self.assertFinds("docs/a.md", "src/main/kotlin with %s\n" % SERVER_REPO, "a server source path")
        self.assertFinds("docs/a.md", "Detail: %s/plan.md\n" % NOTES, "a pointer to private material")
        self.assertFinds("docs/a.md", "Detail: %s\n" % INTERNAL, "a pointer to private material")
        self.assertFinds("docs/a.md", "Ran in %s\n" % MAC_HOME, "a macOS home-folder path")
        self.assertFinds("docs/a.md", "Ran in %s\n" % VAR_TEMP, "a per-user temp-folder path")
        self.assertFinds("docs/%s.md" % SERVER_REPO, "x\n", "in the path")

    def test_names_from_localazys_own_codebase_fail(self):
        self.assertFinds("docs/a.md", "Read in the %s rule.\n" % BACKEND_CLASS, "a backend class name")
        self.assertFinds("docs/a.md", "The plugin %s.\n" % PRIVATE_NAME, "the Localazy name %s is not in" % PRIVATE_NAME)
        self.assertFinds("docs/a.md", "See https://%s.\n" % PRIVATE_REPO, "the repository localazy/" + "secret-repo is not in")
        for phrase in APP_PHRASES:
            self.assertFinds("docs/a.md", "Counted in %s.\n" % phrase, "a result tied to one internal app")
        self.put("docs/a.md", "See https://github.com/localazy/" + "public-repo, the file localazy-notes.md and @localazy/cli.\n"
                              "Android keeps app/src/main/res/values; server = MockServer(); a measured value, not measured on purpose.\n")
        self.assertEqual(self.run_public()[:2], (0, ""))                # listed names, an npm scope and ordinary words pass
        self.lists(names={"localazy_names": ["localazy-notes", PRIVATE_NAME], "repositories": ["public-repo"]})
        self.put("docs/a.md", "The plugin %s.\n" % PRIVATE_NAME)
        self.assertEqual(self.run_public()[:2], (0, ""))                # a name passes once someone lists it

    def test_a_count_from_a_real_app_fails(self):
        # numbers presented as the result of one real application; the phrases are built from pieces so this file passes its own guard
        real = "real " + "app"
        for line in ("Looser gates were tried on a %s: 36 to 67 extra pool rows." % real, "It added 58 pool rows on a %s." % real,
                     "A %s had {0} in the source and {guestName} in the translation." % ("real " + "catalog"),
                     "A " + "truth " + "example: a default text in a service."):
            self.assertFinds("docs/a.md", line + "\n", "a count credited to a real application")
        self.put("docs/a.md", "Prefer the API for a %s. Fewer than 20 hits is too few; the 3 forms of CLDR.\n" % ("real " + "project"))
        self.assertEqual(self.run_public()[:2], (0, ""))

    def test_a_localazy_name_in_a_path_fails(self):
        self.assertFinds(os.path.join("skills", PRIVATE_NAME, "SKILL.md"), "x\n", "the Localazy name %s is not in" % PRIVATE_NAME)

    def test_a_json_value_is_scanned_decoded(self):
        escaped = "".join("\\u%04x" % ord(c) for c in NOTES) + "/plan.md"       # the JSON text spells the name in escapes
        self.assertFinds("data.json", '{"source": "%s"}\n' % escaped, "data.json:0: a pointer to private material")

    def test_binary_files_need_a_pin(self):
        self.assertEqual(self.run_public()[:2], (0, ""))
        with open(os.path.join(self.tree, "icon.png"), "ab") as fh:
            fh.write(b"x")
        code, out, _e = self.run_public()
        self.assertEqual(code, 1)
        self.assertIn("icon.png:0: differs from its pin", out)
        with open(os.path.join(self.tree, "logo.png"), "wb") as fh:
            fh.write(b"\x89PNG\0")
        self.assertIn("logo.png:0: a file that is not UTF-8 text", self.run_public()[1])
        os.remove(os.path.join(self.tree, "icon.png"))
        self.assertIn("icon.png:0: pinned in", self.run_public()[1])

    def test_hosts_must_be_listed(self):
        self.assertEqual(self.run_public()[:2], (0, ""))
        self.assertFinds("docs/a.md", "Call %s now.\n" % UNLISTED, "the host %s is not in" % STAGING)
        corp = "corp" + ".example.com"
        self.assertFinds("docs/a.md", "Mail ops@%s.\n" % corp, "the host %s is not in" % corp)
        admin = "admin.localazy" + ".com"
        self.assertFinds("docs/a.md", "Open %s in a browser.\n" % admin, "the host %s is not in" % admin)
        self.put("docs/a.md", "Use https://user:pw@" + "Example.COM:8443/x\n")     # user, port and case are normalised
        self.assertEqual(self.run_public()[:2], (0, ""))
        self.lists(hosts={"hosts": ["example.com", "localazy.com", "127.0.0.1", "github.com"]})
        code, out, _e = self.run_public()
        self.assertEqual(code, 1)
        self.assertIn("README.md:1: the host docs.example.com is not in", out)    # subdomains are listed one by one

    def test_unreadable_input_is_exit_2(self):
        os.remove(os.path.join(self.tree, "tools", "public_hosts.json"))
        self.assertEqual(self.run_public()[0], 2)
        self.lists()
        os.remove(os.path.join(self.tree, "tools", "public_names.json"))
        self.assertEqual(self.run_public()[0], 2)
        self.lists()
        if hasattr(os, "symlink"):
            try:
                os.symlink(os.path.join(self.tree, "README.md"), os.path.join(self.tree, "link.md"))
            except (OSError, NotImplementedError):
                return
            self.assertEqual(self.run_public()[0], 2)

    def test_the_guard_and_this_file_pass_their_own_public_scan(self):
        sys.path.insert(0, HERE)
        try:
            import textguard
        finally:
            sys.path.remove(HERE)
        names = set(NAMES["localazy_names"])
        for path in (GUARD, os.path.abspath(__file__)):
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            self.assertEqual([(i, l) for i, l in enumerate(lines, 1) if textguard.public_line_findings(l)
                              or textguard.localazy_names(l, names, set(NAMES["repositories"]))], [], path)


if __name__ == "__main__":
    unittest.main()
