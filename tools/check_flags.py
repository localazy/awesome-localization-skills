#!/usr/bin/env python3
"""Fail if a SKILL.md or reference under skills/ cites a Localazy CLI flag that is not verified.

Verified spellings: `-s`, `--project <id>` plus the flags the Localazy docs list (see VERIFIED_FLAGS below for the URLs).
`--help` / `-h` point users at the CLI's own help.
Anything else is unverified: never invent a CLI flag.

What is checked, in every *.md under skills/ (the tests live outside it, in tests/):
  1. On any line (or backslash-continued command) that contains a lowercase
     `localazy <word>` command, every flag in that command segment must be on
     the verified list. The segment ends at a pipe, `&&`, `;`, `#` or a backtick.
  2. Anywhere in the text, a flag that spells one of the unverified upload
     session option names (for example `--force-current`, `--importAsNew`) is
     rejected, because those CLI spellings are unverified.
A line containing `check-flags: ignore` is skipped.

Exit codes: 0 clean, 1 violations, 2 usage error.
"""
import argparse
import os
import re
import sys
sys.dont_write_bytecode = True

# Verified in the repos: -s, --project. Documented (read 2026-11-29, summarising fetcher, not run):
#   https://localazy.com/docs/cli/command-line-options
#     common: -c -k -r -w -d --no-colors -h (and --proxy, not supported by the npm build:
#             https://localazy.com/docs/cli/installation)
#     upload: -s -q -f -v --project --failOnMissingGroups -p --async --branch
#     download: -t -s -q -f --failOnMissingGroups -p --branch
#     list/languages/cdn: -t, --csv, --branch; file rename: -p -f
#   https://localazy.com/docs/cli/branching: --no-fail-on-conflicts --no-fail-on-failures
#   https://localazy.com/docs/cli/release-tags (tag merge): --mode --key --file --languages
#     --add-keys --remove-keys --rename-keys --different-sources --update-meta
#   https://localazy.com/docs/cli/batch-operations: --lang --engine
#   https://localazy.com/docs/cli/ai-translations (translate): --from --to --text -t --input --key --compact
#   Verified in the CLI source and by runs of @localazy/cli 2.0.12 (2026-11-29): long aliases --force (-f), --param (-p), --working-dir (-d),
#   --app-version (-v), --tag (-t), --config (-c), --read-key (-r), --write-key (-w), the short -b
#   (--branch) and the upload option --disable-content-length.
#   Verified in the CLI source (the `localazy batch` command): batch translate --lang --engine --approve --source-changed --waiting-for-review
#   --hidden --source-lang --phrases; batch tm --approve --source-projects --all-sources --external-only
#   --waiting-for-review --hidden --phrases; batch approve --type --process-approved --phrases.
# Config-file option names (deprecate, forceCurrent, ...) are NOT flags: see UNVERIFIED_OPTION_NAMES.
VERIFIED_FLAGS = {
    "-s", "--project", "--help", "-h", "-a", "--add",
    "-c", "-k", "-r", "-w", "-d", "--no-colors", "--proxy",
    "-q", "-f", "-v", "-p", "-t", "--async", "--branch", "--failOnMissingGroups", "--csv",
    "--no-fail-on-conflicts", "--no-fail-on-failures",
    "--mode", "--key", "--file", "--languages", "--add-keys", "--remove-keys", "--rename-keys",
    "--different-sources", "--update-meta",
    "--lang", "--engine", "--from", "--to", "--text", "--input", "--compact",
    "--force", "--param", "--working-dir", "--app-version", "--tag", "--config", "--read-key",
    "--write-key", "-b", "--disable-content-length", "--sync",
    "--approve", "--source-changed", "--waiting-for-review", "--hidden", "--source-lang", "--phrases",
    "--source-projects", "--all-sources", "--external-only", "--type", "--process-approved",
}

# Backend upload session option names (CLI spellings unverified).
UNVERIFIED_OPTION_NAMES = {
    "deprecatemissing", "deprecatefilesonly", "importasnew", "allowduplicatekeys",
    "filtersource", "forcecurrent", "forcesource", "nosourcechangedlangs",
}

# A line that runs one of OUR helper scripts (python3 scripts/x.py --allow-duplicate-keys) is not a Localazy CLI
# call: rule 2 does not apply there. The config option is spelled allowDuplicateKeys in localazy.json.
SCRIPT_LINE_RX = re.compile(r"\bpython3?\s|\.py\b")

CMD_RX = re.compile(r"(?<![\w./-])localazy\s+[a-z][a-z-]*")
FLAG_RX = re.compile(r"(?<![\w-])(--[A-Za-z][\w-]*|-[A-Za-z])(?![\w-])")
ANY_LONG_FLAG_RX = re.compile(r"(?<![\w-])--([A-Za-z][\w-]*)")
SEGMENT_END_RX = re.compile(r"\||&&|;|#|`|\)")


def logical_lines(text):
    """Yield (line_number, text) joining backslash-continued lines."""
    buf, start = "", 0
    for i, line in enumerate(text.splitlines(), 1):
        if not buf:
            start = i
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        yield start, buf + line
        buf = ""
    if buf:
        yield start, buf


def check_text(text, name="<text>"):
    violations = []
    for lineno, line in logical_lines(text):
        if "check-flags: ignore" in line:
            continue
        for m in CMD_RX.finditer(line):
            rest = line[m.end():]
            end = SEGMENT_END_RX.search(rest)
            segment = rest[:end.start()] if end else rest
            for flag in FLAG_RX.findall(segment):
                if flag not in VERIFIED_FLAGS:
                    violations.append((name, lineno, flag, "not a verified CLI flag"))
        if SCRIPT_LINE_RX.search(line) and not CMD_RX.search(line):
            continue
        for m in ANY_LONG_FLAG_RX.finditer(line):
            norm = m.group(1).replace("-", "").replace("_", "").lower()
            if norm in UNVERIFIED_OPTION_NAMES:
                violations.append((name, lineno, "--" + m.group(1), "not a CLI flag: it is the localazy.json upload option (camelCase, e.g. allowDuplicateKeys)"))
    seen, out = set(), []
    for v in violations:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def iter_markdown(skills_dir):
    for dirpath, dirs, files in os.walk(skills_dir):
        dirs[:] = sorted(d for d in dirs if d not in ("node_modules", ".git"))
        for fn in sorted(files):
            if fn.lower().endswith(".md"):
                yield os.path.join(dirpath, fn)


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.join(here, ".."), help="repo root (default: parent of tools/)")
    ap.add_argument("--list", action="store_true", help="print the verified flag list and exit")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    if args.list:
        print("\n".join(sorted(VERIFIED_FLAGS)))
        return 0
    skills = os.path.join(args.root, "skills")
    if not os.path.isdir(skills):
        print("no skills/ directory under %s" % args.root, file=sys.stderr)
        return 2
    total, files = [], 0
    for path in iter_markdown(skills):
        files += 1
        with open(path, encoding="utf-8", errors="replace") as fh:
            total += check_text(fh.read(), os.path.relpath(path, args.root))
    for name, lineno, flag, why in total:
        print("%s:%d: %s (%s)" % (name, lineno, flag, why))
    print("check_flags: %d file(s), %d violation(s)" % (files, len(total)))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
