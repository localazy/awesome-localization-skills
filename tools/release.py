#!/usr/bin/env python3
"""The release flow that .github/workflows/release.yml runs (stdlib, git and the GitHub CLI; "Releasing" in CONTRIBUTING.md).

  python3 tools/release.py state                 # what is due: prepare or publish, the version and its commit
  python3 tools/release.py prepare [--version X.Y.Z] [--push]   # the release pull request: version, notes, manifests
  python3 tools/release.py publish [--push]      # main, stable, the tag, dev and the GitHub Release
  python3 tools/release.py rehearse              # push two signed candidates to temporary branches, check them, delete them

Without --push, prepare and publish build everything, print it and change nothing outside this clone. `rehearse` always
pushes: only the two temporary branches, never main, stable, dev or a tag.

Branches: work is squash-merged into `dev`. `main` holds one commit per release (the files of `dev` at that release) and
`stable` one commit per release with the install tree (tools/build_release.py); the tag v<VERSION> sits on `stable`.

state    X is the last commit on dev that changed VERSION. A missing tag v<VERSION> or GitHub Release means publish, else prepare.
         It reads the remote, not a commit message, so a run that stopped halfway is finished by the next one.
prepare  Takes the commits on dev after X. Each is one pull request; its title is one line of the notes (the title as it reads
         now, so a wrong line is fixed by editing the title of that pull request and running the workflow again).
         `feat` raises the minor version, a `!` before the colon the major one, anything else that is listed the patch.
         Types that change nothing for a user (HIDDEN) are not listed, and alone they make no release.
         Writes VERSION, every manifest, the pinned tags in README.md and the CHANGELOG.md section; pushes one commit to
         `release/next` and opens or updates its pull request against dev.
publish  Runs in a checkout of X, and only when X came from the merged pull request of `release/next`. Makes
           M  on main:    the tree of X, one parent (main)
           S  on stable:  the install tree built from X, one parent (stable)
           B  on dev:     the tree of dev unchanged, parents dev and M, so a branch made from main gives a clean pull request
         all by AUTHOR and signed with the SSH key in the file that RELEASE_SIGNING_KEY_FILE names. M and S first go to
         temporary branches: unless GitHub calls both verified and attributes them to LOGIN, nothing else is pushed. Then one
         atomic push moves main, stable, the tag and dev together, or none of them. Last, the GitHub Release with the notes
         and the Codex ZIP.

The repository is GITHUB_REPOSITORY (OWNER/NAME); `gh` reads its token from GH_TOKEN. Never pushes by force except to
`release/next` and the two temporary branches, which belong to this tool.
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

AUTHOR = ("Localazy", "team@localazy.com")
LOGIN = "localazy-team"                          # the GitHub account of AUTHOR: it holds the public half of the signing key
BOT = ("localazy-bot[bot]", "150278259+localazy-bot[bot]@users.noreply.github.com")
NEXT = "release/next"
CANDIDATES = ("release/candidate-main", "release/candidate-stable")
BRANCHES = ("dev", "main", "stable")
VERSION_RX = re.compile(r"\d+\.\d+\.\d+")
TITLE_RX = re.compile(r"^(?:[^\w\s]\S*\s+)?([a-z]+)(?:\(([^)]+)\))?(!)?:\s+(.+)$")
NUMBER_RX = re.compile(r"\s+\(#(\d+)\)$")
SECTIONS = (("breaking", "💥 Breaking changes"), ("feat", "✨ New"), ("fix", "🐛 Fixes"), ("perf", "⚡ Faster"),
            ("docs", "📝 Docs"), ("other", "🔧 Other changes"))
HIDDEN = ("build", "chore", "ci", "refactor", "release", "style", "test")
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


def release_commit():
    """X: the last commit on dev (first parents only) that changed VERSION."""
    commit = git("log", "--first-parent", "-1", "--format=%H", "origin/dev", "--", "VERSION")
    if not commit:
        raise Failed("no commit on dev touches VERSION")
    return commit


def github_release(tag):
    return gh("repos/%s/releases/tags/%s" % (slug(), tag), missing_ok=True)


def state():
    commit = release_commit()
    version = version_at(commit)
    tag = "v" + version
    due = not git_ok("rev-parse", "-q", "--verify", "refs/tags/" + tag) or github_release(tag) is None
    return {"mode": "publish" if due else "prepare", "version": version, "commit": commit}


# ---- the notes -------------------------------------------------------------------------------------------------------------

def parse_title(title):
    """(kind, scope, breaking, text) of a pull request title; a title without a known type is `other`, whole."""
    title = re.sub(r"[\x00-\x1f\x7f]+", " ", title).strip()
    m = TITLE_RX.match(title)
    if not m or m.group(1) not in HIDDEN + tuple(k for k, _h in SECTIONS):
        return "other", None, False, title
    return m.group(1), m.group(2), bool(m.group(3)), m.group(4).strip()


def changes_since(commit):
    """One dict per pull request merged into dev after `commit`, oldest first (dev's own merges of main are left out)."""
    out, repo, outsiders = [], slug(), {}
    for line in reversed(git("log", "--first-parent", "--no-merges", "--format=%s", commit + "..origin/dev").splitlines()):
        m = NUMBER_RX.search(line)
        title, number, thanks = NUMBER_RX.sub("", line), m and int(m.group(1)), None
        pull = gh("repos/%s/pulls/%d" % (repo, number), missing_ok=True) if number else None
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


def render_notes(changes):
    parts = []
    for kind, heading in SECTIONS:
        lines = []
        for c in changes:
            if c["kind"] == kind:
                text = c["text"].replace("<", "&lt;")
                line = "- " + ("**%s:** " % c["scope"] if c["scope"] else "") + text
                if c["number"]:
                    line += " ([#%d](https://github.com/%s/pull/%d))" % (c["number"], slug(), c["number"])
                lines.append(line + (". Thanks to @%s!" % c["thanks"] if c["thanks"] else ""))
        if lines:
            parts.append("### %s\n\n%s\n" % (heading, "\n".join(lines)))
    return "\n".join(parts) or "Maintenance only: nothing changes for users.\n"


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

def commit_tree(tree_id, parents, message, who, sign=False):
    """A commit object made without touching the working tree. `sign`: with the key of RELEASE_SIGNING_KEY_FILE."""
    env = {"GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1], "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1]}
    config, flags = [], []
    if sign:
        config, flags = ["-c", "gpg.format=ssh", "-c", "user.signingkey=" + sign], ["-S"]
    for p in parents:
        flags += ["-p", p]
    return git(*(config + ["commit-tree"] + flags + ["-m", message, tree_id]), env=env)


