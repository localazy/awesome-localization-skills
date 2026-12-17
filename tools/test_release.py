"""Tests for tools/release.py (stdlib, git): the titles, the notes and the version; then whole releases in a small repository
made of this one's own files, with a local bare repository as the remote and a stand-in for `gh` that answers from a JSON file.
The stand-in makes the commits the tool asks GitHub for in that remote, on no branch, with a made-up signature. Git rules are
exercised, GitHub's are not."""
import sys
sys.dont_write_bytecode = True
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("release_under_test", os.path.join(HERE, "release.py"))
rel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rel)

FILES = ("VERSION", "README.md", "CHANGELOG.md", "LICENSE", "GEMINI.md", "gemini-extension.json", ".claude-plugin", ".codex-plugin",
         ".cursor-plugin", ".agents", "skills/catalog.json", "skills/i18n-start", "tools/ship.json", "tools/release.py",
         "tools/release_check.py", "tools/build_release.py", "tools/check_manifests.py", "tools/skillmd.py")
GH = r'''#!%s
import json, os, subprocess, sys
path, args = os.environ["GH_STATE"], sys.argv[1:]
with open(path) as fh: s = json.load(fh)
def done(value=None, code=0, err=""):
    with open(path, "w") as fh: json.dump(s, fh)
    if value is not None: print(json.dumps(value))
    sys.stderr.write(err); sys.exit(code)
def git(*a): return subprocess.run(["git", "-C", s["remote"]] + list(a), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
if args[:2] == ["release", "create"]:
    if s.get("no_upload"): done(code=1, err="upload failed")
    if "--draft" not in args: done(code=1, err="not a draft")
    with open(args[args.index("--notes-file") + 1]) as fh: notes = fh.read()
    import shutil; shutil.copy(args[3], s["assets"])
    s["drafts"].append({"id": 500 + len(s["calls"]), "draft": True, "tag_name": args[2], "name": args[args.index("--title") + 1], "body": notes,
                        "assets": [{"name": os.path.basename(args[3]), "state": "uploaded"}],
                        "seen": git("for-each-ref", "--format=%%(refname)", "refs/tags/" + args[2]).stdout.strip()})
    done()
args = args[1:]; method = "GET"
if args[0] == "-X": method, args = args[1], args[2:]
url = args[0]; tail = url.split("repos/o/r/")[1]
data = json.load(sys.stdin) if "--input" in args else None
s["calls"].append(method + " " + tail)
missing = dict(code=1, err="gh: Not Found (HTTP 404)")
if s.get("broken") and tail.startswith(s["broken"]): done(code=1, err="gh: Server Error (HTTP 502)")
if method == "POST" and tail == "pulls": s["open"] = [dict(data, number=90)]; done(s["open"][0])
if method == "PATCH" and tail.startswith("pulls/"):
    s["open"][0].update(data); one = s["open"][0]
    if data.get("state") == "closed": s["open"] = []
    done(one)
if tail.startswith("releases/") and tail[9:].isdigit():
    one = [r for r in s["drafts"] if str(r["id"]) == tail[9:]][0]; s["drafts"].remove(one)
    if method == "PATCH":
        if s.get("no_publish"): s["drafts"].append(one); done(code=1, err="gh: Server Error (HTTP 502)")
        one.update(data); s["releases"][one["tag_name"]] = one
    done(one)
if tail.startswith("pulls?"): done(s["open"])
if tail.startswith("pulls/"): done(s["pulls"][tail[6:]]) if tail[6:] in s["pulls"] else done(**missing)
if tail.startswith("collaborators/"): done({"permission": s["permissions"].get(tail.split("/")[1], "read")})
if tail.startswith("releases/tags/"): done(s["releases"][tail[14:]]) if tail[14:] in s["releases"] else done(**missing)
if tail.startswith("releases?"): done(s["drafts"] + list(s["releases"].values()))
if tail.startswith("commits/") and tail.endswith("/pulls"): done([p for p in s["pulls"].values() if p["merge_commit_sha"] == tail[8:-6]])
if method == "POST" and tail == "git/commits":
    if set(data) != {"message", "tree", "parents"}: done(code=1, err="GitHub signs no commit that names its author")
    s["made"].append(git("for-each-ref", "--format=%%(refname)", "refs/heads/release").stdout.split())
    if s.get("late"): s["late"] -= 1; done(code=1, err="gh: Tree SHA does not exist (HTTP 422)")
    if any(git("cat-file", "-e", name).returncode for name in [data["tree"] + "^{tree}"] + data["parents"]):
        done(code=1, err="gh: Tree SHA does not exist (HTTP 422)")
    who = s.get("bot", "localazy-bot[bot] <150278259+localazy-bot[bot]@users.noreply.github.com>")
    tree = git("rev-parse", data["parents"][0] + "^{tree}").stdout.strip() if s.get("other_tree") else data["tree"]
    raw = ["tree " + tree] + ["parent " + p for p in data["parents"]] + ["author %%s 1 +0000" %% who, "committer GitHub <noreply@github.com> 1 +0000"]
    raw += [] if s.get("unsigned") else ["gpgsig made-up"]
    r = subprocess.run(["git", "-C", s["remote"], "hash-object", "-t", "commit", "-w", "--stdin"], stdout=subprocess.PIPE,
                       input=("\n".join(raw) + "\n\n" + data["message"] + "\n").encode("utf-8"), check=True)
    done({"sha": r.stdout.decode().strip(), "author": {"email": who.split("<")[1][:-1]},
          "verification": {"verified": not s.get("unsigned"), "reason": "unsigned" if s.get("unsigned") else "valid"}})
done(code=1, err="unexpected call " + url)
''' % sys.executable


