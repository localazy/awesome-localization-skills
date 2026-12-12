#!/usr/bin/env python3
"""Keep per-skill copies of shared files byte-identical to shared/.

Skills must be self-contained when installed alone, so each skill that needs a
shared file carries its own copy. Canonical files live in shared/.

  python3 tools/sync_shared.py --check   # exit 1 on drift or missing required copy
  python3 tools/sync_shared.py --write   # create missing, refresh drifted facts copies
  python3 tools/sync_shared.py --write --force --only tokens.py cldr_plurals.py
                                         # restrict to some shared files (others are left untouched)

MIRRORS lists (source, copy) pairs where the source lives inside one skill and another skill carries a byte-identical
copy (checked and written like a data file; skipped with --only). It is empty today; the mechanism stays for the next one.

A copy is "required" when the skill uses it: a script imports tokens / cldr_plurals (the plural data travels with
cldr_plurals.py), and every skill with a scripts/ folder requires references/no-python-fallback.md (ALWAYS_WITH_SCRIPTS).
VENDORED lists explicit skills for a stdlib helper that is not found by its imports (none today). A doc is required when
the SKILL.md names references/<name>. The tests of the skills live outside the skill folders, in tests/<skill>/, with one
test kit in tests/_kit/ (fixture_tree.py among it), so nothing here goes to a test folder.
Existing copies are always checked. Drifted scripts are reported, not
overwritten, unless --force is given (another editor may have changed them).
A copy also carries the executable bit of its source: an equal copy whose bit differs is in state `mode` (`MODE:` in --check),
and --write fixes it without --force, because the content is not touched. Only the executable bits are compared (the owner's,
which Git records) and changed.
Each Python file of shared/ carries the comment line of marker_line() (line 1, or line 2 after a shebang), so a reader of a
copy knows where to edit; a tool test checks it. gitattributes_lines() gives the `linguist-generated` patterns of every copy,
the lines of .gitattributes (a tool test compares them).
Exit codes: 0 in sync, 1 drift/missing/mode, 2 usage error.
"""
import argparse
import os
import re
import stat
import sys
sys.dont_write_bytecode = True

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# shared file -> (subfolder in each skill, kind)
SHARED = {
    "tokens.py": ("scripts", "script"),
    "cldr_plurals.py": ("scripts", "script"),
    # data read by cldr_plurals.py; travels with it
    "localazy_plural_forms.json": ("scripts", "data"),
    # "If Python is unavailable": every skill that ships scripts/ carries it (see ALWAYS_WITH_SCRIPTS)
    "no-python-fallback.md": ("references", "doc"),
}
# Shared files that every skill with a scripts/ folder must carry, whether or not SKILL.md names them.
ALWAYS_WITH_SCRIPTS = ("no-python-fallback.md",)
# Scripts that are copied to an explicit list of skills (not detected from imports).
VENDORED = {}


# Mirrors: (source, copy), paths relative to the repo root. The source lives inside a skill (not in shared/) and one
# other skill carries a byte-identical copy; drift is detected like for shared files.
MIRRORS = ()


MARKER_RX = re.compile(r"^# Canonical file: shared/(?P<name>[A-Za-z0-9_.-]+)\. Copies are written by tools/sync_shared\.py\. "
                       r"Never edit a copy\.$", re.M)


def marker_line(name):
    """The comment line every Python file of shared/ carries (line 1, or line 2 after a shebang)."""
    return "# Canonical file: shared/%s. Copies are written by tools/sync_shared.py. Never edit a copy." % name


def gitattributes_lines():
    """`linguist-generated` patterns for every copy: one per shared file (`*` stands for the skill, and does not cross a `/`),
    one per mirror copy with its full path. Sorted."""
    lines = ["skills/*/%s/%s linguist-generated" % (sub, name) for name, (sub, _kind) in SHARED.items()]
    lines += ["%s linguist-generated" % dst for _src, dst in MIRRORS]
    return sorted(lines)


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def is_exec(path):
    """True when the owner's execute bit is set: the bit Git records (a file with mode 0654 is 100644 in Git)."""
    return bool(os.stat(path).st_mode & 0o100)


def set_exec(path, on):
    """Set or clear the executable bits only: with `on`, execute for the owner and wherever group or others may read (644 ->
    755, 600 -> 700, 654 -> 755); without, every execute bit off. The other permission bits are kept (shutil.copymode would
    copy the whole mode)."""
    mode = stat.S_IMODE(os.stat(path).st_mode)
    os.chmod(path, (mode | 0o100 | ((mode & 0o044) >> 2)) if on else (mode & ~0o111))


def _same_bit(a, b):
    return os.name == "nt" or is_exec(a) == is_exec(b)      # Windows has no executable bit to keep


