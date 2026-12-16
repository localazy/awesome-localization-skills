#!/usr/bin/env python3
"""Build the ship tree: what an install carries, and nothing else (the allow-list is tools/ship.json).

  python3 tools/build_release.py --out DIR [--manifest]   # write the tree into DIR (new or empty); --manifest prints it too
  python3 tools/build_release.py --manifest               # build into a temp folder and print the manifest only
  python3 tools/build_release.py --check                  # build into a temp folder and check it (tools/check.py, step ship-tree)

The tree: every file on disk that a pattern of tools/ship.json selects (`dir/**` or an exact path; caches are never taken:
__pycache__/, .venv/, *.pyc, .DS_Store, *.swp), copied byte for byte with its executable bit (a file is 0755 or 0644 in the tree). In the files named under
`rewrite_links` (README.md), a relative Markdown link to a path that does not ship is rewritten to that file on the main
branch (`base`), so the link still works in an install. A symbolic link is refused.
The manifest: one line per file, `<path>\\t<mode>\\t<sha256>`, sorted by path; the mode is Git's (100644 or 100755).

--check fails (exit 1) when:
  - the built manifest differs from what the allow-list selects from `git ls-files` (paths and Git modes from the index,
    bytes from the working tree, with the same link rewriting): an untracked or missing file, a mode or a byte that differs.
    This covers the binary icon, an empty file and a dotfile, which a text search would skip;
  - a tracked file under skills/ is in no pattern;
  - the tree holds a folder named in `forbidden_folders` (tests, research, tools, shared) or a file that `forbidden_files`
    matches (test_*.py);
  - a file that every install needs is not in the tree, whatever tools/ship.json selects: the mandatory
    top-level files (REQUIRED: README.md, LICENSE) and every host manifest that the repository tracks (the plugin and
    marketplace manifests and gemini-extension.json of tools/check_manifests.py);
  - a manifest file of the tree names a path that leaves the tree, that the tree lacks, or that is not of the kind its
    key needs (`source`, `path` and `skills` name a folder, `contextFileName`, `icon` and `logo` a file);
  - a manifest's version differs from the version source (VERSION).
A pattern of tools/ship.json (and a file of `rewrite_links`) is a relative path inside the repository, checked before
anything is written: an absolute path, a `..` part or a path that is not in its normal form is a usage error (exit 2).
It prints `ship-tree: N files, B bytes` (and each problem). Exit codes: 0 ok, 1 a check failed, 2 usage error or something
it could not read (no Git work tree, an unreadable file, a malformed tools/ship.json).
"""
import sys
sys.dont_write_bytecode = True
import argparse
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import check_manifests  # noqa: E402  (VERSION_FILES: the manifests that carry the version)

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
SHIP = os.path.join("tools", "ship.json")
LINK_RX = re.compile(r"(\]\()([^)\s]+)(\))")
PATH_KEYS = ("source", "path", "skills", "contextFileName", "icon", "logo")
FOLDER_KEYS = ("source", "path", "skills")                # what each key of PATH_KEYS names: a folder, else a file
# Fields that name a file or folder of the tree and never a URL: a scheme or a drive prefix there is refused.
LOCAL_ONLY = ("contextFileName", "skills", "path")
URL_RX = re.compile(r"^(?:https?|git\+https?|ssh)://")     # what a `source`, `icon` or `logo` may be instead of a local path
REQUIRED = ("README.md", "LICENSE")                       # in every install, whatever tools/ship.json says
CACHE_DIRS = ("__pycache__", ".venv")
CACHE_FILES = ("*.pyc", ".DS_Store", "*.swp")        # with CACHE_DIRS: the cache patterns of the root .gitignore


class Unreadable(Exception):
    """Something the builder must read is missing or malformed: exit 2."""