class Titles(unittest.TestCase):
    def test_a_title_is_read_with_or_without_its_emoji(self):
        self.assertEqual(rel.parse_title("✨ feat(i18n-start): report more"), ("feat", "i18n-start", False, "report more"))
        self.assertEqual(rel.parse_title("fix: a crash"), ("fix", None, False, "a crash"))
        self.assertEqual(rel.parse_title("💥 feat!: new names"), ("feat", None, True, "new names"))

    def test_an_unknown_title_is_kept_whole(self):
        for title in ("Fix a typo in the README", "feature: x", "fix typo: x", "WIP feat: x"):
            self.assertEqual(rel.parse_title(title), ("other", None, False, title))

    def test_a_title_cannot_bring_a_link_an_image_or_html(self):
        kind, scope, _b, text = rel.parse_title("fix(a): see [here](//x) ![i](//y) <b>, keep `a[0] <T>`")
        with unittest.mock.patch.dict(os.environ, GITHUB_REPOSITORY="o/r"):
            line = rel.render_notes([{"kind": kind, "scope": scope, "text": text, "number": 1, "thanks": None}]).splitlines()[2]
        self.assertEqual(line, r"- **a:** see \[here\](//x) !\[i\](//y) &lt;b>, keep `a[0] <T>` ([#1](https://github.com/o/r/pull/1))")
        self.assertEqual(rel.parse_title("fix([x](//y)): z")[:2], ("other", None))
        self.assertEqual(rel.literal("see https://example.com/a*b and `c*`, www.example.com *d*"),
                         r"see `https://example.com/a*b` and `c*`, `www.example.com` \*d\*")

    def test_control_characters_never_reach_the_notes(self):
        self.assertEqual(rel.parse_title("fix: a\r\n## [9.9.9] - x")[3], "a ## [9.9.9] - x")

    def test_the_version_follows_the_strongest_change(self):
        def after(*kinds):
            return rel.bump("1.4.2", [{"kind": k} for k in kinds])
        self.assertEqual([after("docs"), after("other", "ci"), after("fix", "feat"), after("feat", "breaking")],
                         ["1.4.3", "1.4.3", "1.5.0", "2.0.0"])
        self.assertIsNone(after("ci", "chore"))
        self.assertIsNone(after())

    def test_the_section_goes_on_top_and_comes_back_whole(self):
        text = rel.insert_section("# Changelog\n\nIntro.\n\n## [1.0.0] - 2026-01-01\n\nOld.\n", "1.1.0", "2026-02-02", "### A\n\n- b\n")
        self.assertEqual(text, "# Changelog\n\nIntro.\n\n## [1.1.0] - 2026-02-02\n\n### A\n\n- b\n\n## [1.0.0] - 2026-01-01\n\nOld.\n")
        self.assertEqual((rel.section_of(text, "1.1.0"), rel.section_of(text, "1.0.0")), ("### A\n\n- b\n", "Old.\n"))
        with self.assertRaises(rel.Failed):
            rel.section_of(text, "1.2.0")
        linked = rel.insert_section(text + "\n[1.0.0]: u0\n", "1.2.0", "2026-03-03", "c\n", "u2")
        self.assertTrue(linked.endswith("Old.\n\n[1.2.0]: u2\n[1.0.0]: u0\n"), linked)


