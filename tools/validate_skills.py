#!/usr/bin/env python3
"""Validate every skills/<name>/SKILL.md.

Checks:
  - SKILL.md exists and starts with YAML frontmatter
  - frontmatter `name` matches the directory name and is lowercase-hyphen, <= 64 chars
  - `description` is present, non-empty and <= 1024 characters
  - files referenced from SKILL.md and references/*.md exist (references/, scripts/,
    assets/, tests/ paths and relative markdown links)
Warnings (do not fail): SKILL.md longer than 500 lines.

Exit codes: 0 valid, 1 problems found, 2 usage error.
"""
import argparse
import os
import re
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import skillmd  # noqa: E402  (the one frontmatter parser)

NAME_RX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
REF_RX = re.compile(r"(?<![\w/.-])((?:references|scripts|assets|tests)/[\w./-]*\w)")
LINK_RX = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def parse_frontmatter(text):
    """(data, None), or (None, "no frontmatter") / (None, "frontmatter not closed"); tools/skillmd.py reads it (key: value,
    quoted values, > and | blocks)."""
    data, _body, error = skillmd.load(text)
    return (None, error) if error else (data, None)


def referenced_paths(text):
    refs = set()
    for m in REF_RX.finditer(text):
        p = m.group(1)
        if any(c in p for c in "<>*{}$"):
            continue
        refs.add(p)
    for m in LINK_RX.finditer(text):
        p = m.group(1)
        if re.match(r"^[a-z]+:", p) or p.startswith("/"):
            continue
        refs.add(p)
    return refs


def validate_skill(skill_dir):
    errors, warnings = [], []
    name = os.path.basename(os.path.normpath(skill_dir))
    md = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(md):
        return ["SKILL.md missing"], warnings
    with open(md, encoding="utf-8") as fh:
        text = fh.read()
    fm, err = parse_frontmatter(text)
    if err:
        return [err], warnings
    if fm.get("name") != name:
        errors.append("frontmatter name %r does not match directory %r" % (fm.get("name"), name))
    elif not NAME_RX.match(name) or len(name) > 64:
        errors.append("name %r is not lowercase-hyphen or exceeds 64 chars" % name)
    desc = fm.get("description", "")
    if not desc.strip():
        errors.append("description missing or empty")
    elif len(desc) > 1024:
        errors.append("description is %d chars (max 1024)" % len(desc))
    if text.count("\n") > 500:
        warnings.append("SKILL.md has %d lines (aim for under 500)" % text.count("\n"))

    docs = [md]
    ref_dir = os.path.join(skill_dir, "references")
    if os.path.isdir(ref_dir):
        for dirpath, _d, files in os.walk(ref_dir):
            docs += [os.path.join(dirpath, f) for f in sorted(files) if f.endswith(".md")]
    for doc in docs:
        with open(doc, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
        base = os.path.dirname(doc)
        for ref in sorted(referenced_paths(body)):
            candidates = [os.path.join(skill_dir, ref), os.path.join(base, ref)]
            if not any(os.path.exists(c) for c in candidates):
                errors.append("%s references missing file %s" % (os.path.relpath(doc, skill_dir), ref))
    return errors, warnings


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.join(here, ".."), help="repo root (default: parent of tools/)")
    ap.add_argument("--skill", action="append", help="validate only this skill name (repeatable)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    skills = os.path.join(args.root, "skills")
    if not os.path.isdir(skills):
        print("no skills/ directory under %s" % args.root, file=sys.stderr)
        return 2
    names = sorted(d for d in os.listdir(skills) if os.path.isdir(os.path.join(skills, d)))
    if args.skill:
        missing = [s for s in args.skill if s not in names]
        if missing:
            print("unknown skill(s): %s" % ", ".join(missing), file=sys.stderr)
            return 2
        names = [n for n in names if n in args.skill]
    bad = 0
    for n in names:
        errors, warnings = validate_skill(os.path.join(skills, n))
        status = "FAIL" if errors else "ok"
        print("%-4s %s" % (status, n))
        for e in errors:
            print("       error: " + e)
        for w in warnings:
            print("       warn:  " + w)
        bad += bool(errors)
    print("validate_skills: %d skill(s), %d with errors" % (len(names), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