def required(skill_dir, name):
    sub, kind = SHARED[name]
    if name in ALWAYS_WITH_SCRIPTS:
        return os.path.isdir(os.path.join(skill_dir, "scripts"))
    if name in VENDORED:
        return os.path.basename(os.path.normpath(skill_dir)) in VENDORED[name]
    if kind == "data":
        return required(skill_dir, "cldr_plurals.py")
    if kind == "doc":
        md = os.path.join(skill_dir, "SKILL.md")
        return os.path.isfile(md) and ("%s/%s" % (sub, name)).encode() in read(md)
    mod = name[:-3]
    pat = re.compile(rb"^\s*(import|from)\s+%s\b" % re.escape(mod.encode()), re.M)
    sdir = os.path.join(skill_dir, "scripts")
    if not os.path.isdir(sdir):
        return False
    for f in os.listdir(sdir):
        if f.endswith(".py") and f != name and pat.search(read(os.path.join(sdir, f))):
            return True
    return False


def _state(dest, canon):
    if read(dest) != read(canon):
        return "drift"
    return "ok" if _same_bit(dest, canon) else "mode"


def plan(root, only=None):
    """Return list of (skill, name, dest, state) with state ok|drift|missing|mode (equal bytes, the executable bit differs from
    the source). `only`: restrict to these shared names."""
    out = []
    shared = os.path.join(root, "shared")
    skills = os.path.join(root, "skills")
    for skill in sorted(os.listdir(skills)):
        sd = os.path.join(skills, skill)
        if not os.path.isdir(sd):
            continue
        for name, (sub, _kind) in SHARED.items():
            if only and name not in only:
                continue
            canon = os.path.join(shared, name)
            if not os.path.isfile(canon):
                continue
            dest = os.path.join(sd, sub, name)
            if os.path.isfile(dest):
                state = _state(dest, canon)
            elif required(sd, name):
                state = "missing"
            else:
                continue
            out.append((skill, name, dest, state))
    for src, dst in MIRRORS:
        s_abs, d_abs = os.path.join(root, src), os.path.join(root, dst)
        if only or not os.path.isfile(s_abs):
            continue
        state = "missing" if not os.path.isfile(d_abs) else _state(d_abs, s_abs)
        out.append((dst.split("/")[1], os.path.basename(dst), d_abs, state))
    return out


def _canon(root, name, dest=None):
    for src, dst in MIRRORS:
        if dest is not None and os.path.normpath(dest) == os.path.normpath(os.path.join(root, dst)):
            return os.path.join(root, src)
    return os.path.join(root, "shared", name)


def _is_mirror(root, dest):
    return any(os.path.normpath(dest) == os.path.normpath(os.path.join(root, dst)) for _src, dst in MIRRORS)


def _label(name):
    return SHARED[name][0] if name in SHARED else "(mirror)"


def _kind(name):
    return SHARED[name][1] if name in SHARED else "data"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="report drift; exit 1 if any")
    g.add_argument("--write", action="store_true", help="create missing copies and refresh drifted docs")
    ap.add_argument("--force", action="store_true", help="with --write: also overwrite drifted scripts")
    ap.add_argument("--only", nargs="+", metavar="NAME", choices=sorted(SHARED),
                    help="restrict to these shared files (%s)" % ", ".join(sorted(SHARED)))
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    a = ap.parse_args(argv)
    if not os.path.isdir(os.path.join(a.root, "shared")):
        print("error: no shared/ folder under %s" % a.root, file=sys.stderr)
        return 2
    items = plan(a.root, set(a.only) if a.only else None)
    bad = [i for i in items if i[3] != "ok"]
    if a.check:
        why = {"drift": "(copy differs from shared/)", "missing": "(required copy absent)"}
        for skill, name, dest, state in bad:
            source = "shared/" if name in SHARED and not _is_mirror(a.root, dest) else "its mirror source"
            print("%s: %s/%s/%s %s" % (state.upper(), skill, _label(name), name, why.get(state, "(executable bit differs from %s)" % source)))
        print("sync_shared: %d copies checked, %d out of sync" % (len(items), len(bad)))
        return 1 if bad else 0
    left = 0
    for skill, name, dest, state in bad:
        kind = _kind(name)
        if state == "drift" and kind == "script" and not a.force:
            print("SKIPPED %s/%s: drifted script not overwritten (edited concurrently? use --force)" % (skill, name))
            left += 1
            continue
        canon = _canon(a.root, name, dest)
        if state != "mode":
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(read(canon))
        if os.name != "nt":
            set_exec(dest, is_exec(canon))
        print("%s %s/%s" % ("MODE" if state == "mode" else "WROTE", skill, name))
    print("sync_shared: %d copies, %d written, %d skipped" % (len(items), len(bad) - left, left))
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