class Releases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="release-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.remote, self.work = os.path.join(self.tmp, "remote.git"), os.path.join(self.tmp, "work")
        self.state_file = os.path.join(self.tmp, "gh.json")
        os.makedirs(os.path.join(self.tmp, "bin"))
        gh = os.path.join(self.tmp, "bin", "gh")
        with open(gh, "w", encoding="utf-8") as fh:
            fh.write(GH)
        os.chmod(gh, 0o755)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1", HOME=self.tmp,
                        PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"], GITHUB_REPOSITORY="o/r",
                        GH_STATE=self.state_file, RELEASE_WAIT="0", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t.invalid")
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
            self.env.pop(name, None)
        seed = os.path.join(self.tmp, "seed")
        for name in FILES:
            src, dst = os.path.join(ROOT, name), os.path.join(seed, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.isdir(src):
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy(src, dst)
        with open(os.path.join(seed, "VERSION"), encoding="utf-8") as fh:
            self.old = fh.read().strip()
        with open(os.path.join(seed, "README.md"), "a", encoding="utf-8") as fh:
            fh.write("\nPinned: o/r@v%s, not v%s.5.\n" % (self.old, self.old))
        self.git(seed, "init", "-q", "-b", "main")
        self.git(seed, "add", "-A", "-f")
        self.git(seed, "commit", "-q", "-m", "first")
        self.first = self.git(seed, "rev-parse", "HEAD")
        self.git(seed, "branch", "dev")
        self.git(seed, "checkout", "-q", "--orphan", "stable")
        self.git(seed, "commit", "-q", "-m", "install tree")
        self.git(seed, "tag", "v" + self.old)
        self.git(self.tmp, "clone", "-q", "--bare", seed, self.remote)
        self.git(self.remote, "config", "uploadpack.allowAnySHA1InWant", "true")     # as GitHub: a commit on no branch can be fetched
        self.save({"remote": self.remote, "assets": self.tmp, "calls": [], "made": [], "open": [], "pulls": {}, "drafts": [],
                   "permissions": {"member": "write"}, "releases": {"v" + self.old: {"tag_name": "v" + self.old}}})
        major, minor, patch = (int(n) for n in self.old.split("."))
        self.minor, self.patch = "%d.%d.0" % (major, minor + 1), "%d.%d.%d" % (major, minor, patch + 1)

    def git(self, cwd, *args):
        r = subprocess.run(["git", "-C", cwd] + list(args), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def save(self, state):
        with open(self.state_file, "w", encoding="utf-8") as fh:
            json.dump(state, fh)

    def state(self):
        with open(self.state_file, encoding="utf-8") as fh:
            return json.load(fh)

    def merge(self, number, title, files, login="member", head="topic", subject=None):
        """One pull request squash-merged into dev of the remote, as GitHub does it. Returns the commit."""
        tmp = tempfile.mkdtemp(dir=self.tmp)
        self.git(self.tmp, "clone", "-q", "-b", "dev", self.remote, tmp)
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        self.git(tmp, "add", "-A")
        self.git(tmp, "commit", "-q", "-m", "%s (#%d)" % (subject or title, number))
        self.git(tmp, "push", "-q", "origin", "HEAD:dev")
        commit = self.git(tmp, "rev-parse", "HEAD")
        s = self.state()
        s["pulls"][str(number)] = {"number": number, "title": title, "user": {"login": login, "type": "User"}, "merged_at": "x",
                                   "merge_commit_sha": commit, "base": {"ref": "dev"}, "head": {"ref": head, "repo": {"full_name": "o/r"}}}
        self.save(s)
        return commit

    def merge_release_pull(self, number=90, files=None, head_repo="o/r"):
        """The squash of release/next into dev as GitHub makes it: a three-way merge. `files`: edited on the branch before."""
        tmp = tempfile.mkdtemp(dir=self.tmp)
        self.git(self.tmp, "clone", "-q", "-b", "dev", self.remote, tmp)
        self.git(tmp, "merge", "-q", "--squash", "origin/release/next")
        for name, text in (files or {}).items():
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as fh:
                fh.write(text)
        self.git(tmp, "commit", "-q", "-a", "-m", "🚀 release: x (#%d)" % number)
        self.git(tmp, "push", "-q", "origin", "HEAD:dev")
        commit, s = self.git(tmp, "rev-parse", "HEAD"), self.state()
        s["pulls"][str(number)] = {"number": number, "title": "🚀 release: x", "user": {"login": "localazy-bot[bot]", "type": "Bot"},
                                   "merged_at": "x", "merge_commit_sha": commit, "base": {"ref": "dev"},
                                   "head": {"ref": "release/next", "repo": {"full_name": head_repo}}}
        s["open"] = []
        self.save(s)
        return commit

    def revert_release_pull(self, number=95):
        """GitHub's Revert button on the release pull request, merged."""
        tmp = tempfile.mkdtemp(dir=self.tmp)
        self.git(self.tmp, "clone", "-q", "-b", "dev", self.remote, tmp)
        self.git(tmp, "revert", "--no-edit", "HEAD")
        title = 'Revert "🚀 release: x"'
        self.git(tmp, "commit", "-q", "--amend", "-m", "%s (#%d)" % (title, number))
        commit, s = self.git(tmp, "rev-parse", "HEAD"), self.state()
        s["pulls"][str(number)] = {"number": number, "title": title, "user": {"login": "member", "type": "User"}, "merged_at": "x",
                                   "merge_commit_sha": commit, "base": {"ref": "dev"}, "head": {"ref": "revert", "repo": {"full_name": "o/r"}}}
        self.save(s)
        return tmp, commit

    def tool(self, *args, **kw):
        """Run the tool in a fresh clone (what a runner has) at `at`, default dev."""
        work = tempfile.mkdtemp(dir=self.tmp)
        self.git(self.tmp, "clone", "-q", "-b", "dev", self.remote, work)
        self.git(work, "checkout", "-q", "--detach", kw.get("at", "origin/dev"))
        r = subprocess.run([sys.executable, "-B", os.path.join(work, "tools", "release.py")] + list(args), env=self.env, cwd=work,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, kw.get("code", 0), r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout

    def hook_dev_moves(self, commit):
        """The first push that names dev finds that dev has moved on to `commit`."""
        hook = os.path.join(self.remote, "hooks", "pre-receive")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nif grep -q refs/heads/dev && [ ! -e moved ]; then touch moved; "
                     "env -u GIT_QUARANTINE_PATH git update-ref refs/heads/dev %s; exit 1; fi\n" % commit)
        os.chmod(hook, 0o755)

    def refs(self):
        out = self.git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines())

    def show(self, what):
        return self.git(self.remote, "show", what)

    def prepared(self):
        self.merge(2, "✨ feat(i18n-start): report more", {"GEMINI.md": "# new\n"}, login="stranger")
        self.merge(3, "📝 docs: a clearer title", {"LICENSE": self.show("dev:LICENSE") + "\n\nMore.\n"}, subject="📝 docs: ttile")
        self.merge(4, "👷 ci: pin the actions", {"tools/skillmd.py": self.show("dev:tools/skillmd.py") + "\n# pinned\n"})
        return self.tool("prepare", "--push")

    def test_a_whole_release(self):
        self.prepared()
        self.assertEqual((self.show("release/next:VERSION"), self.git(self.remote, "rev-parse", "release/next^")),
                         (self.minor, self.refs()["refs/heads/dev"]))
        self.assertEqual(json.loads(self.show("release/next:.codex-plugin/plugin.json"))["version"], self.minor)
        self.assertIn("Pinned: o/r@v%s, not v%s.5." % (self.minor, self.old), self.show("release/next:README.md"))
        notes = rel.section_of(self.show("release/next:CHANGELOG.md") + "\n", self.minor)
        self.assertEqual(notes, "### ✨ Features\n\n- **i18n-start:** report more ([#2](https://github.com/o/r/pull/2)). Thanks to @stranger!\n\n"
                                "### 📚 Documentation\n\n- a clearer title ([#3](https://github.com/o/r/pull/3))\n")
        self.assertIn("\n[%s]: https://github.com/o/r/releases/tag/v%s\n[%s]: " % (self.minor, self.minor, self.old),
                      self.show("release/next:CHANGELOG.md"))
        pull = self.state()["open"][0]
        self.assertEqual((pull["title"], pull["base"], pull["head"]), ("🚀 release: " + self.minor, "dev", "release/next"))
        self.assertIn(notes, pull["body"])

        source = self.merge_release_pull()
        later = self.merge(6, "🐛 fix: a later fix", {"GEMINI.md": "# later\n"})
        self.assertIn("mode=publish", self.tool("state"))
        self.assertIn("Published v" + self.minor, self.tool("publish", "--push", at=source))
        refs = self.refs()
        main, stable, dev = (refs["refs/heads/" + b] for b in ("main", "stable", "dev"))
        self.assertEqual(refs["refs/tags/v" + self.minor], stable)
        self.assertFalse([r for r in refs if "candidate" in r])
        self.assertEqual(self.git(self.remote, "log", "--format=%an|%ae|%cn|%s", "main"),
                         "%s|%s|GitHub|🚀 release: %s\nt|t@t.invalid|t|first" % (rel.BOT + (self.minor,)))
        self.assertEqual(self.git(self.remote, "rev-parse", "main^{tree}"), self.git(self.remote, "rev-parse", source + "^{tree}"))
        self.assertEqual(self.git(self.remote, "rev-parse", "dev^1", "dev^2"), later + "\n" + main)
        self.assertEqual(self.git(self.remote, "rev-parse", "dev^{tree}"), self.git(self.remote, "rev-parse", later + "^{tree}"))
        for commit in (main, stable, dev):
            self.assertIn("\ngpgsig ", self.git(self.remote, "cat-file", "commit", commit))
        names = self.git(self.remote, "ls-tree", "-r", "--name-only", "stable").splitlines()
        self.assertIn("skills/i18n-start/SKILL.md", names)
        self.assertFalse([n for n in names if n.startswith("tools/")])
        out = self.state()["releases"]["v" + self.minor]
        self.assertEqual((out["name"], out["body"]), (self.minor, notes))
        self.assertEqual((out["draft"], out["make_latest"], out["seen"], self.state()["drafts"]), (False, "true", "", []))   # drafted before the tag
        self.assertIn("\nSource: %s on dev" % source, self.git(self.remote, "log", "-1", "--format=%B", "main"))
        with zipfile.ZipFile(os.path.join(self.tmp, out["assets"][0]["name"])) as z:
            self.assertEqual(sorted(n for n in z.namelist() if not n.endswith("/")), sorted(names))

        self.assertIn("mode=prepare", self.tool("state"))            # what comes after: only the later fix is left for the next one
        self.assertIn("Nothing to publish", self.tool("publish", "--push"))
        self.assertEqual(self.refs(), refs)
        after = self.tool("prepare")
        self.assertIn("v%s1 " % self.minor[:-1], after)
        self.assertIn("a later fix", after)
        self.assertNotIn("report more", after)

    def test_a_branch_made_from_main_gives_a_clean_pull_request_on_dev(self):
        self.prepared()
        self.tool("publish", "--push", at=self.merge_release_pull())
        self.merge(6, "🐛 fix: a later fix", {"GEMINI.md": "# later\n"})
        tmp = tempfile.mkdtemp(dir=self.tmp)
        self.git(self.tmp, "clone", "-q", "-b", "main", self.remote, tmp)
        with open(os.path.join(tmp, "README.md"), "a", encoding="utf-8") as fh:
            fh.write("typo fixed\n")
        self.git(tmp, "commit", "-q", "-a", "-m", "typo")
        self.assertEqual(self.git(tmp, "diff", "--name-only", "origin/dev...HEAD"), "README.md")
        self.git(tmp, "merge", "-q", "--no-edit", "origin/dev")

    def test_a_second_prepare_updates_the_open_pull_request(self):
        self.prepared()
        self.merge(5, "💥 feat!: new names", {"GEMINI.md": "# names\n"})
        self.tool("prepare", "--push")
        major = "%d.0.0" % (int(self.old.split(".")[0]) + 1)
        self.assertEqual((self.show("release/next:VERSION"), self.state()["open"][0]["title"]), (major, "🚀 release: " + major))
        self.assertEqual([c for c in self.state()["calls"] if c.startswith(("POST", "PATCH"))], ["POST pulls", "PATCH pulls/90"])
        self.tool("prepare", "--push", "--version", self.minor)
        self.assertEqual(self.show("release/next:VERSION"), self.minor)
        self.assertIn("must be X.Y.Z and above", self.tool("prepare", "--version", self.old, code=1))

    def test_changes_no_user_notices_make_no_release(self):
        self.merge(4, "👷 ci: pin the actions", {"GEMINI.md": "# x\n"})
        before = self.refs()
        self.assertIn("Nothing to release", self.tool("prepare", "--push"))
        self.assertEqual((self.refs(), self.state()["open"]), (before, []))

    def test_without_push_nothing_leaves_the_clone(self):
        self.prepared()
        source, before = self.merge_release_pull(), self.refs()
        self.assertIn("Nothing is pushed", self.tool("publish", at=source))
        self.assertEqual((self.refs(), self.state()["made"]), (before, []))

    def test_a_commit_that_is_not_verified_not_the_bots_or_not_as_asked_stops_everything(self):
        self.prepared()
        source, before = self.merge_release_pull(), self.refs()
        for wrong, message in (({"unsigned": True}, "reason: unsigned"), ({"bot": "Someone <someone@example.com>"}, "author: someone@example.com"),
                               ({"other_tree": True}, "has other files or parents")):
            clean = self.state()
            self.save(dict(clean, **wrong))
            self.assertIn(message, self.tool("publish", "--push", at=source, code=1))
            self.assertEqual(self.refs(), before)
            self.assertEqual((self.state()["drafts"], "v" + self.minor in self.state()["releases"]), ([], False))
            self.save(clean)

    def test_a_tree_github_does_not_know_yet_is_waited_for(self):
        self.prepared()
        source, before = self.merge_release_pull(), self.refs()
        self.save(dict(self.state(), late=99))
        self.assertIn("Tree SHA does not exist", self.tool("publish", "--push", at=source, code=1))
        self.assertEqual(self.refs(), before)
        self.save(dict(self.state(), late=2))
        self.assertIn("Published", self.tool("publish", "--push", at=source))

    def test_a_version_changed_by_hand_publishes_nothing_and_loses_no_note(self):
        self.prepared()
        self.merge(7, "📝 docs: innocent", {"VERSION": "9.9.9\n"})
        self.assertIn("mode=prepare", self.tool("state"))
        self.assertIn("- innocent", self.tool("prepare", "--push"))
        self.assertEqual(self.show("release/next:VERSION"), self.minor)
        self.merge(8, "🔧 chore: set the version back", {"VERSION": self.old + "\n"})
        self.assertIn("report more", self.tool("prepare", "--push"))         # the notes still start at the published release
        self.assertIn("Published v" + self.minor, self.tool("publish", "--push", at=self.merge_release_pull()))

    def test_a_release_pull_request_that_missed_a_change_is_made_again(self):
        self.merge(2, "🐛 fix: one", {"GEMINI.md": "# one\n"})
        self.tool("prepare", "--push")
        self.merge(3, "💥 feat!: new names", {"LICENSE": self.show("dev:LICENSE") + "\n\nMore.\n"})      # and before the bot has noticed:
        stale, before = self.merge_release_pull(), self.refs()
        self.assertEqual(self.show("dev:VERSION"), self.patch)
        self.assertIn("mode=prepare", self.tool("state"))
        self.assertIn("Nothing to publish", self.tool("publish", "--push", at=stale))
        self.assertEqual(self.refs(), before)
        self.tool("prepare", "--push")
        major = "%d.0.0" % (int(self.old.split(".")[0]) + 1)
        changelog = self.show("release/next:CHANGELOG.md")
        self.assertEqual(self.show("release/next:VERSION"), major)
        self.assertEqual([v for v, _d in rel.release_check.parse_changelog(changelog)[0]][:2], [major, self.old])
        self.assertIn("Pinned: o/r@v%s," % major, self.show("release/next:README.md"))
        self.assertIn("- new names", changelog)
        self.assertIn("Published v" + major, self.tool("publish", "--push", at=self.merge_release_pull(91)))

    def test_made_again_with_the_same_version_it_is_still_recognised(self):
        self.merge(2, "🐛 fix: one", {"GEMINI.md": "# one\n"})
        self.tool("prepare", "--push")
        self.merge(3, "🐛 fix: two", {"LICENSE": self.show("dev:LICENSE") + "\n\nMore.\n"})
        self.merge_release_pull()
        self.tool("prepare", "--push")
        source = self.merge_release_pull(91)
        self.assertIn("Published", self.tool("publish", "--push", at=source))
        self.assertRegex(self.state()["releases"]["v" + self.show("main:VERSION")]["body"], r"(?s)one.*two")

    def test_a_merge_that_missed_only_a_hidden_change_is_published(self):
        self.prepared()
        self.merge(5, "👷 ci: faster", {"GEMINI.md": "# ci\n"})
        self.assertIn("Published v" + self.minor, self.tool("publish", "--push", at=self.merge_release_pull()))

    def test_a_release_branch_somebody_edited_publishes_nothing(self):
        self.prepared()
        source, before = self.merge_release_pull(files={"GEMINI.md": "# smuggled\n"}), self.refs()
        self.assertIn("mode=prepare", self.tool("state"))
        self.assertIn("Nothing to publish", self.tool("publish", "--push", at=source))
        self.assertEqual(self.refs(), before)

    def test_a_reverted_release_is_given_up_and_nothing_is_lost(self):
        self.prepared()
        source = self.merge_release_pull()
        tmp, commit = self.revert_release_pull()
        self.git(tmp, "push", "-q", "origin", "HEAD:dev")
        self.assertIn("mode=prepare", self.tool("state"))
        self.assertIn("is not the release that waits", self.tool("publish", "--push", "--version", self.minor, at=source, code=1))
        manifests = [self.show("dev:" + n) for n in ("VERSION", "gemini-extension.json", "README.md")]
        self.assertEqual(manifests, [self.show("main:" + n) for n in ("VERSION", "gemini-extension.json", "README.md")])
        self.merge(6, "💥 feat!: new names", {"GEMINI.md": "# names\n"})
        notes = self.tool("prepare", "--push")
        self.assertIn("report more", notes)
        self.assertNotIn("Revert", notes)
        source = self.merge_release_pull(96)
        self.assertIn("Published", self.tool("publish", "--push", at=source))
        self.assertIn("Pinned: o/r@v%s," % self.show("main:VERSION"), self.show("main:README.md"))

    def test_a_release_reverted_during_the_push_is_not_published(self):
        self.prepared()
        source = self.merge_release_pull()
        tmp, commit = self.revert_release_pull()
        self.git(tmp, "push", "-q", "origin", "HEAD:refs/heads/waiting")
        self.hook_dev_moves(commit)
        before = {k: v for k, v in self.refs().items() if k != "refs/heads/dev"}
        self.assertIn("does not wait any more: nothing moved", self.tool("publish", "--push", at=source, code=1))
        self.assertEqual({k: v for k, v in self.refs().items() if k != "refs/heads/dev"}, before)
        self.assertEqual(self.refs()["refs/heads/dev"], commit)

    def test_an_old_changelog_section_edited_after_the_approval_changes_nothing(self):
        self.prepared()
        source = self.merge_release_pull()
        changelog = self.show("dev:CHANGELOG.md") + "\n"
        self.merge(6, "📝 docs: an old section", {"CHANGELOG.md": changelog.replace("## [%s]" % self.old, "## [%s]" % self.old, 1) + "\nOld text.\n"})
        self.assertIn("mode=publish", self.tool("state"))
        self.assertIn("Published v" + self.minor, self.tool("publish", "--push", "--version", self.minor, at=source))
        self.assertIn("Old text.", self.show("dev:CHANGELOG.md"))
        self.assertIn("is out", self.tool("publish", "--push", "--version", self.minor))

    def test_a_title_edited_after_the_decision_fails_the_job_instead_of_passing_for_done(self):
        self.prepared()
        source, s = self.merge_release_pull(), self.state()
        s["pulls"]["2"]["title"] = "✨ feat(i18n-start): report even more"
        self.save(s)
        self.assertIn("run the workflow again", self.tool("publish", "--push", "--version", self.minor, at=source, code=1))
        self.assertIn("report even more", self.tool("prepare", "--push"))
        self.assertIn("Published", self.tool("publish", "--push", at=self.merge_release_pull(91)))

    def test_a_squash_subject_without_its_number_still_finds_the_pull_request(self):
        commit = self.merge(12, "✨ feat: new option", {"GEMINI.md": "# x\n"})
        bare = self.git(self.remote, "commit-tree", commit + "^{tree}", "-p", commit + "^", "-m", "🔧 chore: edited by hand")
        self.git(self.remote, "update-ref", "refs/heads/dev", bare)
        s = self.state()
        s["pulls"]["12"]["merge_commit_sha"] = bare
        self.save(s)
        self.assertIn("- new option ([#12]", self.tool("prepare"))

    def test_the_release_branch_is_cleaned_up_after_a_release_and_after_a_failed_cleanup(self):
        self.prepared()
        self.tool("publish", "--push", at=self.merge_release_pull())
        self.assertIn("refs/heads/release/next", self.refs())
        self.assertIn("Nothing to release", self.tool("prepare", "--push"))
        self.assertNotIn("refs/heads/release/next", self.refs())

    def test_a_fork_cannot_stand_in_for_the_release_branch(self):
        self.prepared()
        self.merge_release_pull(head_repo="stranger/r")
        self.assertIn("mode=prepare", self.tool("state"))

    def test_an_old_prepare_job_does_not_replace_an_approved_release(self):
        self.prepared()
        self.merge_release_pull()
        self.merge(6, "🐛 fix: a later fix", {"GEMINI.md": "# later\n"})
        before = self.refs()
        self.assertIn("is approved and not out yet", self.tool("prepare", "--push"))
        self.assertEqual((self.refs(), self.state()["open"]), (before, []))

    def test_an_old_publish_job_stops_at_another_checkout(self):
        self.prepared()
        source = self.merge_release_pull()
        before = self.refs()
        self.assertIn("this checkout is not", self.tool("publish", "--push", at=source + "^", code=1))
        self.assertEqual(self.refs(), before)

    def test_retitled_to_nothing_the_release_pull_request_is_closed(self):
        self.merge(2, "🐛 fix: one", {"GEMINI.md": "# one\n"})
        self.tool("prepare", "--push")
        s = self.state()
        s["pulls"]["2"]["title"] = "👷 ci: one"
        self.save(s)
        self.assertIn("Nothing to release", self.tool("prepare", "--push"))
        self.assertEqual(self.state()["open"], [])
        self.assertNotIn("refs/heads/release/next", self.refs())

    def test_a_failed_upload_stops_before_anything_moves(self):
        self.prepared()
        source, before = self.merge_release_pull(), self.refs()
        self.save(dict(self.state(), no_upload=True))
        self.assertIn("upload failed", self.tool("publish", "--push", at=source, code=1))
        self.assertEqual(self.refs(), before)
        self.save(dict(self.state(), no_upload=False))
        self.assertIn("Published", self.tool("publish", "--push", at=source))

    def test_a_run_that_stopped_before_the_draft_was_published_is_finished(self):
        self.prepared()
        source = self.merge_release_pull()
        self.save(dict(self.state(), no_publish=True))
        self.assertIn("HTTP 502", self.tool("publish", "--push", at=source, code=1))
        refs = self.refs()
        self.assertEqual(self.show("main:VERSION"), self.minor)
        self.merge(6, "🐛 fix: a later fix", {"GEMINI.md": "# later\n"})
        self.save(dict(self.state(), no_publish=False, no_upload=True))      # the draft that is there is used, not made again
        self.assertIn("mode=publish\nversion=" + self.minor, self.tool("state"))
        self.tool("publish", "--push", at=source)
        self.assertEqual({k: v for k, v in self.refs().items() if k != "refs/heads/dev"}, {k: v for k, v in refs.items() if k != "refs/heads/dev"})
        self.assertEqual((len(self.state()["drafts"]), self.state()["releases"]["v" + self.minor]["draft"]), (0, False))
        self.assertIn("a later fix", self.tool("prepare"))

    def test_an_error_of_github_is_never_read_as_absent(self):
        self.save(dict(self.state(), broken="releases/tags/"))
        self.assertIn("HTTP 502", self.tool("state", code=1))

    def test_dev_moving_during_the_push_is_taken_in_and_nothing_moves_halfway(self):
        self.prepared()
        source = self.merge_release_pull()
        late = self.git(self.remote, "commit-tree", "dev^{tree}", "-p", "dev", "-m", "📝 docs: late (#8)")
        self.hook_dev_moves(late)
        self.assertIn("Published", self.tool("publish", "--push", at=source))
        self.assertEqual(self.git(self.remote, "rev-parse", "dev^1", "dev^2"), late + "\n" + self.refs()["refs/heads/main"])

    def test_a_push_whose_answer_is_lost_still_counts(self):
        self.prepared()
        source, hook = self.merge_release_pull(), os.path.join(self.remote, "hooks", "reference-transaction")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w", encoding="utf-8") as fh:
            fh.write('#!/bin/sh\nif [ "$1" = committed ] && grep -q refs/heads/main; then touch lost; kill -9 $PPID; fi\n')
        os.chmod(hook, 0o755)
        self.assertIn("Published v" + self.minor, self.tool("publish", "--push", at=source))
        self.assertTrue(os.path.exists(os.path.join(self.remote, "lost")))
        self.assertEqual(self.show("main:VERSION"), self.minor)

    def test_a_refused_push_moves_nothing(self):
        self.prepared()
        source, before = self.merge_release_pull(), self.refs()
        hook = os.path.join(self.remote, "hooks", "update")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n[ \"$1\" != refs/heads/stable ]\n")
        os.chmod(hook, 0o755)
        self.assertIn("nothing moved", self.tool("publish", "--push", at=source, code=1))
        self.assertEqual(self.refs(), before)

    def test_the_rehearsal_only_borrows_one_branch(self):
        before = self.refs()
        self.assertIn("Rehearsal passed", self.tool("rehearse"))
        self.assertEqual(self.refs(), before)
        self.assertEqual(self.state()["made"], [["refs/heads/release/candidate-stable"]] * 2 + [[]])
        self.save(dict(self.state(), unsigned=True))
        self.assertIn("did not make a verified commit", self.tool("rehearse", code=1))
        self.assertEqual(self.refs(), before)


if __name__ == "__main__":
    unittest.main()