def load_ship(root):
    try:
        with open(os.path.join(root, SHIP), encoding="utf-8") as fh:
            ship = json.load(fh)
    except (OSError, ValueError) as exc:
        raise Unreadable("cannot read %s: %s" % (SHIP, exc))
    if not isinstance(ship.get("include"), list) or not all(isinstance(p, str) and p for p in ship["include"]):
        raise Unreadable("%s: `include` must be a list of paths and folder/** patterns" % SHIP)
    ship.setdefault("rewrite_links", {"files": [], "base": ""})
    ship.setdefault("forbidden_folders", [])
    ship.setdefault("forbidden_files", [])
    for pat in ship["include"] + list(ship["rewrite_links"].get("files", [])):
        if not inside_relative(pat[:-3] if pat.endswith("/**") else pat):
            raise Unreadable("%s: %r is not a relative path inside the repository (no leading /, no `..`, in normal form)"
                             % (SHIP, pat))
    return ship


def inside_relative(rel):
    """True for a relative POSIX path in normal form that stays inside its base: no leading / or drive, no `..` part."""
    return (isinstance(rel, str) and bool(rel) and not rel.startswith(("/", "\\")) and ":" not in rel.split("/")[0]
            and posixpath.normpath(rel) == rel and ".." not in rel.split("/") and rel != ".")


def selected(rel, patterns):
    """True when a pattern selects the path: `dir/**` takes every file under dir, any other pattern is an exact path."""
    for pat in patterns:
        if pat.endswith("/**"):
            if rel.startswith(pat[:-2]):
                return True
        elif rel == pat:
            return True
    return False


def linked_component(root, rel):
    """The first component of `rel` (from the root down, the last one included) that is a symbolic link, or None."""
    parts = rel.split("/")
    for i in range(1, len(parts) + 1):
        if os.path.islink(os.path.join(root, *parts[:i])):
            return "/".join(parts[:i])
    return None


def walk_selected(root, ship):
    """The rel paths of the files on disk that the allow-list selects (sorted); caches (CACHE_DIRS, CACHE_FILES) are left out.
    A symbolic link in any component of a pattern's path, from the root down, is refused before anything is read (review
    A-2, C59): os.walk would follow a linked starting folder, and the file system resolves a linked parent of an exact path."""
    out = set()
    for pat in ship["include"]:
        link = linked_component(root, pat[:-3] if pat.endswith("/**") else pat)
        if link is not None:
            raise Unreadable("%s is a symbolic link: the ship tree is read from real folders and files only (pattern %s)"
                             % (link, pat))
        if pat.endswith("/**"):
            base = os.path.join(root, pat[:-3])
            for dp, dn, fn in os.walk(base):
                dn[:] = sorted(d for d in dn if d not in CACHE_DIRS)
                links = [d for d in dn if os.path.islink(os.path.join(dp, d))]
                for name in sorted(fn) + links:
                    if not any(fnmatch.fnmatch(name, pat) for pat in CACHE_FILES):
                        out.add(os.path.relpath(os.path.join(dp, name), root).replace(os.sep, "/"))
        elif os.path.lexists(os.path.join(root, pat)):
            out.add(pat)
    return sorted(out)


def git_mode(path):
    return "100755" if os.stat(path).st_mode & stat.S_IXUSR else "100644"


def rewrite(text, shipped, base):
    """Relative links to a path that does not ship point at that file on the main branch instead."""
    dirs = set()
    for p in shipped:
        parts = p.split("/")
        dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))

    def sub(m):
        target = m.group(2)
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith(("#", "/")):
            return m.group(0)
        path, _, anchor = target.partition("#")
        path, _, query = path.partition("?")
        norm = posixpath.normpath(path)
        if norm in shipped or norm in dirs or norm.startswith("../"):
            return m.group(0)
        return m.group(1) + base + norm + ("?" + query if query else "") + ("#" + anchor if anchor else "") + m.group(3)
    return LINK_RX.sub(sub, text)


def content(root, rel, ship, shipped):
    """The bytes a path has in the tree: the file's own bytes, or for a file under rewrite_links the rewritten text."""
    path = os.path.join(root, rel)
    if os.path.islink(path):
        raise Unreadable("%s is a symbolic link: the ship tree holds files only" % rel)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise Unreadable("cannot read %s: %s" % (rel, exc.strerror or exc))
    if rel in ship["rewrite_links"].get("files", []):
        data = rewrite(data.decode("utf-8"), set(shipped), ship["rewrite_links"].get("base", "")).encode("utf-8")
    return data


