#!/usr/bin/env python3
"""The text guards of a refactor: what must not change, proved against a Git revision.

  python3 tools/textguard.py frontmatter REV                          # G1: the frontmatter of every skills/*/SKILL.md
  python3 tools/textguard.py lines REV --only-old-matching 'tests/'   # G3: the shipped text changes only on lines like these
  python3 tools/textguard.py paths REV [--skip PATH ...]              # G6: no home-folder or temp-folder path in a changed file
  python3 tools/textguard.py public --tree DIR [--hosts-report]       # a tree that may be published: no private material

Modes (REV is any revision Git resolves to a commit; "now" is the working tree, which in a clean clone is HEAD):
  frontmatter  the set of skills/<name>/SKILL.md paths now equals the set at REV, and for each the bytes from line 1 to the
               closing `---` line (included) are equal. A file without a frontmatter block compares as the whole file.
  lines        in the diff against REV of skills/*/SKILL.md and of every file under skills/*/references/ (renames off, so a
               moved file is a deletion and an addition; an untracked file there is all added), every removed line matches
               the regular expression RX (re.search), and every added line is a removed line of the same hunk with characters
               deleted (a subsequence of it), each removed line used at most once.
  paths        every file that `git diff --name-only -z --diff-filter=d REV HEAD` lists (deletions left out) is read as HEAD
               holds it (the commit the guard certifies, never the working tree: an edit that is not committed cannot hide a
               committed line), and a line that holds a home-folder path (a macOS one, or one under /home with a user name)
               or a temp-folder path (the macOS private temp folder, the per-user temp folders under /var) fails. A line that
               stands unchanged in the same file at REV is not counted: the guard is about what the commits add. --skip PATH
               leaves a file out (a document that quotes the pattern); a PATH that ends with `/` leaves out a folder. No
               changed path is clean. A path that HEAD does not hold as a file (a submodule entry) is exit 2.
  public       every file of the folder DIR (a tree to publish; a `.git` folder is left out), its text, its path, and in a JSON
               file every key and string value once decoded (so an escape cannot hide a match), fails on:
               - a server source file or package: a CamelCase Kotlin file name (suffix .kt), a `server-<name>` repository
                 name (a short list of ordinary words such as server-side is not one), the package com/localazy followed by a
                 slash (or its dotted form), a src/main path with a server marker on the same line, and the two resource
                 folders only the server has (src/main/res alone is a user's Android path and passes);
               - a pointer to private material: research or /internal followed by a slash;
               - a name from Localazy's own codebase: a CamelCase class name right after the word backend or server (or
                 after "code reading"), a localazy-<name> token or a GitHub repository localazy/<repository> that
                 tools/public_names.json does not list (a private repository, skill or bundle), and a phrase that ties a
                 result to one internal app: the app's acronym after "the", the name of a reference comparison, a
                 "product-" package name, or "measured" followed by on, in or against;
               - a path of someone's machine (the patterns of `paths`);
               - a file that is not UTF-8 text (an image, a binary fixture) unless tools/public_assets.json pins it by path,
                 Git mode and SHA-256; a pinned file that is missing or differs fails too;
               - a host that tools/public_hosts.json does not list: the host of every URL, the domain of every e-mail address
                 and every bare host name with a known top-level domain.
               --assets FILE, --hosts FILE and --names FILE read other lists (default: the tree's own
               tools/public_assets.json, tools/public_hosts.json and tools/public_names.json). --hosts-report also prints every host found, with its count and first file, on
               stderr, for a person to read.

Each mode prints nothing when clean. A violation is one line on stdout, `path:line: what`; the summary goes to stderr.
Exit codes: 0 clean, 1 a violation, 2 the guard could not read what it must (a revision Git does not know, a file it cannot
open, Git failing) or a usage error.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import collections
import hashlib
import json
import os
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_MD_RX = re.compile(r"^skills/[^/]+/SKILL\.md$")
LINES_PATHSPECS = (":(glob)skills/*/SKILL.md", ":(glob)skills/*/references/**")
HUNK_RX = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
# The patterns are written so that this file does not match them itself (the guard reads every changed file, this one too).
PATH_PATTERNS = (
    ("a macOS home-folder path", re.compile(br"/Users(?=/)")),
    ("a home-folder path", re.compile(br"/home/[A-Za-z0-9._-]+")),
    ("a macOS temp-folder path", re.compile(br"/private/(?:tmp)\b")),
    ("a per-user temp-folder path", re.compile(br"/var/(?:folders)\b")),
)

# Mode `public`. Each pattern needs a character in the text that its own source does not have at that place (a lookahead, a
# split literal), so a scan of this file finds nothing.
ORDINARY_SERVER_WORDS = ("side", "rendered", "sent", "less", "client", "wide", "only", "error", "errors")
SERVER_NAME_RX = re.compile(r"(?<![A-Za-z0-9_.])server-(?!(?:%s)(?![a-z0-9-]))[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
                            % "|".join(ORDINARY_SERVER_WORDS))
SERVER_MARKERS = (SERVER_NAME_RX, re.compile("localazy/" "server"), re.compile(r"(?<![A-Za-z0-9.-])com[/.]localazy(?=[/.])"))
PUBLIC_PATTERNS = (
    ("a server source file (a CamelCase .kt name)", re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Za-z0-9]*\.kt(?![A-Za-z0-9_])")),
    ("a server repository name", SERVER_NAME_RX),
    ("a server package path", re.compile(r"(?<![A-Za-z0-9.-])com/localazy(?=/)|(?<![A-Za-z0-9.-])com\.localazy\.(?=[a-z])")),
    ("a server resource folder", re.compile(r"src/main/resources/(?:locales|config)(?=/)")),
    ("a pointer to private material", re.compile(r"research(?=/)|/internal(?=/)")),
    ("a backend class name", re.compile(r"\b(?:[Bb]ackend|[Ss]erver)\s+(?:class\s+|code\s+)?[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b"
                                        r"|\bcode reading[,:]\s+[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")),
    ("a result tied to one internal app", re.compile(r"\bthe SP(?=A\b)A|(?i:\bground[- ]truth\b)|\bproduct-[a-z]{2,}\b"
                                                     r"|(?i:\bmeasured (?:on|in|against)\b(?! purpose))")),
    # a count or an example presented as coming from one real application (tools/test_textguard.py has the shapes)
    ("a count credited to a real application", re.compile(r"(?i)\b\d[\d,.]*%?\s(?:[^\s.;:]+\s){0,6}?(?:in|on|from|across|of)\s(?:(?:a|the|our|one|two|three|several)\s)?"
                                           r"(?=real\s|production\s|customer\s)\w+\s(?:apps?|projects?|codebases?|monorepos?|catalogs?|sites?)\b"
                                           r"|\b(?:in|on|from|across)\s(?:(?:a|the|our|one|two|three|several)\s)?(?=real\s|production\s|customer\s)\w+\s"
                                           r"(?:apps?|projects?|codebases?|monorepos?|catalogs?|sites?)\b[^.;\n]{0,40}?\b\d[\d,]*\b"
                                           r"|\b(?=real\s|production\s|customer\s)\w+\s(?:apps?|projects?|catalogs?|codebases?)\s(?:had|has|have|showed|gave|counted|reported)\b"
                                           r"|\btru(?=th\s(?:examples?|sets?)\b)th\s\w+")),
) + tuple((name, re.compile(rx.pattern.decode("ascii"))) for name, rx in PATH_PATTERNS)
SRC_MAIN_RX = re.compile(r"src/main(?=/)")
PUBLIC_ASSETS = os.path.join("tools", "public_assets.json")
PUBLIC_HOSTS = os.path.join("tools", "public_hosts.json")
PUBLIC_NAMES = os.path.join("tools", "public_names.json")
LOCALAZY_NAME_RX = re.compile(r"(?<![\w@/.-])localazy-[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
LOCALAZY_REPO_RXS = (re.compile(r"github\.com/localazy/([A-Za-z0-9_.-]+)"),
                     re.compile(r"(?<![\w@./-])localazy/([a-z0-9]+(?:-[a-z0-9]+)+)(?![\w/-])"))
URL_HOST_RX = re.compile(r"(?<![A-Za-z0-9+.-])(?:https?|wss?|ftp|ssh|git\+https?)://([^\s/?#'\"<>()\[\]{}`|\\,;]+)", re.I)
EMAIL_RX = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,})(?![A-Za-z0-9-])")
# Top-level domains a bare host name (no scheme) is recognised by. Left out on purpose: those that are also language codes
# (`address.de` is a worksheet row), file extensions (.sh, .py, .md) or common attribute names (`self.app`, `log.info`). A host
# in a URL is always found, whatever its domain; a dotted name that goes on (`java.net.URI`) is not a bare host.
BARE_TLDS = ("com", "org", "net", "io", "dev", "ai", "cloud", "example", "invalid", "localhost")
BARE_HOST_RX = re.compile(r"(?<![A-Za-z0-9_./@-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:%s))(?![A-Za-z0-9_-]|\.[A-Za-z0-9])"
                          % "|".join(BARE_TLDS), re.I)


def public_line_findings(line):
    """The names of the public patterns a line of text matches (in pattern order, each once)."""
    out = [name for name, rx in PUBLIC_PATTERNS if rx.search(line)]
    if SRC_MAIN_RX.search(line) and any(m.search(line) for m in SERVER_MARKERS) and "a server source path" not in out:
        out.append("a server source path (src/main/ with a server marker)")
    return out


def hosts_in(text):
    """Every host a text names: URL hosts (no user, no port), e-mail domains and bare host names, lower case, in order."""
    out = []
    for m in URL_HOST_RX.finditer(text):
        host = m.group(1).rsplit("@", 1)[-1]
        host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.split(":", 1)[0]
        host = host.strip(".").lower()
        if host and not any(c in host for c in "{}$<>%*"):        # a template such as {host} or ${HOST} is not a host
            out.append(host)
    out += [m.group(1).lower() for m in EMAIL_RX.finditer(text)]
    out += [m.group(1).lower() for m in BARE_HOST_RX.finditer(text)]
    return out


def json_strings(value):
    """Every key and string value of parsed JSON, decoded."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from json_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from json_strings(v)
    elif isinstance(value, str):
        yield value


