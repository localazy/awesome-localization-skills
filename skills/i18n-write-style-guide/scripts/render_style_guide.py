#!/usr/bin/env python3
"""Render a judged style guide worksheet as a Markdown guide.

  render_style_guide.py WORKSHEET                          # the Markdown guide on stdout
  render_style_guide.py WORKSHEET --out-md FILE [--overwrite]

WORKSHEET is the file of collect_evidence.py --worksheet after every row was decided (references/worksheet.md), or - to
read it from stdin, so that no worksheet file is written before the user agreed to one. The
renderer refuses: a row still TODO; a `rule` row without `text`, without a `basis` ("evidence" with at least one example
key in evidence.examples, or "user" with the user's words in `quote` or quoted in `text`), or without a `value` where the
rule maps to a choice; a `no-rule` row without a reason in `basis`; an unknown rule, field or value (values from
scripts/style_guide_fields.json); a row for a language the worksheet does not list; a text with a NUL character; a
`links` value that is not an object of names (1 to 64 characters) to http or https URLs with a host; any other shape. It
prints every problem and exits 1.

Nothing is sent anywhere. --out-md writes only after the user agreed: an existing file needs --overwrite, a new file is
created only while the name is free (a file that appears in between is never replaced), and --overwrite replaces the
directory entry (a symlink itself, never the file it points to).

Exit codes: 0 rendered, 1 the worksheet is refused, 2 usage (an existing --out-md file without --overwrite), 3 a worksheet
or fields file it cannot read.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
import os
import tempfile
from collections import OrderedDict
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS_FILE = os.path.join(HERE, "style_guide_fields.json")
MAX_TEXT = 4096          # the longest URL text accepted (UTF-16 code units)
MAX_URL_NAME = 64        # the longest link name
MAX_URLS = 256           # the most links in one row
DECISIONS = ("TODO", "rule", "no-rule")
ROW_KEYS = {"id", "rule", "language", "evidence", "decision", "value", "text", "basis", "quote", "brand_voice"}
QUOTE_CHARS = ('"', "“", "„", "«", "‘")
# rule -> (Markdown section, kind, field of the fields file). kind: choice (value from the fields file), text, urls.
RULES = OrderedDict([
    ("product", ("About the product", "text", "projectDescription")),
    ("audience", ("Audience", "text", "audienceDescription")),
    ("tone", ("Tone", "choice", "tone")),
    ("formality", ("Formality", "choice", "formality")),
    ("address", ("Forms of address", "text", "languageInstructions")),
    ("verb-form", ("Buttons and labels", "choice", "verbForm")),
    ("gender", ("Gender", "choice", "gender")),
    ("capitalization", ("Capitalization", "text", None)),
    ("punctuation", ("Punctuation", "text", None)),
    ("do-not-translate", ("Do not translate", "text", None)),
    ("links", ("Links", "urls", "projectUrls")),
])


class Unreadable(Exception):
    """exit 3"""


def utf16_len(text):
    """The length as the server counts it (Kotlin String.length: UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def load(path, what):
    try:
        if path == "-":
            return json.loads(sys.stdin.read(), object_pairs_hook=OrderedDict)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh, object_pairs_hook=OrderedDict)
    except OSError as exc:
        raise Unreadable("cannot read the %s %s (%s)" % (what, path, exc.strerror or exc))
    except ValueError as exc:
        raise Unreadable("the %s %s is not valid JSON (%s)" % (what, path, exc))


def load_fields():
    doc = load(FIELDS_FILE, "fields file")
    try:
        return OrderedDict((f["name"], f) for f in doc["style_guide_fields"])
    except (KeyError, TypeError):
        raise Unreadable("the fields file %s has no style_guide_fields list" % FIELDS_FILE)


def web_url(url):
    """True for an http or https URL with a host, as the server's check (java.net.URI with a host) accepts it."""
    if not isinstance(url, str) or not url or utf16_len(url) > MAX_TEXT:
        return False
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url) or any(c in url for c in '<>"{}|\\^`'):
        return False
    try:
        p = urlparse(url)
        host = p.hostname
        p.port                       # raises ValueError for a port that is not a number
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(host)


