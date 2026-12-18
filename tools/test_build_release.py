"""Tests for tools/build_release.py (stdlib only): each failure of --check on a small Git repository in a temp folder, two
builds of the real tree that give the same manifest, the router in the built tree and copied alone, and the standalone
repository that tools/test_py39.sh hands its container, built from a linked worktree."""
import sys
sys.dont_write_bytecode = True
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(HERE, "build_release.py")
spec = importlib.util.spec_from_file_location("build_release_under_test", BUILD)
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)

SHIP = {"include": ["skills/**", ".claude-plugin/**", "gemini-extension.json", "GEMINI.md", "README.md", "LICENSE"],
        "rewrite_links": {"files": ["README.md"], "base": "https://example.invalid/blob/main/"},
        "forbidden_folders": ["tests", "research", "tools", "shared"], "forbidden_files": ["test_*.py"]}
PLUGIN = {"name": "x", "version": "1.0.0", "description": "x"}
MARKET = {"name": "x", "plugins": [{"name": "x", "source": "./"}, {"name": "core", "source": "./", "skills": ["./skills/one"]}]}
README = ("# X\n\nSee [the journey](docs/JOURNEY.md#stages), [the license](LICENSE), [a skill](skills/one/SKILL.md), "
          "[the skills](skills/) and [the site](https://localazy.com).\n")


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="build-release-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "repo")
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        HOME=self.tmp, XDG_CONFIG_HOME=os.path.join(self.tmp, "xdg"))
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(name, None)
        files = {
            "tools/ship.json": json.dumps(SHIP), "VERSION": "1.0.0\n", "README.md": README, "LICENSE": "MIT\n",
            "GEMINI.md": "# x\n", "gemini-extension.json": json.dumps(dict(PLUGIN, contextFileName="GEMINI.md")),
            ".claude-plugin/plugin.json": json.dumps(PLUGIN), ".claude-plugin/marketplace.json": json.dumps(MARKET),
            "skills/catalog.json": "{}\n", "skills/one/SKILL.md": "# one\n", "skills/one/references/empty.md": "",
            "skills/one/.keep": "dot\n", "skills/one/scripts/run.py": "#!/usr/bin/env python3\nprint(1)\n",
            "tests/one/test_one.py": "x = 1\n", "docs/JOURNEY.md": "# j\n", "CHANGELOG.md": "# c\n",
        }
        for rel, text in files.items():
            self.put(rel, text)
        os.chmod(os.path.join(self.root, "skills/one/scripts/run.py"), 0o755)
        with open(os.path.join(self.root, ".claude-plugin", "icon.png"), "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n\x00\x00binary\xff")
        self.git("init", "-q")
        self.commit()

    def put(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def git(self, *args):
        r = subprocess.run(["git", "-C", self.root] + list(args), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
                 "-m", "x")

    def run_tool(self, *args):
        r = subprocess.run([sys.executable, "-B", BUILD, "--root", self.root] + list(args), env=self.env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        return r.returncode, r.stdout, r.stderr

    def problems(self):
        code, out, err = self.run_tool("--check")
        self.assertEqual(code, 1, out + err)
        return [l[5:] for l in out.splitlines() if l.startswith("FAIL ")]


class Build(Repo):
    def test_a_clean_tree_passes_and_holds_only_the_ship_list(self):
        code, out, err = self.run_tool("--check")
        self.assertEqual((code, err), (0, ""), out)
        self.assertRegex(out, r"^ship-tree: 12 files, [\d,]+ bytes\n$")
        out_dir = os.path.join(self.tmp, "tree")
        code, manifest, _ = self.run_tool("--out", out_dir, "--manifest")
        self.assertEqual(code, 0)
        rows = [l.split("\t") for l in manifest.splitlines()]
        self.assertEqual([r[0] for r in rows], [".claude-plugin/icon.png", ".claude-plugin/marketplace.json", ".claude-plugin/plugin.json",
                                                "GEMINI.md", "LICENSE", "README.md", "gemini-extension.json", "skills/catalog.json",
                                                "skills/one/.keep", "skills/one/SKILL.md", "skills/one/references/empty.md",
                                                "skills/one/scripts/run.py"])
        paths = {r[0]: r for r in rows}
        for rel in (".claude-plugin/icon.png", "skills/one/.keep", "skills/one/references/empty.md", "skills/catalog.json"):
            self.assertIn(rel, paths)                                  # the binary icon, a dotfile, an empty file, the catalog
        for rel in ("tests/one/test_one.py", "docs/JOURNEY.md", "CHANGELOG.md", "VERSION", "tools/ship.json"):
            self.assertNotIn(rel, paths)
        self.assertEqual(paths["skills/one/scripts/run.py"][1], "100755")
        self.assertEqual(paths["skills/one/SKILL.md"][1], "100644")
        self.assertTrue(os.stat(os.path.join(out_dir, "skills/one/scripts/run.py")).st_mode & 0o100)
        with open(os.path.join(out_dir, ".claude-plugin", "icon.png"), "rb") as fh:
            self.assertEqual(fh.read(), b"\x89PNG\r\n\x1a\n\x00\x00binary\xff")
        with open(os.path.join(out_dir, "README.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), README.replace("](docs/JOURNEY.md#stages)", "](https://example.invalid/blob/main/docs/JOURNEY.md#stages)"))
        self.assertEqual(self.run_tool("--out", out_dir)[0], 2)          # not empty any more

    def test_an_untracked_file_a_missing_file_and_a_mode_that_differs(self):
        self.put("skills/one/new.md", "new\n")
        for cache in ("skills/one/.DS_Store", "skills/one/scripts/__pycache__/run.cpython-39.pyc", "skills/one/x.swp"):
            self.put(cache, "cache\n")                                  # caches are never taken, so they are no problem
        os.remove(os.path.join(self.root, "skills", "one", ".keep"))     # (a file README.md does not link: no rewrite follows)
        os.chmod(os.path.join(self.root, "LICENSE"), 0o755)
        self.assertEqual(self.problems(), ["skills/one/new.md: in the tree but not tracked by Git",
                                           "skills/one/.keep: tracked and selected, but not in the tree",
                                           "LICENSE: mode 100755 in the tree, 100644 in Git"])

    def test_bytes_that_differ_in_the_tree_are_found(self):
        ship = br.load_ship(self.root)
        tree = os.path.join(self.tmp, "tree")
        br.build(self.root, tree, ship)
        with open(os.path.join(tree, "LICENSE"), "a") as fh:
            fh.write("changed\n")
        with mock_env(self.env):
            problems = br.check(self.root, ship, tree, br.manifest_of(tree))
        self.assertEqual(problems, ["LICENSE: the bytes in the tree differ from the selected file"])

    def test_a_tracked_skills_file_in_no_pattern(self):
        self.put("tools/ship.json", json.dumps(dict(SHIP, include=["skills/one/**", ".claude-plugin/**", "gemini-extension.json",
                                                                     "GEMINI.md", "README.md", "LICENSE"])))
        self.commit()
        self.assertEqual(self.problems(), ["skills/catalog.json: tracked under skills/ but in no pattern of tools/ship.json"])

    def test_a_forbidden_folder_and_a_test_file(self):
        self.put("skills/one/tests/x.md", "x\n")
        self.put("skills/one/scripts/test_y.py", "y = 1\n")
        self.commit()
        self.assertEqual(self.problems(), ["skills/one/tests: a folder named tests may not ship",
                                           "skills/one/scripts/test_y.py: a test file may not ship"])

    def test_a_manifest_that_names_a_missing_path_and_a_version_that_differs(self):
        self.put(".claude-plugin/marketplace.json", json.dumps(dict(MARKET, plugins=MARKET["plugins"] + [
            {"name": "gone", "source": {"source": "local", "path": "./"}, "skills": ["./skills/gone"]}])))
        self.put("gemini-extension.json", json.dumps(dict(PLUGIN, version="0.9.0", contextFileName="MISSING.md")))
        self.commit()
        self.assertEqual(sorted(self.problems()), [".claude-plugin/marketplace.json: names ./skills/gone, which the tree lacks",
                                                   "gemini-extension.json: names MISSING.md, which the tree lacks",
                                                   "gemini-extension.json: version '0.9.0', but the version source says '1.0.0'"])

    def test_a_host_manifest_or_a_mandatory_file_left_out_of_the_ship_list(self):
        # a mandatory file or host manifest must be in the tree even when the ship list drops it (the expected set is not taken from it)
        self.put("tools/ship.json", json.dumps(dict(SHIP, include=["skills/**", "gemini-extension.json", "GEMINI.md", "README.md"])))
        self.commit()
        self.assertEqual(sorted(self.problems()), [
            ".claude-plugin/marketplace.json: every install needs it (a host manifest the repository tracks), but the tree lacks it",
            ".claude-plugin/plugin.json: every install needs it (a host manifest the repository tracks), but the tree lacks it",
            "LICENSE: every install needs it (a mandatory top-level file), but the tree lacks it"])

    def test_a_manifest_path_that_leaves_the_tree_or_has_the_wrong_kind(self):
        # a manifest path must exist inside the tree, and be a folder or a file as its key needs
        self.put("gemini-extension.json", json.dumps(dict(PLUGIN, contextFileName="..")))
        self.put(".claude-plugin/marketplace.json", json.dumps(dict(MARKET, plugins=MARKET["plugins"] + [
            {"name": "up", "source": "../repo", "skills": ["./skills/one/SKILL.md", "/skills/one"]}])))
        self.commit()
        self.assertEqual(sorted(self.problems()), [
            ".claude-plugin/marketplace.json: names ../repo, which leaves the tree",
            ".claude-plugin/marketplace.json: names ./skills/one/SKILL.md under skills, which is not a folder in the tree",
            ".claude-plugin/marketplace.json: names /skills/one, which leaves the tree",
            "gemini-extension.json: names .., which leaves the tree"])
        self.put("gemini-extension.json", json.dumps(dict(PLUGIN, contextFileName="skills")))
        self.put(".claude-plugin/marketplace.json", json.dumps(MARKET))
        self.commit()
        self.assertEqual(self.problems(), ["gemini-extension.json: names skills under contextFileName, which is not a file in the tree"])

    def test_a_local_manifest_field_takes_no_url_or_drive(self):
        # a context file named by a file URL or a drive path must not escape the check through its scheme
        for ref in ("file:///nowhere/GEMINI.md", "C:GEMINI.md"):
            self.put("gemini-extension.json", json.dumps(dict(PLUGIN, contextFileName=ref)))
            self.commit()
            self.assertTrue(any("gemini-extension.json: names %s, a URL or a drive path" % ref in p for p in self.problems()), ref)
        self.put("gemini-extension.json", json.dumps(dict(PLUGIN, contextFileName="GEMINI.md")))
        self.put(".claude-plugin/marketplace.json", json.dumps(dict(MARKET, plugins=MARKET["plugins"] + [
            {"name": "remote", "source": "https://example.invalid/repo.git"}])))                   # a source may be a URL
        self.commit()
        self.assertEqual(self.run_tool("--check")[0], 0)

    def test_a_ship_pattern_outside_the_repository_is_refused_before_a_write(self):
        out = os.path.join(self.tmp, "out")
        for bad in ("../repo/README.md", "/" + "etc/**", "skills/../tools/**", "./README.md", "C:/x"):
            self.put("tools/ship.json", json.dumps(dict(SHIP, include=SHIP["include"] + [bad])))
            code, _out, err = self.run_tool("--out", out)
            self.assertEqual(code, 2, bad)
            self.assertIn("is not a relative path inside the repository", err)
            self.assertFalse(os.path.exists(out), bad)                   # nothing was written

    @unittest.skipIf(os.name == "nt", "symbolic links")
    def test_a_linked_include_root_or_parent_is_refused_before_a_read(self):
        # a link at the start of a recursive pattern, or above an exact path, must not be followed
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "plugin.json"), "w") as fh:
            fh.write("{}\n")
        shutil.rmtree(os.path.join(self.root, ".claude-plugin"))
        os.symlink(outside, os.path.join(self.root, ".claude-plugin"))
        out = os.path.join(self.tmp, "out")
        code, _out, err = self.run_tool("--out", out)
        self.assertEqual(code, 2)
        self.assertIn(".claude-plugin is a symbolic link", err)
        self.assertFalse(os.path.exists(out))
        os.remove(os.path.join(self.root, ".claude-plugin"))
        os.makedirs(os.path.join(outside, "deep"))
        with open(os.path.join(outside, "deep", "notes.md"), "w") as fh:
            fh.write("# outside\n")
        os.symlink(outside, os.path.join(self.root, "docs-link"))
        self.put("tools/ship.json", json.dumps(dict(SHIP, include=["skills/**", "README.md", "LICENSE", "docs-link/deep/notes.md"])))
        code, _out, err = self.run_tool("--out", out)
        self.assertEqual(code, 2)
        self.assertIn("docs-link is a symbolic link", err)
        self.assertFalse(os.path.exists(out))

    def test_a_symbolic_link_usage_errors_and_no_git(self):
        os.symlink("SKILL.md", os.path.join(self.root, "skills", "one", "link.md"))
        code, _out, err = self.run_tool("--check")
        self.assertEqual(code, 2)
        self.assertIn("skills/one/link.md is a symbolic link", err)
        os.remove(os.path.join(self.root, "skills", "one", "link.md"))
        self.assertEqual(self.run_tool()[0], 2)                          # nothing asked for
        shutil.rmtree(os.path.join(self.root, ".git"))
        code, _out, err = self.run_tool("--check")
        self.assertEqual(code, 2)
        self.assertIn("git ls-files failed", err)


@unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "tools/test_py39.sh is a bash script")
class Py39Stage(Repo):
    """The Python 3.9 gate must not copy the checkout as it is: a linked worktree's .git is a file that names a folder of the
    host, which the container cannot see. --stage builds the repository the container gets."""

    def test_a_linked_worktree_with_local_edits_becomes_a_standalone_repository(self):
        linked = os.path.join(self.tmp, "linked")
        self.git("worktree", "add", "-q", "--detach", linked)
        script = os.path.join(linked, "tools", "test_py39.sh")
        shutil.copy2(os.path.join(HERE, "test_py39.sh"), script)               # untracked here, like a local edit
        with open(os.path.join(linked, ".git"), encoding="utf-8") as fh:
            self.assertTrue(fh.read().startswith("gitdir: "))                    # a file, not a folder
        g = lambda *a: subprocess.run(["git", "-C", linked] + list(a), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      universal_newlines=True)
        for rel, text in (("LICENSE", "MIT, staged\n"), ("README.md", README + "unstaged\n"), ("skills/one/new.md", "untracked\n"),
                          (".gitignore", "*.log\n"), ("skills/one/debug.log", "ignored\n")):
            with open(os.path.join(linked, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        self.assertEqual(g("add", "LICENSE").returncode, 0)
        out = os.path.join(self.tmp, "stage")
        r = subprocess.run(["bash", script, "--stage", out], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isdir(os.path.join(out, ".git")))
        s = lambda *a: subprocess.run(["git", "-C", out] + list(a), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      universal_newlines=True).stdout
        self.assertEqual(s("rev-parse", "HEAD"), g("rev-parse", "HEAD").stdout)
        self.assertEqual(s("ls-files", "-s"), g("ls-files", "-s").stdout)        # the same index: paths, modes, staged blobs
        self.assertEqual(s("status", "--short"), g("status", "--short").stdout)
        for rel, text in (("LICENSE", "MIT, staged\n"), ("skills/one/new.md", "untracked\n")):
            with open(os.path.join(out, rel), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), text)
        self.assertFalse(os.path.exists(os.path.join(out, "skills", "one", "debug.log")))     # ignored files stay behind
        r = subprocess.run([sys.executable, "-B", BUILD, "--root", out, "--check"], env=self.env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)                   # the untracked skill file, as in the worktree
        self.assertIn("skills/one/new.md: in the tree but not tracked by Git", r.stdout)
        r = subprocess.run(["bash", script, "--stage", out], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 2)                                        # never over a folder that holds something
        self.assertIn("is not empty", r.stderr)

    def test_a_failing_producer_fails_the_stage(self):
        # a failed listing of the working tree must fail the stage, not leave a stage with only .git and exit 0 (pipefail)
        fake = os.path.join(self.tmp, "fakebin")
        os.makedirs(fake)
        real = shutil.which("git")
        with open(os.path.join(fake, "git"), "w") as fh:
            fh.write("#!/bin/sh\ncase \"$*\" in *\"ls-files -z --cached --others\"*) exit 7;; esac\nexec %s \"$@\"\n" % real)
        os.chmod(os.path.join(fake, "git"), 0o755)
        script = os.path.join(self.root, "tools", "test_py39.sh")
        shutil.copy2(os.path.join(HERE, "test_py39.sh"), script)
        env = dict(self.env, PATH=fake + os.pathsep + self.env.get("PATH", ""))
        r = subprocess.run(["bash", script, "--stage", os.path.join(self.tmp, "stage")], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not list or copy the working tree", r.stderr)

    def test_a_split_index_is_rebuilt_whole(self):
        # with a split index the index file only points at a shared index the stage does not have: the index is rebuilt whole
        g = lambda *a: subprocess.run(["git", "-C", self.root] + list(a), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      universal_newlines=True)
        self.assertEqual(g("update-index", "--split-index").returncode, 0)
        with open(os.path.join(self.root, "LICENSE"), "w") as fh:
            fh.write("MIT, staged with a split index\n")
        self.assertEqual(g("add", "LICENSE").returncode, 0)
        self.assertTrue([f for f in os.listdir(os.path.join(self.root, ".git")) if f.startswith("sharedindex.")])
        script = os.path.join(self.root, "tools", "test_py39.sh")
        shutil.copy2(os.path.join(HERE, "test_py39.sh"), script)
        out = os.path.join(self.tmp, "stage")
        r = subprocess.run(["bash", script, "--stage", out], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = lambda *a: subprocess.run(["git", "-C", out] + list(a), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      universal_newlines=True)
        status = s("status", "--short")
        self.assertEqual(status.returncode, 0, status.stderr)                            # a readable, self-contained index
        self.assertEqual(s("ls-files", "-s").stdout, g("ls-files", "-s").stdout)
        self.assertIn("M  LICENSE", status.stdout)


@contextlib.contextmanager
def mock_env(env):
    old = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(old)


class RealTree(unittest.TestCase):
    def manifest(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(br.main(["--root", ROOT, "--manifest"]), 0)
        return buf.getvalue()

    def test_two_builds_give_the_same_manifest_without_tests_tools_research_or_shared(self):
        first, second = self.manifest(), self.manifest()
        self.assertEqual(first, second)
        paths = [l.split("\t")[0] for l in first.splitlines()]
        self.assertIn("skills/catalog.json", paths)
        self.assertIn(".claude-plugin/icon.png", paths)
        self.assertFalse([p for p in paths if p.split("/")[0] in ("tests", "research", "tools", "shared", "docs")])
        self.assertFalse([p for p in paths if os.path.basename(p).startswith("test_") or p in ("CHANGELOG.md", "VERSION")])

    def test_rewrite_keeps_a_query_string_and_an_anchor(self):
        out = br.rewrite("![x](docs/a.gif?raw=true) [y](docs/b.md#top) [z](LICENSE)", {"LICENSE"}, "https://h/")
        self.assertIn("(https://h/docs/a.gif?raw=true)", out)
        self.assertIn("(https://h/docs/b.md#top)", out)
        self.assertIn("(LICENSE)", out)

    def test_every_link_of_the_built_readme_resolves(self):
        # the install branch and tag hold no CONTRIBUTING.md, SECURITY.md and the like: the built README must reach them on main
        with open(os.path.join(ROOT, "tools", "ship.json"), encoding="utf-8") as fh:
            base = json.load(fh)["rewrite_links"]["base"]
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "tree")
            self.assertEqual(br.main(["--root", ROOT, "--out", out]), 0)
            with open(os.path.join(out, "README.md"), encoding="utf-8") as fh:
                links = re.findall(r"\]\(([^)\s]+)\)", fh.read())
            self.assertTrue(links)
            for link in links:
                target = link.split("#", 1)[0].split("?", 1)[0]
                if not target or (target.startswith("https://") and not target.startswith(base)):
                    continue                                  # an anchor, or a page outside this repository
                if target.startswith(base):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, target[len(base):])), link)   # a file of main
                else:
                    self.assertTrue(os.path.exists(os.path.join(out, target)), "%s does not ship and is not rewritten" % link)
            for doc in ("CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", "CHANGELOG.md"):
                self.assertIn(base + doc, links)

    def test_a_skill_script_runs_in_the_built_tree_and_alone(self):
        # the catalog linter reads the vendored plural data beside it (scripts/localazy_plural_forms.json): in the ship tree and
        # in a copy of the skill folder alone it must give the same findings
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(br.main(["--root", ROOT, "--out", os.path.join(tmp, "tree")]), 0)
            shutil.copytree(os.path.join(ROOT, "skills", "i18n-lint-catalogs"), os.path.join(tmp, "alone", "i18n-lint-catalogs"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            fixture = os.path.join(tmp, "fx")
            shutil.copytree(os.path.join(ROOT, "tests", "i18n-lint-catalogs", "fixtures", "plurals"), fixture)
            outs = []
            for skills in (os.path.join(tmp, "tree", "skills"), os.path.join(tmp, "alone")):
                script = os.path.join(skills, "i18n-lint-catalogs", "scripts", "lint_catalog.py")
                r = subprocess.run([sys.executable, "-I", script, "--help"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   universal_newlines=True, cwd=tmp)
                self.assertEqual(r.returncode, 0, r.stderr)
                r = subprocess.run([sys.executable, "-I", script, "--source", "en.json", "--targets", "ar.json", "ru.json",
                                    "--profile", "localazy"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   universal_newlines=True, cwd=fixture)
                self.assertEqual(r.returncode, 1, r.stderr)
                outs.append(json.loads(r.stdout))
            self.assertTrue(outs[0]["findings"])
            self.assertEqual(outs[0], outs[1])


if __name__ == "__main__":
    unittest.main()
