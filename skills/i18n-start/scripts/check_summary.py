#!/usr/bin/env python3
"""Check the one-page localization summary before it goes to its reader. Offline, read-only, standard library only.

  check_summary.py SUMMARY.md [--notes NOTES.md] [--max-words 450]

The summary is what `check_health.py --format md` prints, edited. Words are counted above the marker line
`<!-- tool-accuracy-notes ... -->` (inline `code` counts as one word, so a command does not eat the budget). The tool accuracy
notes belong after the marker or in their own file, never in the page.

Fails (exit 1) when: the page is over --max-words (the target is 350); the state and scopes line, the Do first section, the
concern table with all eight rows C1 to C8 (each once) or the Not verifiable offline section is missing; Do first has more
than five items, or an item whose action (from its first form to its end) is neither a command in backticks exactly as
check_health.py prints it (python3 -B "$I18N_SKILLS"/<skill>/scripts/<script>, the skills folder quoted, each argument
quoted for the shell) nor one approved fixed form matched in full (`not installed: <skill of this set>`, `manual: <a fixed
step>`, `no skill in this set: <a concern's fixed advice>`), or no item and not the line "nothing to fix first"; a
command is on the page but the sentence about I18N_SKILLS is not; the C5 row does not say "repo files"; a TODO is left; a
long token-like string, an absolute path (any first folder, also alone, ~/ or a drive letter) or a URL is present; the
tool accuracy notes sit inside the page; the --notes file is empty. A page whose every item is a fixed form passes: no
command is required. Exit 0 passes, 2 usage error (a fixed sentence, nothing echoed).
"""
import sys
sys.dont_write_bytecode = True
import argparse
import os
import re

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import routes  # noqa: E402

MARKER_RX = re.compile(r"<!--\s*tool-accuracy-notes")
TOKEN_RX = re.compile(r"(?<![\w-])[A-Za-z0-9_+=]{32,}(?![\w-])|\d{6,}-[0-9a-f]{40,}")
# an absolute path whatever its first folder, also a single one (/workspace), ~/ or a drive letter (the skills folder of a
# command, "$I18N_SKILLS"/, is not one)
ABS_PATH_RX = re.compile(r"(?:^|[\s(`'\"=:,;\[])(?:/[^\s/`'\"()|<>]+(?:/|(?=[\s.,;:!?)`'\"\]]|$))|~/|[A-Za-z]:[\\/])", re.M)
# The approved fixed forms of a Do first item, matched in full: each manual step check_health.py prints, the advice of each
# concern no skill owns, the skills of this set, and the command form of each sibling's script
FIXED_MANUAL = set(routes.MANUAL.values()) | {"%s; %s" % (routes.LINT_UPDATE, routes.MANUAL["i18n-lint-catalogs"]),
                                              routes.SUBFOLDER_STEP, routes.REPAIR_STEP}
FIXED_ADVICE = {c["advice"].rstrip(".") for c in routes.CONCERNS if c.get("advice")}
# A command exactly as check_health.py prints it: the skills folder quoted ("$I18N_SKILLS"/, a path with a space stays one word),
# then each argument as shlex.quote prints it (a safe bare word, or single-quoted pieces): no expansion, no shell operator
ARG = r"(?:[\w@%+=:,./-]|'[^']*'|\"'\")+"
COMMAND_RX = re.compile(r'python3 -B "\$I18N_SKILLS"/(i18n-[a-z-]+)/scripts/([\w.-]+)((?: +%s)*)' % ARG)
FORM_START_RX = re.compile(r"`|\bmanual: |\bnot installed: |\bno skill in this set\b")
URL_RX = re.compile(r"(?i)\b(?:https?|ftp|file)://|\bwww\.[a-z0-9-]+\.")


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write("check_summary.py: bad option (see --help)\n")
        sys.exit(2)


def split(text):
    m = MARKER_RX.search(text)
    return (text[:m.start()], text[m.start():]) if m else (text, "")


def count_words(body):
    return len(re.sub(r"`[^`\n]*`", "CMD", body).replace("|", " ").split())


def section(body, title):
    m = re.search(r"(?ims)^#+\s*%s\b.*?(?=^#+\s|\Z)" % re.escape(title), body)
    return m.group(0) if m else None


def check_do_first(body, errs):
    sec = section(body, "do first")
    if sec is None:
        errs.append("no 'Do first' section")
        return
    items = re.findall(r"(?m)^\s*\d+\.\s+(.*)$", sec)
    if not items and "nothing to fix first" not in sec.lower():
        errs.append("'Do first' has no item and not the line 'nothing to fix first'")
    if len(items) > 5:
        errs.append("'Do first' has %d items; at most 5" % len(items))
    for i, it in enumerate(items, 1):
        why = item_problem(it)
        if why:
            errs.append("Do first item %d %s" % (i, why))
    if "`" in sec and "I18N_SKILLS" not in re.sub(r"`[^`\n]*`", "", sec):
        errs.append("a command is on the page but not the sentence about I18N_SKILLS (run from the repository root ...)")