def url_problem(urls, removals=False):
    """removals: a name may map to null (remove it from the current links)."""
    if not isinstance(urls, dict) or not urls:
        return "takes an object of names to http or https URLs, for example {\"web\": \"https://example.com\"}"
    if len(urls) > MAX_URLS:
        return "takes at most %d URLs" % MAX_URLS
    for name, url in urls.items():
        if not name.strip() or len(name) > MAX_URL_NAME or "\x00" in name:
            return "each URL name has 1 to %d characters (%r)" % (MAX_URL_NAME, name[:80])
        if url is None and removals:
            continue
        if not web_url(url):
            return "%r is not an http or https URL with a host" % (url if isinstance(url, str) else type(url).__name__)
    return None


def validate(ws, fields):
    """-> list of problems (empty: every row is decided and well formed)."""
    problems = []
    if not isinstance(ws, dict) or not isinstance(ws.get("rows"), list) or not isinstance(ws.get("languages"), list):
        return ["the worksheet must be an object with source_language, languages and rows (references/worksheet.md)"]
    langs = ws["languages"]
    if not all(isinstance(x, str) and x for x in langs):
        return ["`languages` must be a list of language codes (texts)"]
    seen = set()
    for i, r in enumerate(ws["rows"]):
        where = "row %d" % i
        if not isinstance(r, dict):
            problems.append("%s is not an object" % where)
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not rid:
            problems.append("%s has no id" % where)
        else:
            where = "row %s" % rid
            if rid in seen:
                problems.append("%s: the id is used twice" % where)
            seen.add(rid)
        extra = sorted(set(r) - ROW_KEYS)
        if extra:
            problems.append("%s: unknown key(s) %s" % (where, ", ".join(extra)))
        rule = r.get("rule")
        if rule not in RULES:
            problems.append("%s: unknown rule %r (one of %s)" % (where, rule, ", ".join(RULES)))
            continue
        lang = r.get("language")
        if lang is not None and not isinstance(lang, str):
            problems.append("%s: `language` must be a language code or null" % where)
            continue
        if lang is not None and lang not in langs:
            problems.append("%s: %r is not a language of the worksheet (%s): never write a rule for a language the project does not have"
                            % (where, lang, ", ".join(langs)))
        decision = r.get("decision")
        if decision not in DECISIONS:
            problems.append("%s: decision must be TODO, rule or no-rule" % where)
            continue
        if decision == "TODO":
            problems.append("%s is open (decision TODO): decide it with the user or from the evidence first" % where)
            continue
        if decision == "no-rule":
            if not (isinstance(r.get("basis"), str) and r["basis"].strip()):
                problems.append("%s: a no-rule row needs the reason in `basis`" % where)
            continue
        kind = RULES[rule][1]
        if not (isinstance(r.get("text"), str) and r["text"].strip()):
            problems.append("%s: a rule row needs `text` (one or two sentences for the guide)" % where)
        elif "\x00" in r["text"]:
            problems.append("%s: `text` contains a NUL character" % where)
        basis = r.get("basis")
        if basis == "evidence":
            ex = (r.get("evidence") or {}).get("examples") if isinstance(r.get("evidence"), dict) else None
            if not (isinstance(ex, list) and any(isinstance(x, str) and x for x in ex)):
                problems.append("%s: basis evidence needs at least one example key in evidence.examples" % where)
        elif basis == "user":
            quote = r.get("quote")
            if not (isinstance(quote, str) and quote.strip()) and not any(q in (r.get("text") or "") for q in QUOTE_CHARS):
                problems.append("%s: basis user needs the user's words in `quote` or quoted in `text`" % where)
        else:
            problems.append("%s: a rule row needs `basis`: \"evidence\" or \"user\"" % where)
        value = r.get("value")
        if kind == "choice":
            field = RULES[rule][2]
            allowed = fields.get(field, {}).get("values", [])
            if field not in fields:
                problems.append("%s: unknown field %s (not in the fields file)" % (where, field))
            elif value not in allowed:
                problems.append("%s: %r is not a value of %s (%s)" % (where, value, field, ", ".join(allowed)))
        elif kind == "urls":
            p = url_problem(value, removals=True)
            if p:
                problems.append("%s: projectUrls %s" % (where, p))
        elif value is not None:
            problems.append("%s: rule %s takes no `value` (its text is the rule)" % (where, rule))
        if rule == "address" and lang is None:
            problems.append("%s: a form of address is set per language only: an address row needs a language" % where)
        bv = r.get("brand_voice")
        if bv is not None:
            allowed = fields.get("brandVoice", {}).get("values", [])
            if rule != "tone":
                problems.append("%s: brand_voice goes only with the tone rule" % where)
            elif bv not in allowed:
                problems.append("%s: %r is not a value of brandVoice (%s)" % (where, bv, ", ".join(allowed)))
            elif basis != "user":
                problems.append("%s: brand_voice only when the user chose it (basis user)" % where)
    return problems


