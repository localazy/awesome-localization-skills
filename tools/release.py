#!/usr/bin/env python3
"""The release flow that .github/workflows/release.yml runs (stdlib, git and the GitHub CLI; "Releasing" in CONTRIBUTING.md).

  python3 tools/release.py state                 # what is due: prepare or publish, the version and its commit
  python3 tools/release.py prepare [--version X.Y.Z] [--push]   # the release pull request: version, notes, manifests
  python3 tools/release.py publish [--version X.Y.Z] [--push]   # main, stable, the tag, dev and the GitHub Release
  python3 tools/release.py rehearse              # let GitHub make and sign the commits of a release, and move nothing

Without --push, prepare and publish build everything, print it and change nothing outside this clone. `rehearse` always
pushes: only the temporary branch, never main, stable, dev or a tag.

Branches: work is squash-merged into `dev`. `main` holds one commit per release (the files of `dev` at that release) and
`stable` one commit per release with the install tree (tools/build_release.py); the tag v<VERSION> sits on `stable`.

What is published is read from main: its VERSION, and the commit of dev it was made from (the `Source:` line of its message).

state    publish when a merged release pull request waits (or a release whose GitHub Release is not out yet), else prepare.
         It waits when it is the squash of the pull request of `release/next`, changes exactly what prepare would have changed
         at that point, and VERSION has not changed since. So a pull request that was merged after dev had moved on (a change is
         missing in its notes), one that was reverted, and a VERSION changed by hand do not count: prepare then makes the next
         one with everything in it. To give up on a waiting release, revert its pull request.
prepare  Takes the commits on dev after the published one. Each is one pull request; its title is one line of the notes (the
         title as it reads now, so a wrong line is fixed by editing the title of that pull request and running the workflow again).
         `feat` raises the minor version, a `!` before the colon the major one, anything else that is listed the patch.
         Types that change nothing for a user (HIDDEN) are not listed, and alone they make no release: then an open release
         pull request is closed. Writes VERSION, every manifest, the pinned tags in README.md and the CHANGELOG.md section;
         pushes one commit to `release/next` and opens or updates its pull request against dev.
publish  Runs in a checkout of X, the squash of the release pull request. Makes
           M  on main:    the tree of X, one parent (main)
           S  on stable:  the install tree built from X, one parent (stable)
           B  on dev:     the tree of dev unchanged, parents dev and M, so a branch made from main gives a clean pull request
         all by BOT, as in the other Localazy repositories. GitHub makes and signs them itself, asked through its API with the
         token of the bot; that moves no branch. Unless it calls each one verified, nothing is pushed. Once M and S are there,
         the GitHub Release is made as a draft, with the notes and the Codex ZIP. Then one atomic push moves main, stable, the
         tag and dev together, or none of them. Last, the draft is published: the one step that can be left over.

Every command reads the state again before it changes anything, and publish once more whenever dev has moved during its push,
so an old job that is run again, or a release that is reverted at the last moment, publishes nothing. `--version` is what the
workflow decided on: publish fails when that is not the release that waits (any more), unless it is out already.
The repository is GITHUB_REPOSITORY (OWNER/NAME); `gh` reads its token from GH_TOKEN. Never pushes by force except to
`release/next` and the temporary branch, which belong to this tool. RELEASE_WAIT: seconds between two looks at GitHub (3).
Exit codes: 0 done (or nothing to do), 1 a check failed, 2 usage error or something it could not read.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import datetime
import json
import os
import re
import subprocess
import tempfile
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import check_manifests  # noqa: E402
import release_check  # noqa: E402

BOT = ("localazy-bot[bot]", "150278259+localazy-bot[bot]@users.noreply.github.com")
NEXT = "release/next"
CANDIDATE = "release/candidate-stable"           # carries the files of the install tree to GitHub, for as long as it needs them
BRANCHES = ("dev", "main", "stable")
VERSION_RX = re.compile(r"\d+\.\d+\.\d+")
TITLE_RX = re.compile(r"^(?:[^\w\s]\S*\s+)?([a-z]+)(?:\(([\w ,./-]+)\))?(!)?:\s+(.+)$")
NUMBER_RX = re.compile(r"\s+\(#(\d+)\)$")
REVERT_RX = re.compile(r'^Revert "\W*release: ')       # the revert of a release pull request is no change of its own
URL_RX = re.compile(r"(?:https?://|www\.)[^\s`]+", re.I)
SOURCE_RX = re.compile(r"^Source: ([0-9a-f]{40})\b", re.M)
SECTIONS = (("breaking", "💥 Breaking changes"), ("feat", "✨ Features"), ("fix", "🐛 Bug Fixes"),
            ("perf", "⚡️ Performance"), ("docs", "📚 Documentation"), ("other", "🧰 Other Changes"))
HIDDEN = ("build", "chore", "ci", "refactor", "release", "style", "test")
WAIT = float(os.environ.get("RELEASE_WAIT") or 3)
INSIDERS = ("admin", "maintain", "write")        # a person with one of these permissions is not thanked as a contributor


class Failed(Exception):
    """exit 1"""


def run(cmd, cwd=None, env=None, data=None):
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, encoding="utf-8")
    except OSError as exc:
        raise Failed("%s could not run: %s" % (cmd[0], exc.strerror or exc))


def git(*args, **kw):
    env = dict(os.environ, **kw.get("env", {}))
    r = run(["git", "-C", ROOT] + list(args), env=env)
    if r.returncode != 0:
        raise Failed("git %s failed: %s" % (args[0], r.stderr.strip()[-600:]))
    return r.stdout.strip()


def git_ok(*args):
    return run(["git", "-C", ROOT] + list(args)).returncode == 0


def gh(*args, **kw):
    """Parsed JSON of one `gh api` call; None when missing_ok and GitHub answers 404 (or 422, its answer for a commit it does
    not know yet). Any other failure is a Failed: never read as "absent"."""
    data = kw.get("data")
    r = run(["gh", "api"] + list(args) + (["--input", "-"] if data is not None else []),
            data=None if data is None else json.dumps(data))
    if r.returncode != 0:
        if kw.get("missing_ok") and re.search(r"HTTP (?:404|422)", r.stderr):
            return None
        raise Failed("gh api %s failed: %s" % (args[0] if args[0] != "-X" else " ".join(args[1:3]), r.stderr.strip()[-400:]))
    return json.loads(r.stdout) if r.stdout.strip() else {}


def slug():
    name = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
        raise Failed("GITHUB_REPOSITORY must be OWNER/NAME")
    return name


def fetch():
    git("fetch", "--quiet", "--tags", "origin", *["+refs/heads/%s:refs/remotes/origin/%s" % (b, b) for b in BRANCHES])


def rev(name):
    return git("rev-parse", "--verify", name + "^{commit}")


def tree(name):
    return git("rev-parse", "--verify", name + "^{tree}")


def version_at(commit):
    version = git("show", commit + ":VERSION")
    if not VERSION_RX.fullmatch(version):
        raise Failed("VERSION at %s is not X.Y.Z" % commit[:12])
    return version


def published():
    """(version, commit): the version main holds and the commit of dev it was made from (before 1.2.0 the two were the same)."""
    main = rev("origin/main")
    m = SOURCE_RX.search(git("log", "-1", "--format=%B", main))
    source = m.group(1) if m else main
    if not git_ok("merge-base", "--is-ancestor", source, "origin/dev"):
        raise Failed("dev does not contain %s, which main was made from" % source[:12])
    return version_at(main), source


def pull_of(commit, subject):
    """The merged pull request whose squash `commit` is: by the number in its subject, else asked by the commit (a person may
    have edited the subject). None when GitHub knows none."""
    repo, m = slug(), NUMBER_RX.search(subject)
    found = [gh("repos/%s/pulls/%s" % (repo, m.group(1)), missing_ok=True)] if m else []
    if not found or (found[0] or {}).get("merge_commit_sha") != commit:
        found = gh("repos/%s/commits/%s/pulls" % (repo, commit), missing_ok=True) or []
    return next((p for p in found if p.get("merged_at") and p.get("merge_commit_sha") == commit), None)


def approved(commit, version, since):
    """Is `commit` the squash of the merged pull request of release/next, and exactly what prepare writes on its parent?"""
    subject = git("log", "-1", "--format=%s", commit)
    for attempt in range(5):
        pull = pull_of(commit, subject)
        if pull or not NUMBER_RX.search(subject):
            break
        time.sleep(WAIT)
    else:
        raise Failed("GitHub shows no merged pull request for %s yet: run the workflow again" % commit[:12])
    head = (pull or {}).get("head") or {}
    if head.get("ref") != NEXT or (head.get("repo") or {}).get("full_name") != slug() or (pull.get("base") or {}).get("ref") != "dev":
        return False
    asked = git("show", commit + ":VERSION")
    dates = dict(release_check.parse_changelog(git("show", commit + ":CHANGELOG.md"))[0])
    if not VERSION_RX.fullmatch(asked) or release_check.vkey(asked) <= release_check.vkey(version) or asked not in dates:
        return False
    parent = rev(commit + "^")
    return tree(commit) == release_tree(parent, version, asked, render_notes(changes_between(since, parent)), dates[asked])


def github_release(tag):
    return gh("repos/%s/releases/tags/%s" % (slug(), tag), missing_ok=True)


def state():
    """mode, version and commit. publish: of the release to finish; prepare: of the published one, where the notes start."""
    version, source = published()
    if github_release("v" + version) is None:                        # main has moved, the draft was not published
        return {"mode": "publish", "version": version, "commit": source}
    touched = git("log", "--first-parent", "--no-merges", "--format=%H", source + "..origin/dev", "--", "VERSION", "CHANGELOG.md")
    for commit in touched.splitlines():                              # newest first
        if approved(commit, version, source):
            return {"mode": "publish", "version": version_at(commit), "commit": commit}
        if git("show", commit + ":VERSION") != git("show", commit + "^:VERSION"):
            break                                                    # what came before is no longer what dev asks for
    return {"mode": "prepare", "version": version, "commit": source}


# ---- the notes -------------------------------------------------------------------------------------------------------------

def parse_title(title):
    """(kind, scope, breaking, text) of a pull request title; a title without a known type is `other`, whole."""
    title = re.sub(r"[\x00-\x1f\x7f]+", " ", title).strip()
    if REVERT_RX.match(title):
        return "release", None, False, title
    m = TITLE_RX.match(title)
    if not m or m.group(1) not in HIDDEN + tuple(k for k, _h in SECTIONS):
        return "other", None, False, title
    return m.group(1), m.group(2), bool(m.group(3)), m.group(4).strip()


def changes_between(since, until):
    """One dict per pull request merged into dev after `since`, up to `until`, oldest first (dev's merges of main are left out)."""
    out, repo, outsiders = [], slug(), {}
    for line in reversed(git("log", "--first-parent", "--no-merges", "--format=%H %s", since + ".." + until).splitlines()):
        commit, _, subject = line.partition(" ")
        pull, thanks = pull_of(commit, subject), None
        title, number = NUMBER_RX.sub("", subject), pull and pull["number"]
        if pull:
            title = pull["title"]
            user = pull.get("user") or {}
            login = user.get("login")
            if login and user.get("type") == "User":
                if login not in outsiders:
                    seen = gh("repos/%s/collaborators/%s/permission" % (repo, login), missing_ok=True) or {}
                    outsiders[login] = seen.get("permission") not in INSIDERS
                thanks = login if outsiders[login] else None
        kind, scope, breaking, text = parse_title(title)
        out.append({"kind": "breaking" if breaking else kind, "scope": scope, "text": text, "number": number, "thanks": thanks})
    return out


def bump(version, changes):
    """The next version, or None when nothing a user would notice has changed."""
    kinds = {c["kind"] for c in changes} - set(HIDDEN)
    major, minor, patch = (int(n) for n in version.split("."))
    if not kinds:
        return None
    if "breaking" in kinds:
        return "%d.0.0" % (major + 1)
    return "%d.%d.0" % (major, minor + 1) if "feat" in kinds else "%d.%d.%d" % (major, minor, patch + 1)


def literal(text):
    """A title as plain Markdown text: no link, image or HTML of its own. Code in backticks stays code, and a URL becomes code."""
    parts = re.split(r"(`[^`]+`)", text)
    parts = [q for i, p in enumerate(parts) for q in ([p] if i % 2 else re.split(r"(`[^`]+`)", URL_RX.sub(lambda m: "`%s`" % m.group(0), p)))]
    return "".join(p if i % 2 else re.sub(r"([\\`*\[\]])", r"\\\1", p.replace("&", "&amp;").replace("<", "&lt;"))
                   for i, p in enumerate(parts))


def render_notes(changes):
    parts = []
    for kind, heading in SECTIONS:
        lines = []
        for c in changes:
            if c["kind"] == kind:
                line = "- " + ("**%s:** " % c["scope"] if c["scope"] else "") + literal(c["text"])
                if c["number"]:
                    line += " ([#%d](https://github.com/%s/pull/%d))" % (c["number"], slug(), c["number"])
                lines.append(line + (". Thanks to @%s!" % c["thanks"] if c["thanks"] else ""))
        if lines:
            parts.append("### %s\n\n%s\n" % (heading, "\n".join(lines)))
    return "\n".join(parts) or "Maintenance only: nothing changes for users.\n"


def drop_sections_above(changelog, version):
    """Without the sections (and links) of versions above `version`: those of a release pull request that never was published."""
    above = {v for v, _d in release_check.parse_changelog(changelog)[0] if release_check.vkey(v) > release_check.vkey(version)}
    for v in above:
        changelog = re.sub(r"^## \[%s\][^\n]*\n.*?(?=^## \[)" % re.escape(v), "", changelog, count=1, flags=re.M | re.S)
        changelog = re.sub(r"^\[%s\]: [^\n]*\n" % re.escape(v), "", changelog, count=1, flags=re.M)
    return changelog


def insert_section(changelog, version, date, notes, link=""):
    """CHANGELOG.md with the new section above the newest one, and the version's link above the links at the bottom."""
    m = re.search(r"^## \[", changelog, re.M)
    if not m:
        raise Failed("CHANGELOG.md has no `## [X.Y.Z]` section to put the new one above")
    rest = changelog[m.start():]
    if link:
        rest = re.sub(r"^(?=\[\d+\.\d+\.\d+\]: )", lambda _m: "[%s]: %s\n" % (version, link), rest, count=1, flags=re.M)
    return changelog[:m.start()] + "## [%s] - %s\n\n%s\n" % (version, date, notes) + rest


def section_of(changelog, version):
    """The body of the section of `version`: the notes of its GitHub Release."""
    m = re.search(r"^## \[%s\][^\n]*\n(.*?)(?=^## \[|\Z)" % re.escape(version), changelog, re.M | re.S)
    if not m or not m.group(1).strip():
        raise Failed("CHANGELOG.md has no notes for %s" % version)
    return m.group(1).strip() + "\n"


# ---- commits ---------------------------------------------------------------------------------------------------------------

def commit_tree(tree_id, parents, message):
    """A commit of BOT made in this clone, without touching the working tree. It carries no signature."""
    env = {"GIT_AUTHOR_NAME": BOT[0], "GIT_AUTHOR_EMAIL": BOT[1], "GIT_COMMITTER_NAME": BOT[0], "GIT_COMMITTER_EMAIL": BOT[1]}
    return git("commit-tree", *([a for p in parents for a in ("-p", p)] + ["-m", message, tree_id]), env=env)


def signed_commit(tree_id, parents, message):
    """The same commit made by GitHub, which signs it because the request names no author. GitHub must have the tree and the
    parents. The commit is on no branch; it is fetched by its id, so that git can push it."""
    for attempt in range(5):
        made = gh("-X", "POST", "repos/%s/git/commits" % slug(), data={"message": message, "tree": tree_id, "parents": parents},
                  missing_ok=attempt < 4)                            # right after a push the API may not know the tree yet
        if made:
            break
        time.sleep(WAIT)
    commit, check, email = made.get("sha"), made.get("verification") or {}, (made.get("author") or {}).get("email")
    if not commit or not check.get("verified") or email != BOT[1]:
        raise Failed("GitHub did not make a verified commit of %s (verified: %s, reason: %s, author: %s). Is GH_TOKEN the token of "
                     "the bot?" % (BOT[0], check.get("verified"), check.get("reason"), email))
    for attempt in range(5):
        if git_ok("fetch", "--quiet", "--no-tags", "origin", commit):
            break
        time.sleep(WAIT)
    else:
        raise Failed("the commit %s that GitHub made could not be fetched" % commit[:12])
    if git("log", "-1", "--format=%T %P", commit) != " ".join([tree_id] + parents):
        raise Failed("the commit %s that GitHub made has other files or parents than asked for" % commit[:12])
    return commit


def tree_of_folder(folder):
    """The Git tree of every file under `folder` (modes included), through an index of its own."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        paths = ["--git-dir=" + git("rev-parse", "--absolute-git-dir"), "--work-tree=" + folder]
        git("-C", folder, *(paths + ["add", "-A", "-f", "."]), env=env)
        return git("write-tree", env=env)


def build_commits(source, version, push):
    """(M, S): the commits for main and stable, built from `source`, the commit this checkout is at. `push`: made by GitHub."""
    if rev("HEAD") != source or git("status", "--porcelain", "--untracked-files=no"):
        raise Failed("the checkout is not a clean %s" % source[:12])
    with tempfile.TemporaryDirectory() as tmp:
        for args in (["--check"], ["--out", os.path.join(tmp, "tree")]):
            r = run([sys.executable, "-B", os.path.join(TOOLS, "build_release.py")] + args, cwd=ROOT)
            if r.returncode != 0:
                raise Failed("build_release.py %s failed:\n%s" % (args[0], (r.stdout + r.stderr).strip()[-1500:]))
        built = tree_of_folder(os.path.join(tmp, "tree"))
    old, make = [rev("origin/stable")], signed_commit if push else commit_tree
    if push:
        carrier = commit_tree(built, old, "The install tree of %s, on its way to stable" % version)
        git("push", "--quiet", "--force", "--no-follow-tags", "origin", "%s:refs/heads/%s" % (carrier, CANDIDATE))
    try:
        main = make(tree(source), [rev("origin/main")], "🚀 release: %s\n\nSource: %s on dev" % (version, source))
        return main, make(built, old, "🔖 release: v%s, the install tree of main %s" % (version, main[:12]))
    finally:
        if push:
            git("push", "--quiet", "--no-follow-tags", "origin", "--delete", CANDIDATE)


def build_back_merge(dev, main, version):
    """B: the files of `dev` unchanged, with the new commit of main as its second parent."""
    return signed_commit(tree(dev), [dev, main], "🔀 chore: dev takes in release v%s" % version)


# ---- the commands ----------------------------------------------------------------------------------------------------------

def write_release_files(root, published_version, new, notes, date):
    """VERSION, the manifests, the tags README.md pins and the changelog section, in the checkout at `root`."""
    def edit(rel, change):
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(change(text))
        return text
    here = edit("VERSION", lambda _t: new + "\n").strip()           # differs from the published one after a dropped release
    check_manifests.write_versions(new, root=root)
    pinned = "|".join(re.escape(v) for v in {published_version, here} if v)
    edit("README.md", lambda t: re.sub(r"(?<![\w.-])v(?:%s)(?![\w-]|\.\d)" % pinned, "v" + new, t))
    edit("CHANGELOG.md", lambda t: insert_section(drop_sections_above(t, published_version), new, date, notes,
                                                  "https://github.com/%s/releases/tag/v%s" % (slug(), new)))


def check_files(root, version):
    res = release_check.run_checks(root, expect=version, only=("version", "changelog", "secrets"))
    if res.failed:
        raise Failed("; ".join("%s: %s" % (c, m) for c, s, m in res.items if s == "FAIL"))


def release_tree(base, published_version, version, notes, date):
    """The tree of `base` (a commit of dev) with the files of the release written into it."""
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "dev")
        git("worktree", "add", "--quiet", "--detach", work, base)
        try:
            write_release_files(work, published_version, version, notes, date)
            check_files(work, version)
            staged, made = run(["git", "-C", work, "add", "-u"]), run(["git", "-C", work, "write-tree"])
            if staged.returncode or made.returncode:
                raise Failed("the release files could not be staged")
            return made.stdout.strip()
        finally:
            git("worktree", "remove", "--force", work)


def open_release_pulls():
    repo = slug()
    return gh("repos/%s/pulls?state=open&base=dev&head=%s:%s" % (repo, repo.split("/")[0], NEXT))


def prepare(asked, push):
    now = state()
    if now["mode"] != "prepare":
        return "v%s is approved and not out yet: it is published first, then the next release pull request is made." % now["version"]
    old, repo = now["version"], slug()
    changes = changes_between(now["commit"], "origin/dev")
    version = asked or bump(old, changes)
    if not version:
        for pull in open_release_pulls() if push else ():            # its changes were retitled to types that make no release
            gh("-X", "PATCH", "repos/%s/pulls/%d" % (repo, pull["number"]), data={"state": "closed"})
        if push and git("ls-remote", "--heads", "origin", "refs/heads/" + NEXT):
            git("push", "--quiet", "--no-follow-tags", "origin", "--delete", NEXT)
        return "Nothing to release: no change since v%s that a user would notice." % old
    if not VERSION_RX.fullmatch(version) or release_check.vkey(version) <= release_check.vkey(old):
        raise Failed("the version must be X.Y.Z and above %s" % old)
    notes = render_notes(changes)
    base = rev("origin/dev")
    made = release_tree(base, old, version, notes, datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
    title = "🚀 release: %s" % version
    commit = commit_tree(made, [base], title)
    body = ("Merging this pull request publishes **v%s**: `main`, `stable`, the tag and the GitHub Release.\n\n%s\n---\n\n"
            "The notes are the titles of the merged pull requests. To change a line, edit the title of that pull request and run "
            "the `release` workflow again. This branch is rewritten on every change of `dev`; merged before that has happened, "
            "it publishes nothing and a new one is opened.\n" % (version, notes))
    if push:
        git("push", "--quiet", "--force", "--no-follow-tags", "origin", "%s:refs/heads/%s" % (commit, NEXT))
        pulls = open_release_pulls()
        if pulls:
            gh("-X", "PATCH", "repos/%s/pulls/%d" % (repo, pulls[0]["number"]), data={"title": title, "body": body})
        else:
            gh("-X", "POST", "repos/%s/pulls" % repo, data={"title": title, "body": body, "head": NEXT, "base": "dev"})
    return "%s the release pull request for v%s (commit %s).\n\n%s" % (
        "Updated" if push else "Dry run:", version, commit[:12], notes)


def move_branches(now, main, stable):
    """The one atomic push. When dev has moved since it was read, the push is refused as a whole: then the release must still be
    the one that waits (it may have been reverted), and the commit for dev is made again. At most three times."""
    tag = "v" + now["version"]
    was = (rev("origin/main"), rev("origin/stable"))
    for attempt in range(3):
        dev = rev("origin/dev")
        back = build_back_merge(dev, main, now["version"])
        refs = ["%s:refs/heads/main" % main, "%s:refs/heads/stable" % stable, "%s:refs/tags/%s" % (stable, tag),
                "%s:refs/heads/dev" % back]
        r = run(["git", "-C", ROOT, "push", "--atomic", "--no-follow-tags", "origin"] + refs)
        if r.returncode == 0:
            return
        fetch()
        if (rev("origin/main"), rev("origin/stable")) == (main, stable):
            return                                                   # it went through, only GitHub's answer was lost
        if rev("origin/dev") == dev or (rev("origin/main"), rev("origin/stable")) != was:
            break
        if state() != now:
            raise Failed("dev has changed while v%s was published, and it does not wait any more: nothing moved" % now["version"])
    raise Failed("the push of main, stable, %s and dev was refused and nothing moved:\n%s" % (tag, r.stderr.strip()[-1500:]))


def draft_release(tag, version, stable, moved):
    """The GitHub Release as a draft with the notes and the ZIP: nobody sees it and no tag is made. Returns its id. `moved`: the
    branches are out already, so a draft with its ZIP is the one that belongs to them, and it is kept."""
    repo = slug()

    def drafts():
        return [r for r in gh("repos/%s/releases?per_page=100" % repo) if r.get("draft") and r.get("tag_name") == tag]

    def complete():
        return next((r["id"] for r in drafts() if [a for a in r.get("assets") or [] if a.get("state") == "uploaded"]), None)
    if moved and complete():
        return complete()
    for old in drafts():                                             # left by a run that stopped
        gh("-X", "DELETE", "repos/%s/releases/%d" % (repo, old["id"]))
    with open(os.path.join(ROOT, ".codex-plugin", "plugin.json"), encoding="utf-8") as fh:
        name = json.load(fh)["name"]
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as fh:
        notes = section_of(fh.read(), version)
    with tempfile.TemporaryDirectory() as tmp:
        archive, text = os.path.join(tmp, "%s-%s-codex.zip" % (name, version)), os.path.join(tmp, "notes.md")
        git("archive", "--format=zip", "-o", archive, stable)
        with open(text, "w", encoding="utf-8") as fh:
            fh.write(notes)
        r = run(["gh", "release", "create", tag, archive, "--repo", repo, "--draft", "--title", version, "--notes-file", text])
        if r.returncode != 0:
            raise Failed("gh release create failed: %s" % r.stderr.strip()[-600:])
    for attempt in range(5):
        made = complete()
        if made:
            return made
        time.sleep(WAIT)
    raise Failed("GitHub does not show the draft of %s with its ZIP" % tag)


def publish(expected, push):
    now = state()
    if expected and expected != now["version"]:
        raise Failed("v%s is not the release that waits (any more): run the workflow again" % expected)
    if now["mode"] != "publish":
        return "Nothing to publish: v%s is out." % now["version"]
    version, source, tag = now["version"], now["commit"], "v" + now["version"]
    if rev("HEAD") != source:
        raise Failed("this checkout is not %s, the commit of v%s: run the workflow again" % (source[:12], version))
    check_files(ROOT, version)
    moved = version_at("origin/main") == version                     # an earlier run got as far as the push
    if moved:
        stable = rev("refs/tags/" + tag)
    else:
        main, stable = build_commits(source, version, push)
    if not push:
        return "Dry run: v%s, stable %s. Nothing is pushed." % (version, stable[:12])
    draft = draft_release(tag, version, stable, moved)
    if not moved:
        move_branches(now, main, stable)
    gh("-X", "PATCH", "repos/%s/releases/%d" % (slug(), draft), data={"draft": False, "make_latest": "true"})
    return "Published v%s: https://github.com/%s/releases/tag/%s" % (version, slug(), tag)


def rehearse():
    source = rev("HEAD")
    if not git_ok("merge-base", "--is-ancestor", source, "origin/dev"):
        raise Failed("a rehearsal runs on a commit of dev")
    version = version_at(source)
    main, _stable = build_commits(source, version, True)
    build_back_merge(rev("origin/dev"), main, version)
    return "Rehearsal passed: GitHub made and signed the three commits of a release as %s. main, stable and dev did not move." % BOT[0]


def report(text):
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text.rstrip() + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True
    sub.add_parser("state")
    p = sub.add_parser("prepare")
    p.add_argument("--version", default="", metavar="X.Y.Z", help="this version instead of the one from the titles")
    p.add_argument("--push", action="store_true")
    p = sub.add_parser("publish")
    p.add_argument("--version", default="", metavar="X.Y.Z", help="fail unless this is the release that waits, or is out")
    p.add_argument("--push", action="store_true")
    sub.add_parser("rehearse")
    a = ap.parse_args(argv)
    try:
        fetch()
        if a.command == "state":
            lines = ["%s=%s" % kv for kv in sorted(state().items())]
            print("\n".join(lines))
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
        elif a.command == "prepare":
            report(prepare(a.version.strip(), a.push))
        elif a.command == "publish":
            report(publish(a.version.strip(), a.push))
        else:
            report(rehearse())
    except Failed as exc:
        report("release.py %s: %s" % (a.command, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