def tree_of_folder(folder):
    """The Git tree of every file under `folder` (modes included), through an index of its own."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        paths = ["--git-dir=" + git("rev-parse", "--absolute-git-dir"), "--work-tree=" + folder]
        git("-C", folder, *(paths + ["add", "-A", "-f", "."]), env=env)
        return git("write-tree", env=env)


def signing_key(required):
    path = os.environ.get("RELEASE_SIGNING_KEY_FILE", "")
    if path and os.path.isfile(path):
        return os.path.abspath(path)
    if required:
        raise Failed("RELEASE_SIGNING_KEY_FILE names no file: a release is never pushed unsigned")
    return False


def build_commits(source, version, key):
    """(M, S): the candidates for main and stable, built from `source`, the commit this checkout is at."""
    if rev("HEAD") != source or git("status", "--porcelain", "--untracked-files=no"):
        raise Failed("the checkout is not a clean %s" % source[:12])
    main = commit_tree(tree(source), [rev("origin/main")], "🚀 release: %s" % version, AUTHOR, key)
    with tempfile.TemporaryDirectory() as tmp:
        for args in (["--check"], ["--out", os.path.join(tmp, "tree")]):
            r = run([sys.executable, "-B", os.path.join(TOOLS, "build_release.py")] + args, cwd=ROOT)
            if r.returncode != 0:
                raise Failed("build_release.py %s failed:\n%s" % (args[0], (r.stdout + r.stderr).strip()[-1500:]))
        built = tree_of_folder(os.path.join(tmp, "tree"))
    stable = commit_tree(built, [rev("origin/stable")],
                         "🔖 release: v%s, the install tree of main %s" % (version, main[:12]), AUTHOR, key)
    return main, stable


def check_candidates(commits, wait=3):
    """Push the candidates to temporary branches and let GitHub judge them: verified, and by LOGIN. Always deletes the branches."""
    refs = ["%s:refs/heads/%s" % (c, b) for c, b in zip(commits, CANDIDATES)]
    git("push", "--quiet", "--force", "--no-follow-tags", "origin", *refs)
    try:
        for commit in commits:
            for attempt in range(5):
                seen = gh("repos/%s/commits/%s" % (slug(), commit), missing_ok=True) or {}
                check = (seen.get("commit") or {}).get("verification") or {}
                login = (seen.get("author") or {}).get("login")
                if check.get("verified") and login == LOGIN:
                    break
                time.sleep(wait)
            else:
                raise Failed("GitHub does not show %s as a verified commit by %s (verified: %s, reason: %s, account: %s). Is the "
                             "public half of the signing key on that account, as a Signing Key?"
                             % (commit[:12], LOGIN, check.get("verified"), check.get("reason"), login))
    finally:
        git("push", "--quiet", "--no-follow-tags", "origin", "--delete", *CANDIDATES)


# ---- the commands ----------------------------------------------------------------------------------------------------------

def write_release_files(root, old, new, notes, date):
    """VERSION, the manifests, the tags README.md pins and the changelog section, in the checkout at `root`."""
    def edit(rel, change):
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(change(text))
    edit("VERSION", lambda _t: new + "\n")
    check_manifests.write_versions(new, root=root)
    edit("README.md", lambda t: re.sub(r"(?<![\w.-])v%s(?![\w-]|\.\d)" % re.escape(old), "v" + new, t))
    edit("CHANGELOG.md", lambda t: insert_section(t, new, date, notes, "https://github.com/%s/releases/tag/v%s" % (slug(), new)))


def check_files(root, version):
    res = release_check.run_checks(root, expect=version, only=("version", "changelog", "secrets"))
    if res.failed:
        raise Failed("; ".join("%s: %s" % (c, m) for c, s, m in res.items if s == "FAIL"))


def prepare(asked, push):
    old_commit = release_commit()
    old = version_at(old_commit)
    changes = changes_since(old_commit)
    version = asked or bump(old, changes)
    if not version:
        return "Nothing to release: no change since v%s that a user would notice." % old
    if not VERSION_RX.fullmatch(version) or release_check.vkey(version) <= release_check.vkey(old):
        raise Failed("the version must be X.Y.Z and above %s" % old)
    notes = render_notes(changes)
    base = rev("origin/dev")
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "dev")
        git("worktree", "add", "--quiet", "--detach", work, base)
        try:
            write_release_files(work, old, version, notes, datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
            check_files(work, version)
            r = run(["git", "-C", work, "add", "-u"])
            made = run(["git", "-C", work, "write-tree"])
            if r.returncode or made.returncode:
                raise Failed("the release files could not be staged")
        finally:
            git("worktree", "remove", "--force", work)
    commit = commit_tree(made.stdout.strip(), [base], "🚀 release: %s" % version, BOT)
    title = "🚀 release: %s" % version
    body = ("Merging this pull request publishes **v%s**: `main`, `stable`, the tag and the GitHub Release.\n\n%s\n---\n\n"
            "The notes are the titles of the merged pull requests. To change a line, edit the title of that pull request and run "
            "the `release` workflow again. This branch is rewritten on every change of `dev`.\n" % (version, notes))
    if push:
        git("push", "--quiet", "--force", "--no-follow-tags", "origin", "%s:refs/heads/%s" % (commit, NEXT))
        repo = slug()
        pulls = gh("repos/%s/pulls?state=open&base=dev&head=%s:%s" % (repo, repo.split("/")[0], NEXT))
        if pulls:
            gh("-X", "PATCH", "repos/%s/pulls/%d" % (repo, pulls[0]["number"]), data={"title": title, "body": body})
        else:
            gh("-X", "POST", "repos/%s/pulls" % repo, data={"title": title, "body": body, "head": NEXT, "base": "dev"})
    return "%s the release pull request for v%s (commit %s).\n\n%s" % (
        "Updated" if push else "Dry run:", version, commit[:12], notes)


def check_approved(commit):
    """X must be the squash of the merged pull request of release/next in this repository."""
    repo = slug()
    for pull in gh("repos/%s/commits/%s/pulls" % (repo, commit)):
        head = pull.get("head") or {}
        if (pull.get("merged_at") and head.get("ref") == NEXT and (head.get("repo") or {}).get("full_name") == repo
                and (pull.get("base") or {}).get("ref") == "dev" and pull.get("merge_commit_sha") == commit):
            return pull["number"]
    raise Failed("VERSION changed in %s, which is not the merged pull request of %s: set VERSION back in a pull request, the "
                 "release workflow raises it" % (commit[:12], NEXT))


def move_branches(tag, main, stable, key):
    """The one atomic push. dev may have moved on since X: its commit is made again, at most three times."""
    was = (rev("origin/main"), rev("origin/stable"))
    for attempt in range(3):
        dev = rev("origin/dev")
        back = commit_tree(tree(dev), [dev, main], "🔀 chore: dev takes in release %s" % tag, AUTHOR, key)
        refs = ["%s:refs/heads/main" % main, "%s:refs/heads/stable" % stable, "%s:refs/tags/%s" % (stable, tag),
                "%s:refs/heads/dev" % back]
        r = run(["git", "-C", ROOT, "push", "--atomic", "--no-follow-tags", "origin"] + refs)
        if r.returncode == 0:
            return
        fetch()
        if rev("origin/dev") == dev or (rev("origin/main"), rev("origin/stable")) != was:
            break
    raise Failed("the push of main, stable, %s and dev was refused and nothing moved:\n%s" % (tag, r.stderr.strip()[-1500:]))


def create_release(tag, version, stable):
    repo = slug()
    for old in gh("repos/%s/releases?per_page=100" % repo):
        if old.get("draft") and old.get("tag_name") == tag:          # left by a run that stopped while it uploaded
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
        r = run(["gh", "release", "create", tag, archive, "--repo", repo, "--verify-tag", "--latest", "--title", version,
                 "--notes-file", text])
        if r.returncode != 0:
            raise Failed("gh release create failed: %s" % r.stderr.strip()[-600:])


def publish(push):
    now = state()
    if now["mode"] != "publish":
        return "Nothing to publish: v%s is out." % now["version"]
    version, source, tag = now["version"], now["commit"], "v" + now["version"]
    pull = check_approved(source)
    check_files(ROOT, version)
    if git_ok("rev-parse", "-q", "--verify", "refs/tags/" + tag):     # the push went through, only the Release is missing
        stable = rev("refs/tags/" + tag)
    else:
        key = signing_key(push)
        main, stable = build_commits(source, version, key)
        if not push:
            return "Dry run: v%s from #%d, main %s and stable %s. Nothing is pushed." % (version, pull, main[:12], stable[:12])
        check_candidates((main, stable))
        move_branches(tag, main, stable, key)
    if push:
        create_release(tag, version, stable)
    return "%s v%s: https://github.com/%s/releases/tag/%s" % ("Published" if push else "Dry run:", version, slug(), tag)


def rehearse():
    source = rev("origin/dev")
    main, stable = build_commits(source, version_at(source), signing_key(True))
    check_candidates((main, stable))
    return "Rehearsal passed: GitHub shows both candidates as verified commits by %s. main, stable and dev did not move." % LOGIN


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
    sub.add_parser("publish").add_argument("--push", action="store_true")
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
            report(publish(a.push))
        else:
            report(rehearse())
    except Failed as exc:
        report("release.py %s: %s" % (a.command, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