def load_list(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        raise Unreadable("cannot read the %s %s: %s" % (what, path, exc.strerror or exc))
    except ValueError as exc:
        raise Unreadable("the %s %s is not valid JSON: %s" % (what, path, exc))


def tree_files(tree):
    """(rel path, absolute path) of every file under `tree`, sorted; a `.git` folder is left out. A symbolic link is exit 2."""
    out = []
    for dp, dn, fn in os.walk(tree):
        dn[:] = sorted(d for d in dn if d != ".git")
        for name in dn + fn:
            p = os.path.join(dp, name)
            if os.path.islink(p):
                raise Unreadable("%s is a symbolic link: a tree to publish holds folders and files only" % os.path.relpath(p, tree))
        out += [(os.path.relpath(os.path.join(dp, f), tree).replace(os.sep, "/"), os.path.join(dp, f)) for f in sorted(fn)]
    return sorted(out)


def localazy_names(line, names, repos):
    """The Localazy names of a line that the name list does not allow."""
    out = ["the Localazy name %s is not in %s" % (t, PUBLIC_NAMES) for t in LOCALAZY_NAME_RX.findall(line) if t not in names]
    for rx in LOCALAZY_REPO_RXS:
        for m in rx.finditer(line):
            repo = m.group(1)[:-4] if m.group(1).endswith(".git") else m.group(1).rstrip(".")
            if repo not in repos:
                out.append("the repository localazy/%s is not in %s" % (repo, PUBLIC_NAMES))
    return out


def check_public(tree, assets_path=None, hosts_path=None, report=None, names_path=None):
    """The findings of mode `public` on a folder (lines `path:line: what`). `report` (a dict) receives host -> [count, first]."""
    tree = os.path.abspath(tree)
    if not os.path.isdir(tree):
        raise Unreadable("%s is not a folder" % tree)
    assets = load_list(assets_path or os.path.join(tree, PUBLIC_ASSETS), "asset list")
    hosts_doc = load_list(hosts_path or os.path.join(tree, PUBLIC_HOSTS), "host list")
    names_doc = load_list(names_path or os.path.join(tree, PUBLIC_NAMES), "name list")
    names = set(names_doc.get("localazy_names") or []) if isinstance(names_doc, dict) else set()
    repos = set(names_doc.get("repositories") or []) if isinstance(names_doc, dict) else set()
    pinned = assets.get("files") if isinstance(assets, dict) else None
    allowed = hosts_doc.get("hosts") if isinstance(hosts_doc, dict) else None
    if not isinstance(pinned, dict) or not isinstance(allowed, list):
        raise Unreadable("the asset list needs {\"files\": {path: {mode, sha256}}} and the host list {\"hosts\": [...]}")
    allowed = {h.lower() for h in allowed if isinstance(h, str)}
    out, seen_assets = [], set()
    found = report if report is not None else {}
    for rel, path in tree_files(tree):
        for what in public_line_findings(rel) + localazy_names(" ".join(rel.split("/")), names, repos):   # each folder name
            out.append("%s:0: %s in the path" % (rel, what))
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            raise Unreadable("cannot read %s: %s" % (rel, exc.strerror or exc))
        text = None
        if b"\0" not in data:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
        if text is None:
            seen_assets.add(rel)
            mode = "100755" if os.stat(path).st_mode & 0o100 else "100644"
            pin = pinned.get(rel)
            if not isinstance(pin, dict):
                out.append("%s:0: a file that is not UTF-8 text and that %s does not pin" % (rel, PUBLIC_ASSETS))
            elif pin.get("sha256") != hashlib.sha256(data).hexdigest() or pin.get("mode", "100644") != mode:
                out.append("%s:0: differs from its pin in %s (a person looks at it, then updates the pin)" % (rel, PUBLIC_ASSETS))
            continue
        units = [(i, line) for i, line in enumerate(text.splitlines(), 1)]
        if rel.endswith(".json"):
            try:
                units += [(0, s) for s in json_strings(json.loads(text))]
            except ValueError:
                pass                                          # an invalid JSON fixture is scanned as text only
        for n, line in units:
            for what in public_line_findings(line) + localazy_names(line, names, repos):
                out.append("%s:%d: %s" % (rel, n, what))
            for host in hosts_in(line):
                entry = found.setdefault(host, [0, "%s:%d" % (rel, n)])
                entry[0] += 1
                if host not in allowed:
                    out.append("%s:%d: the host %s is not in %s" % (rel, n, host, PUBLIC_HOSTS))
    for rel in sorted(set(pinned) - seen_assets):
        out.append("%s:0: pinned in %s but not in the tree (remove the pin)" % (rel, PUBLIC_ASSETS))
    return sorted(set(out), key=lambda x: (x.split(":", 1)[0], x))


class Unreadable(Exception):
    """The guard cannot read what it must: exit 2."""


def git(root, *args):
    """The stdout bytes of a Git command run in `root`; Unreadable when Git fails."""
    cmd = ["git", "-C", root, "-c", "core.quotepath=off"] + list(args)
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise Unreadable("cannot run git: %s" % exc)
    if r.returncode != 0:
        raise Unreadable("git %s failed: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()))
    return r.stdout


def resolve(root, rev):
    """The commit id of `rev`; Unreadable when Git does not know it."""
    try:
        return git(root, "rev-parse", "--verify", "--quiet", rev + "^{commit}").decode("ascii").strip()
    except Unreadable:
        raise Unreadable("%s is not a commit of %s" % (rev, root))


def nul_list(data):
    return [p.decode("utf-8", "surrogateescape") for p in data.split(b"\0") if p]


def blob(root, rev, path):
    """The bytes of `path` at `rev`, or None when the path does not exist there."""
    r = subprocess.run(["git", "-C", root, "cat-file", "-e", "%s:%s" % (rev, path)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        return None
    return git(root, "cat-file", "blob", "%s:%s" % (rev, path))


def read_now(root, rel):
    path = os.path.join(root, rel)
    try:
        if os.path.islink(path):
            return os.readlink(path).encode("utf-8", "surrogateescape")
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise Unreadable("cannot read %s: %s" % (rel, exc.strerror or exc))


def frontmatter_block(data):
    """The bytes from line 1 to the closing `---` line, both included; the whole data when there is no closed block."""
    lines = data.splitlines(True)
    if not lines or lines[0].rstrip(b"\r\n") != b"---":
        return data
    for i in range(1, len(lines)):
        if lines[i].rstrip(b"\r\n") == b"---":
            return b"".join(lines[:i + 1])
    return data


def check_frontmatter(root, rev):
    commit = resolve(root, rev)
    then = {p for p in nul_list(git(root, "ls-tree", "-r", "--name-only", "-z", commit, "--", "skills")) if SKILL_MD_RX.match(p)}
    base = os.path.join(root, "skills")
    now = set()
    if os.path.isdir(base):
        for name in os.listdir(base):
            if os.path.lexists(os.path.join(base, name, "SKILL.md")):      # something by that name; reading it may still fail
                now.add("skills/%s/SKILL.md" % name)
    out = ["%s: missing now (it exists at %s)" % (p, rev) for p in sorted(then - now)]
    out += ["%s: new (it does not exist at %s)" % (p, rev) for p in sorted(now - then)]
    for p in sorted(then & now):
        if frontmatter_block(blob(root, commit, p)) != frontmatter_block(read_now(root, p)):
            out.append("%s:1: the frontmatter differs from %s" % (p, rev))
    return out


def is_subsequence(short, long):
    it = iter(long)
    return all(ch in it for ch in short)


def parse_hunks(diff_text):
    """[(old_start, new_start, removed lines, added lines)] of a `git diff -U0` text (one file)."""
    hunks, cur = [], None
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            cur = None
            continue
        m = HUNK_RX.match(line)
        if m:
            cur = (int(m.group(1)), int(m.group(2)), [], [])
            hunks.append(cur)
            continue
        if cur is None:
            continue                                   # a header line: ---, +++, index, mode
        if line.startswith("-"):
            cur[2].append(line[1:])
        elif line.startswith("+"):
            cur[3].append(line[1:])
    return hunks


def check_hunk(rel, hunk, rx):
    old_start, new_start, removed, added = hunk
    out = []
    for i, line in enumerate(removed):
        if not rx.search(line):
            out.append("%s:%d: a removed line that does not match %r: %s" % (rel, old_start + i, rx.pattern, line.strip()[:160]))
    # a full one-to-one matching of added lines to removed lines: a greedy pick can take the only possible
    # predecessor of a later line; each removed line still pays for one added line at most
    fits = [[k for k, old in enumerate(removed) if is_subsequence(line, old)] for line in added]
    owner = {}

    def place(i, seen):
        for k in fits[i]:
            if k not in seen:
                seen.add(k)
                if k not in owner or place(owner[k], seen):
                    owner[k] = i
                    return True
        return False
    for i, line in enumerate(added):
        if not place(i, set()):
            out.append("%s:%d: an added line that is not a removed line of its hunk with characters deleted: %s"
                       % (rel, new_start + i, line.strip()[:160]))
    return out


def check_lines(root, rev, pattern):
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        raise Unreadable("--only-old-matching: not a regular expression: %s" % exc)
    commit = resolve(root, rev)
    changed = nul_list(git(root, "diff", "--name-only", "-z", "--no-renames", commit, "--", *LINES_PATHSPECS))
    out = []
    for rel in changed:
        text = git(root, "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", "--text", commit, "--",
                   ":(literal)" + rel).decode("utf-8", "surrogateescape")
        for hunk in parse_hunks(text):
            out += check_hunk(rel, hunk, rx)
    for rel in nul_list(git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *LINES_PATHSPECS)):
        lines = read_now(root, rel).decode("utf-8", "surrogateescape").splitlines()
        if lines:
            out += check_hunk(rel, (0, 1, [], lines), rx)
    return out


def skipped(rel, skips):
    return any(rel == s or (s.endswith("/") and rel.startswith(s)) for s in skips)


def check_paths(root, rev, skips):
    commit = resolve(root, rev)
    changed = nul_list(git(root, "diff", "--name-only", "-z", "--diff-filter=d", commit, "HEAD"))
    out = []
    for rel in changed:
        if skipped(rel, skips):
            continue
        data = blob(root, "HEAD", rel)                 # the bytes of the commit, not of the working tree
        if data is None:
            raise Unreadable("cannot read %s at HEAD" % rel)
        if not any(rx.search(data) for _name, rx in PATH_PATTERNS):
            continue
        old = blob(root, commit, rel)
        before = collections.Counter(old.splitlines()) if old is not None else collections.Counter()
        for n, line in enumerate(data.splitlines(), 1):
            hits = [name for name, rx in PATH_PATTERNS if rx.search(line)]
            if not hits:
                continue
            if before[line] > 0:
                before[line] -= 1                      # this line stands at REV already: not added by the commits
                continue
            out.append("%s:%d: %s" % (rel, n, ", ".join(hits)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=ROOT, help="the repository (default: this one)")
    sub = ap.add_subparsers(dest="mode", metavar="MODE")
    sub.required = True
    p = sub.add_parser("frontmatter", help="G1: the frontmatter of every skills/*/SKILL.md equals REV")
    p.add_argument("rev")
    p = sub.add_parser("lines", help="G3: shipped text changes only on removed lines that match RX")
    p.add_argument("rev")
    p.add_argument("--only-old-matching", required=True, metavar="RX")
    p = sub.add_parser("paths", help="G6: no home-folder or temp-folder path added in a changed file")
    p.add_argument("rev")
    p.add_argument("--skip", action="append", default=[], metavar="PATH", help="leave this file (or folder/) out; repeatable")
    p = sub.add_parser("public", help="a tree that may be published: no server path, private pointer, machine path, unpinned "
                                      "binary file or unlisted host")
    p.add_argument("--tree", required=True, metavar="DIR", help="the folder to check (a built or exported tree)")
    p.add_argument("--assets", metavar="FILE", help="the asset list (default: DIR/%s)" % PUBLIC_ASSETS)
    p.add_argument("--hosts", metavar="FILE", help="the host list (default: DIR/%s)" % PUBLIC_HOSTS)
    p.add_argument("--names", metavar="FILE", help="the Localazy name list (default: DIR/%s)" % PUBLIC_NAMES)
    p.add_argument("--hosts-report", action="store_true", help="also print every host found, its count and first file, on stderr")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    try:
        report = {}
        if a.mode == "frontmatter":
            out = check_frontmatter(root, a.rev)
        elif a.mode == "lines":
            out = check_lines(root, a.rev, a.only_old_matching)
        elif a.mode == "public":
            out = check_public(a.tree, a.assets, a.hosts, report, a.names)
        else:
            out = check_paths(root, a.rev, a.skip)
    except Unreadable as exc:
        print("textguard %s: cannot check: %s" % (a.mode, exc), file=sys.stderr)
        return 2
    for line in out:
        print(line)
    if a.mode == "public" and a.hosts_report:
        for host in sorted(report):
            print("host %-40s %5d  %s" % (host, report[host][0], report[host][1]), file=sys.stderr)
    if out:
        print("textguard %s: %d violation(s) %s" % (a.mode, len(out), ("in " + a.tree) if a.mode == "public" else ("against " + a.rev)),
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