def command_ok(cmd):
    """One sibling script run exactly the way check_health.py prints it (COMMAND_RX), the script being that skill's own."""
    m = COMMAND_RX.fullmatch(cmd)
    return bool(m) and routes.SCRIPTS.get(m.group(1)) == m.group(2)


def item_problem(it):
    """None when a Do first item ends in one complete action: a command of the set's own form in backticks or one approved
    fixed form, matched in full from where it starts to the end of the item (a final period allowed); else what is wrong."""
    m = FORM_START_RX.search(it)
    if not m:
        return ("is free text: give a command in backticks or a fixed form (not installed: <skill>, manual: ..., no skill in "
                "this set ...)")
    action = it[m.start():].strip()
    action = action[:-1] if action.endswith(".") else action
    if action.startswith("`"):
        ok = len(action) > 1 and action.endswith("`") and "`" not in action[1:-1] and command_ok(action[1:-1])
        return None if ok else ("has a command that is not exactly the set's own form (python3 -B \"$I18N_SKILLS\"/<skill>/scripts/"
                                "<script> and quoted arguments), or text after it")
    if action.startswith("manual: "):
        return None if action[len("manual: "):].strip() in FIXED_MANUAL else (
            "has a manual step that is not one of the fixed steps check_health.py prints, or text after it")
    if action.startswith("not installed: "):
        return None if action[len("not installed: "):].strip() in routes.SCRIPTS else (
            "names a skill that is not in this set, or adds text after `not installed: <skill>`")
    rest = action[len("no skill in this set"):].strip()
    if rest and not (rest.startswith(":") and rest[1:].strip().rstrip(".") in FIXED_ADVICE):
        return "gives advice that is not the fixed advice of a concern no skill owns"
    return None


def check(text, notes_text=None, max_words=450):
    """-> (errors, warnings, words)"""
    body, _notes = split(text)
    errs, warns = [], []
    words = count_words(body)
    if words > max_words:
        errs.append("the page is %d words; the limit is %d (target 350): cut prose, keep the table to numbers" % (words, max_words))
    elif words > 350:
        warns.append("the page is %d words; the target is 350" % words)
    if not re.search(r"(?im)^\**\s*state and scopes\b", body):
        errs.append("no 'State and scopes' line")
    check_do_first(body, errs)
    rows = [l for l in body.splitlines() if re.match(r"^\|\s*C[1-8]\b", l)]
    ids = [re.match(r"^\|\s*(C[1-8])\b", l).group(1) for l in rows]
    if sorted(ids) != ["C%d" % i for i in range(1, 9)]:
        errs.append("the concern table needs the eight rows C1 to C8, each once (found: %s)" % (", ".join(ids) or "none"))
    c5 = [l for l in rows if re.match(r"^\|\s*C5\b", l)]
    if c5 and not re.search(r"repo files", c5[0], re.I):
        errs.append("the C5 row must say its notes are counted in repo files")
    if not re.search(r"(?im)^#+\s*not verifiable", body):
        errs.append("no 'Not verifiable offline' section")
    if re.search(r"\bTODO\b|\bTBD\b|<[^>\n]*(?:fill|edit|todo)[^>\n]*>", body, re.I):
        errs.append("a TODO or placeholder is left on the page")
    for rx, what in ((TOKEN_RX, "a long token-like string"), (ABS_PATH_RX, "an absolute path"), (URL_RX, "a URL")):
        if rx.search(text.replace('"$I18N_SKILLS"/', "skills/") if rx is ABS_PATH_RX else text):
            errs.append("%s is present: the page holds counts, states and repository-relative paths only" % what)
    if re.search(r"(?im)^#+\s*tool accuracy", body):
        errs.append("the tool accuracy notes are inside the page: put them after the marker line or in their own file")
    if notes_text is not None and not notes_text.strip():
        errs.append("the tool accuracy notes file is empty")
    return errs, warns, words


def main(argv=None):
    ap = QuietParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("summary")
    ap.add_argument("--notes", help="the separate tool accuracy notes file (checked to be non-empty)")
    ap.add_argument("--max-words", type=int, default=450)
    a = ap.parse_args(argv)
    try:
        with open(a.summary, encoding="utf-8") as fh:
            text = fh.read()
        notes = None
        if a.notes:
            with open(a.notes, encoding="utf-8") as fh:
                notes = fh.read()
    except (OSError, UnicodeDecodeError):
        sys.stderr.write("check_summary.py: unreadable\n")
        return 2
    errs, warns, words = check(text, notes, a.max_words)
    for w in warns:
        sys.stderr.write("warning: %s\n" % w)
    for e in errs:
        print("FAIL: " + e)
    if not errs:
        print("ok: %d words, the required elements are present" % words)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