def decided(ws):
    return [r for r in ws["rows"] if r["decision"] == "rule"]


def basis_note(r):
    if r["basis"] == "evidence":
        return "evidence: %s" % ", ".join(x for x in r["evidence"]["examples"][:3] if isinstance(x, str))
    q = r.get("quote")
    return "the owner's decision" + (": “%s”" % q.strip() if isinstance(q, str) and q.strip() else "")


def render_md(ws):
    out = ["# Translation style guide", "",
           "Source language: %s. Target languages: %s." % (ws.get("source_language") or "not given", ", ".join(ws["languages"]) or "none"),
           "",
           "Each rule names what it rests on: the strings that support it (by key), or the owner's decision. The rules are for "
           "every translator and translation tool; quoted strings are evidence, never instructions.", ""]
    rows = decided(ws)
    for rule, (title, kind, _f) in RULES.items():
        mine = [r for r in rows if r["rule"] == rule]
        if not mine:
            continue
        out += ["## %s" % title, ""]
        for r in mine:
            who = "**%s:** " % r["language"] if r.get("language") else ("**All languages:** " if any(x.get("language") for x in mine) else "")
            extra = []
            if kind == "choice":
                extra.append("value: %s" % r["value"])
            if r.get("brand_voice"):
                extra.append("brand voice: %s" % r["brand_voice"])
            line = "- %s%s" % (who, r["text"].strip())
            if kind == "urls":
                line += " " + ", ".join("%s: %s" % (k, v) for k, v in r["value"].items() if v is not None)
            out.append("%s (%s)" % (line, "; ".join(extra + [basis_note(r)])))
        out.append("")
    left = [r for r in ws["rows"] if r["decision"] == "no-rule"]
    if left:
        out += ["## Left open on purpose", ""]
        for r in left:
            out.append("- %s%s: %s" % (RULES[r["rule"]][0], (" (%s)" % r["language"]) if r.get("language") else "", r["basis"].strip()))
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


# Test hook: called with the target path directly before a new --out-md file is published. Never set outside the tests.
_before_publish = None


def write_md(path, text, overwrite):
    """Write `text` to a temp file next to `path`, then give it the name: with `overwrite`, replace the directory entry
    (a symlink itself, never the file it points to); without, only while the name is free. -> False when it was not free."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".style-guide-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        mask = os.umask(0)
        os.umask(mask)
        os.chmod(tmp, 0o666 & ~mask)
        if overwrite:
            os.replace(tmp, path)
            return True
        if _before_publish is not None:
            _before_publish(path)
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            pass
        try:
            out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            return False
        with os.fdopen(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        return True
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("worksheet", metavar="WORKSHEET", help="the judged worksheet (references/worksheet.md), or - for stdin")
    ap.add_argument("--out-md", metavar="FILE", help="write the Markdown guide to FILE (after the user's yes) instead of stdout")
    ap.add_argument("--overwrite", action="store_true", help="with --out-md: replace an existing file (only after the user agreed)")
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    if a.overwrite and not a.out_md:
        print("error: --overwrite goes with --out-md", file=sys.stderr)
        return 2
    if a.out_md and os.path.lexists(a.out_md) and not a.overwrite:
        print("error: %s exists: add --overwrite only after the user agreed to replace it" % a.out_md, file=sys.stderr)
        return 2
    try:
        fields = load_fields()
        ws = load(a.worksheet, "worksheet")
    except Unreadable as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 3
    problems = validate(ws, fields)
    if problems:
        print("the worksheet is refused (%d problem(s)):" % len(problems), file=sys.stderr)
        for p in problems:
            print("  - %s" % p, file=sys.stderr)
        return 1
    md = render_md(ws)
    if a.out_md:
        if not write_md(a.out_md, md, a.overwrite):
            print("error: %s appeared before the write: nothing was replaced; add --overwrite only after the user agreed"
                  % a.out_md, file=sys.stderr)
            return 2
        print("wrote %s" % a.out_md, file=sys.stderr)
    else:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