def build(root, out, ship):
    """Write the tree into `out` (created; must be empty). Returns the manifest rows: [(path, mode, sha256, size)]."""
    if os.path.exists(out) and os.listdir(out):
        raise Unreadable("%s is not empty" % out)
    paths = walk_selected(root, ship)                    # every source is checked before the first write
    os.makedirs(out, exist_ok=True)
    rows = []
    for rel in paths:
        data = content(root, rel, ship, paths)
        mode = git_mode(os.path.join(root, rel))
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(data)
        os.chmod(dst, 0o755 if mode == "100755" else 0o644)
        rows.append((rel, mode, hashlib.sha256(data).hexdigest(), len(data)))
    return rows


def manifest_of(tree):
    """The manifest rows of a built tree, read back from disk."""
    rows = []
    for dp, dn, fn in os.walk(tree):
        dn.sort()
        for name in sorted(fn):
            p = os.path.join(dp, name)
            with open(p, "rb") as fh:
                data = fh.read()
            rows.append((os.path.relpath(p, tree).replace(os.sep, "/"), git_mode(p), hashlib.sha256(data).hexdigest(), len(data)))
    return sorted(rows)


def tracked(root):
    """{path: Git mode} of the index (git ls-files -s -z)."""
    try:
        r = subprocess.run(["git", "-c", "safe.directory=*", "-C", root, "ls-files", "-s", "-z"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise Unreadable("cannot run git: %s" % exc)
    if r.returncode != 0:
        raise Unreadable("git ls-files failed (is %s a Git work tree?): %s" % (root, r.stderr.decode("utf-8", "replace").strip()))
    out = {}
    for entry in r.stdout.split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            out[path.decode("utf-8", "surrogateescape")] = meta.split()[0].decode("ascii")
    return out


def manifest_refs(value, key=None):
    """(key, path) of the relative paths a manifest names, under the keys of PATH_KEYS (a string, a list of strings, or
    {"path": ...})."""
    out = []
    if isinstance(value, dict):
        for k, v in value.items():
            if key == "source" and k == "source":
                continue                                     # {"source": "local", "path": "./"}: the inner `source` is a kind
            out += manifest_refs(v, k)
    elif isinstance(value, list):
        for v in value:
            out += manifest_refs(v, key)
    elif isinstance(value, str) and key in PATH_KEYS and (key in LOCAL_ONLY or not URL_RX.match(value)):
        out.append((key, value))
    return out


def manifest_paths(value, key=None):
    """The relative paths a manifest names (manifest_refs without the keys)."""
    return [path for _key, path in manifest_refs(value, key)]


def ref_problem(tree, key, ref):
    """Why a path that a manifest names under `key` cannot be installed from the tree, or None."""
    norm = posixpath.normpath(ref)
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", ref):
        return "names %s, a URL or a drive path where a file or folder of the tree belongs" % ref
    if ref.startswith(("/", "\\")) or norm == ".." or norm.startswith("../") or ":" in norm.split("/")[0]:
        return "names %s, which leaves the tree" % ref
    real_tree = os.path.realpath(tree)
    target = os.path.realpath(os.path.join(tree, norm))
    if target != real_tree and not target.startswith(real_tree + os.sep):
        return "names %s, which leaves the tree" % ref
    if not os.path.exists(target):
        return "names %s, which the tree lacks" % ref
    want = "folder" if key in FOLDER_KEYS else "file"
    if (want == "folder") != os.path.isdir(target):
        return "names %s under %s, which is not a %s in the tree" % (ref, key, want)
    return None


def version_source(root):
    try:
        with open(os.path.join(root, "VERSION"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError as exc:
        raise Unreadable("cannot read the version source VERSION: %s" % (exc.strerror or exc))


def check(root, ship, tree, rows):
    """The problems of a built tree (an empty list when it may ship)."""
    problems = []
    index = tracked(root)
    want_paths = sorted(p for p in index if selected(p, ship["include"]))
    built = {r[0]: r for r in rows}
    for p in sorted(set(built) - set(want_paths)):
        problems.append("%s: in the tree but not tracked by Git" % p)
    for p in sorted(set(want_paths) - set(built)):
        problems.append("%s: tracked and selected, but not in the tree" % p)
    for p in sorted(set(want_paths) & set(built)):
        if index[p] not in ("100644", "100755"):
            problems.append("%s: Git mode %s (the ship tree holds regular files only)" % (p, index[p]))
            continue
        if built[p][1] != index[p]:
            problems.append("%s: mode %s in the tree, %s in Git" % (p, built[p][1], index[p]))
        try:
            want = hashlib.sha256(content(root, p, ship, want_paths)).hexdigest()
        except Unreadable as exc:
            problems.append(str(exc))
            continue
        if built[p][2] != want:
            problems.append("%s: the bytes in the tree differ from the selected file" % p)
    for p in sorted(index):
        if p.startswith("skills/") and not selected(p, ship["include"]):
            problems.append("%s: tracked under skills/ but in no pattern of %s" % (p, SHIP))
    for dp, dn, fn in os.walk(tree):
        for d in sorted(dn):
            if d in ship["forbidden_folders"]:
                problems.append("%s: a folder named %s may not ship" % (os.path.relpath(os.path.join(dp, d), tree).replace(os.sep, "/"), d))
        for f in sorted(fn):
            if any(fnmatch.fnmatch(f, pat) for pat in ship["forbidden_files"]):
                problems.append("%s: a test file may not ship" % os.path.relpath(os.path.join(dp, f), tree).replace(os.sep, "/"))
    version = version_source(root)
    manifests = sorted(set(check_manifests.VERSION_FILES + check_manifests.MARKETPLACES))
    for rel in sorted(set(REQUIRED) | {m for m in manifests if m in index}):
        if rel not in built:
            problems.append("%s: every install needs it (a %s), but the tree lacks it" % (
                rel, "host manifest the repository tracks" if rel in manifests else "mandatory top-level file"))
    for rel in manifests:
        path = os.path.join(tree, rel)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            problems.append("%s: cannot read the manifest: %s" % (rel, exc))
            continue
        if rel in check_manifests.VERSION_FILES and data.get("version") != version:
            problems.append("%s: version %r, but the version source says %r" % (rel, data.get("version"), version))
        for key, ref in manifest_refs(data):                 # every manifest names paths from the root of the tree
            why = ref_problem(tree, key, ref)
            if why:
                problems.append("%s: %s" % (rel, why))
    return problems


def print_manifest(rows):
    for path, mode, sha, _size in rows:
        print("%s\t%s\t%s" % (path, mode, sha))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", metavar="DIR", help="write the tree into DIR (created; it must be empty)")
    ap.add_argument("--manifest", action="store_true", help="print the manifest: path, Git mode and SHA-256 per file")
    ap.add_argument("--check", action="store_true", help="build into a temp folder and check the tree (exit 1 on a problem)")
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    a = ap.parse_args(argv)
    if not (a.out or a.manifest or a.check):
        ap.print_usage(sys.stderr)
        print("error: give --out DIR, --manifest or --check", file=sys.stderr)
        return 2
    root = os.path.abspath(a.root)
    tmp = None
    try:
        ship = load_ship(root)
        tree = os.path.abspath(a.out) if a.out else None
        if tree is None:
            tmp = tempfile.mkdtemp(prefix="ship-tree-")
            tree = os.path.join(tmp, "tree")
        rows = build(root, tree, ship)
        if a.manifest:
            print_manifest(rows)
        if a.check:
            if manifest_of(tree) != sorted(rows):
                problems = ["the tree on disk differs from the manifest the build reported"]
            else:
                problems = check(root, ship, tree, rows)
            for p in problems:
                print("FAIL " + p)
            print("ship-tree: %d files, %s bytes%s" % (len(rows), "{:,}".format(sum(r[3] for r in rows)),
                                                       "; %d problem(s)" % len(problems) if problems else ""))
            return 1 if problems else 0
        if a.out:
            print("ship-tree: %d files, %s bytes in %s" % (len(rows), "{:,}".format(sum(r[3] for r in rows)), tree), file=sys.stderr)
        return 0
    except Unreadable as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
