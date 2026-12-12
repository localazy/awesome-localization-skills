#!/usr/bin/env python3
"""Conservative structural lint for ICU MessageFormat strings (stdlib only).

Checks: balanced braces and argument syntax, `other` branch present in plural /
select / selectordinal, valid and unique selectors, apostrophe quoting traps
(unterminated quote, a quote that swallows a placeholder), a hard-coded `1` in a
`one` branch, and (with --lang) every plural category the language requires.
When it cannot parse a message it says so; it never guesses.

Input: --message TEXT (repeatable), a JSON catalog (flat or nested; ARB `@key`
metadata skipped), a .txt file with one message per line, or `-` for stdin lines.

--profile localazy checks plural categories against the forms Localazy itself stores per language
(ru uk pl be: no `other`; cs sk lt fr es it pt ca: no `many`; he: extra `many`; mt: no `two`), softens the
apostrophe findings (Localazy never applies ICU quoting) and adds info findings about what Localazy's
importer does with the string (see `localazy_conversion`). The default profile is plain CLDR/ICU.

Exit codes: 0 clean (nothing at or above --fail-on), 1 findings, 2 usage error,
3 a message uses MessageFormat 2 syntax (not supported) or an input file cannot be read.
"""
import argparse
import bisect
import json
import os
import re
import sys
sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cldr_plurals  # noqa: E402
import tokens  # noqa: E402
import plural_forms  # noqa: E402  (ordinal table)

SEV = {"error": 0, "warning": 1, "info": 2}
CATS = ("zero", "one", "two", "few", "many", "other")
MF2 = re.compile(r"^\s*\.(?:input|local|match)\b|\{\s*\$[A-Za-z_]")


def iter_json(obj, prefix="", path=()):
    for k, v in obj.items():
        if k.startswith("@"):
            continue
        key = prefix + k
        if isinstance(v, dict):
            for item in iter_json(v, key + ".", path + (k,)):
                yield item
        elif isinstance(v, str):
            yield key, v, path + (k,)


_JSON_TOK = re.compile(r'"(?:[^"\\\n]|\\.)*"|[{}\[\]:,]')


class LineIndex:
    """Line of every JSON key path, from one pass over the text (a search per key is quadratic on big files and picks
    the wrong line when a leaf name repeats)."""

    def __init__(self, text):
        self.at = {}
        stack, pending, line, last = [], None, 1, 0
        toks = list(_JSON_TOK.finditer(text))
        for i, m in enumerate(toks):
            t = m.group(0)
            if t[0] == '"':
                nxt = toks[i + 1].group(0) if i + 1 < len(toks) else ""
                if nxt == ":" and (not stack or stack[-1][0] == "o"):
                    line += text.count("\n", last, m.start())
                    last = m.start()
                    pending = t[1:-1]
                    self.at.setdefault(tuple(k for _, k in stack if k is not None) + (pending,), line)
            elif t in "{[":
                stack.append(("o" if t == "{" else "a", pending))
                pending = None
            elif t in "}]":
                if stack:
                    stack.pop()
                pending = None
        # stack entries hold the key that opened each container

    def locate(self, path):
        path = tuple(str(p) for p in path)
        while path:
            hit = self.at.get(path)
            if hit is not None:
                return hit
            path = path[:-1]
        return None


LZ_GET = "authoritative forms per project: GET /projects/{id}/plurals"


def _top_level_plural_spans(text):
    """[(start, end)] of the outermost `{arg, plural, ...}` groups (rough brace scan, quotes ignored)."""
    spans, depth, start = [], 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and re.match(r"\{\s*[^{},]+,\s*plural\s*,", text[start:i + 1]):
                spans.append((start, i + 1))
    return spans


def localazy_conversion(p, text, lang):
    """Info findings: what Localazy's importer does with this string (code reading, not run live).

    Rules: only `plural` is converted; every selector must be one of the language's own Localazy forms
    (`=0 =1 =2` count as zero one two; any other `=N` and `offset:` disqualify); two or more convertible plurals
    keep the whole string verbatim; select and selectordinal are never converted; on import the text around the
    plural is copied into every branch, on export the plural spans the whole sentence.
    """
    out = []
    lz = cldr_plurals.lookup(lang, "localazy") if lang else None
    forms = lz.categories if lz else None
    plurals = [b for b in p.blocks if b.type == "plural"]
    valid = []
    for b in plurals:
        bad_form, bad_exact = [], []
        if b.offset:
            bad_exact.append("offset:%d" % b.offset)
        for sel in b.selectors:
            mapped = {"=0": "zero", "=1": "one", "=2": "two"}.get(sel, sel)
            if re.fullmatch(r"=-?\d+(\.\d+)?", sel) and sel not in ("=0", "=1", "=2"):
                bad_exact.append(sel)
            elif forms is not None and mapped in CATS and mapped not in forms:
                bad_form.append(sel)
        if bad_form or bad_exact:
            why = []
            if bad_form:
                why.append("%s not forms Localazy uses for %s (%s; =0 =1 =2 count as zero one two)"
                           % (bad_form, lang, ", ".join(forms)))
            if bad_exact:
                why.append("%s cannot be converted (only =0, =1, =2 and the language's own forms can)" % bad_exact)
            out.append(("localazy-icu-not-converted", "info",
                        "plural on '%s' stays a plain string in Localazy: %s [code reading: confirm with a throwaway "
                        "upload]; translators then see raw ICU text" % (b.arg, "; ".join(why))))
        else:
            valid.append(b)
    if len(valid) >= 2:
        out.append(("localazy-icu-not-converted", "info",
                    "%d convertible plurals in one string: Localazy keeps the whole string verbatim (only one plural "
                    "per string is converted) [code reading]; split it into one message per plural" % len(valid)))
    elif len(valid) == 1:
        spans = _top_level_plural_spans(text)
        if spans:
            before, after = text[:spans[0][0]].strip(), text[spans[-1][1]:].strip()
            if before or after:
                shown = " and ".join(x for x in ("before: '%s'" % before[:50] if before else "",
                                                 "after: '%s'" % after[:50] if after else "") if x)
                out.append(("localazy-icu-round-trip", "info",
                            "text outside the plural (%s) is copied into every branch on import and the export writes the "
                            "plural around the whole sentence [code reading]; write the plural so it spans the whole "
                            "sentence" % shown))
    if any(b.type in ("select", "selectordinal") for b in p.blocks):
        out.append(("localazy-icu-not-converted", "info",
                    "select and selectordinal are never converted: Localazy keeps them as plain text inside the string "
                    "[code reading]"))
    return out


_RX_QUANT = re.compile(r"(?<=[\\\w\]\)\.\*\+])\{\d+(?:,\d*)?\}")
_ANGULAR_ARG = re.compile(r"\{\$(\w+)\}")
_MUSTACHE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
_HAS_ICU = re.compile(r",\s*(?:plural|select|selectordinal)\s*,")


def _normalise(text):
    """Make constructs that are not ICU arguments harmless before parsing: regex quantifiers (`\\d{1,5}`), Angular
    `{$name}` placeholders, `offset: 1` with a space (FormatJS accepts it), and `{{mustache}}` mixed with ICU
    (the tokenizer would otherwise stop at the mustache and skip the ICU structure)."""
    if _RX_QUANT.search(text):
        text = _RX_QUANT.sub("Q", text)
    if not re.match(r"^\s*\.(?:input|local|match)\b", text) and not re.search(r"\{\s*\$\w+\s*:", text):
        text = _ANGULAR_ARG.sub(r"{\1}", text)
    if _HAS_ICU.search(text):
        text = re.sub(r"offset:\s+(\d)", r"offset:\1", text)
        text = _MUSTACHE.sub(lambda m: "\u2039" + m.group(1) + "\u203a", text)
    return text


def lint_message(text, langs, profile="cldr"):
    """Return list of (id, severity, message)."""
    out = []
    text = _normalise(text)
    if MF2.search(text):
        return [("mf2-unsupported", "info", "looks like MessageFormat 2 syntax; this linter only handles ICU MessageFormat 1")]
    p = tokens.parse(text)
    if p.mode == "regex" and p.error:
        fid = "icu-unterminated-quote" if "unterminated quote" in p.error else "icu-parse-error"
        if fid == "icu-unterminated-quote" and profile == "localazy":
            out.append((fid, "warning", "%s; cannot analyse this message further. Localazy itself stores apostrophes "
                        "literally and never applies ICU quoting, so this is about your runtime ICU library "
                        "(FormatJS, ICU4J), not about Localazy" % p.error))
        else:
            out.append((fid, "error", "%s; cannot analyse this message further" % p.error))
        return out
    for seg in p.segs:
        if seg.kind == "quote" and re.search(r"\{\s*[\w.-]+\s*[,}]", seg.text):
            out.append(("icu-quoted-placeholder", "info" if profile == "localazy" else "warning",
                        "quoted section %s hides a placeholder; a lone apostrophe before a brace starts a quote "
                        "(write '' for a literal apostrophe, or quote only the brace you want literal)%s"
                        % (seg.text, "; Localazy itself does not interpret ICU quoting and keeps the apostrophe "
                           "literally, your runtime ICU library decides" if profile == "localazy" else "")))
    # branch bodies: walk syntax/text to find `one` branches containing a literal 1
    out.extend(_one_branch_digit(p, langs))
    for b in p.blocks:
        sels = list(b.selectors)
        dup = sorted({s for s in sels if sels.count(s) > 1})
        if dup:
            out.append(("icu-duplicate-selector", "error", "'%s' repeats selector(s) %s" % (b.arg, dup)))
        if "other" not in sels:
            lzr = cldr_plurals.lookup(langs[0], "localazy") if (profile == "localazy" and langs) else None
            if b.type == "plural" and lzr is not None and "other" not in lzr.categories:
                out.append(("icu-missing-other", "info",
                            "plural on '%s' has no 'other' branch: Localazy's default forms for %s (%s) have none, but "
                            "ICU libraries require it; add a Custom plural in Localazy or add 'other' by hand (%s)"
                            % (b.arg, langs[0], ", ".join(lzr.categories), LZ_GET)))
            else:
                out.append(("icu-missing-other", "error", "%s on '%s' has no 'other' branch" % (b.type, b.arg)))
        for s in sels:
            if b.type == "select":
                if not re.fullmatch(r"[\w.-]+", s):
                    out.append(("icu-invalid-selector", "error", "select on '%s' has odd selector %r" % (b.arg, s)))
            elif not (s in CATS or re.fullmatch(r"=-?\d+(\.\d+)?", s)):
                hint = " (did you mean =%s?)" % s if re.fullmatch(r"\d+", s) else ""
                out.append(("icu-invalid-selector", "error",
                            "%s on '%s' has invalid selector %r; use a CLDR category (%s) or =N%s"
                            % (b.type, b.arg, s, ", ".join(CATS), hint)))
        if b.type == "selectordinal":
            named = [s for s in sels if s in CATS]
            for lang in langs:
                info = plural_forms.ordinal_info(lang)
                if info is None:
                    out.append(("ordinal-lang-unknown", "info",
                                "no built-in ordinal rule for %r; selectordinal categories not checked" % lang))
                    continue
                cats = info[0]
                miss = [c for c in cats if c not in named and (c != "other" or "other" in sels)]
                if miss:
                    out.append(("ordinal-category-missing", "error",
                                "selectordinal on '%s' lacks %s required for %s (ordinal categories: %s)"
                                % (b.arg, miss, lang, ", ".join(cats))))
                for c in named:
                    if c not in cats:
                        out.append(("ordinal-category-extra", "warning",
                                    "selectordinal on '%s' uses '%s', which %s never selects (ordinal categories: %s)"
                                    % (b.arg, c, lang, ", ".join(cats))))
        if b.type == "plural":
            named = [s for s in sels if s in CATS]
            for lang in langs:
                rule = cldr_plurals.lookup(lang, profile)
                if rule is None and profile == "localazy":
                    rule = cldr_plurals.lookup(lang)            # unknown to Localazy's table: fall back to CLDR
                if rule is None:
                    out.append(("plural-lang-unknown", "info", "no built-in plural rule for %r; categories not checked" % lang))
                    continue
                label = "Localazy default forms" if rule.profile == "localazy" else "CLDR"
                lz = cldr_plurals.lookup(lang, "localazy") if profile == "cldr" else None
                miss = [c for c in rule.required if c not in named and (c != "other" or "other" in sels)]
                exact = [int(x[1:]) for x in sels if re.fullmatch(r"=\d+", x)]
                if exact and rule.fn is not None:
                    # `=1 {..} other {..}` covers `one` where the language's `one` is exactly the number 1 (en, de, nl...)
                    miss = [c for c in miss if c == "other" or not (
                        [n for n in range(0, 201) if rule.category(n) == c]
                        and all(n in exact for n in range(0, 201) if rule.category(n) == c))]
                hard = [c for c in miss if lz is None or c in lz.categories]
                soft = [c for c in miss if c not in hard]
                if hard:
                    out.append(("plural-category-missing", "error",
                                "plural on '%s' lacks %s required for %s (%s %s: %s)"
                                % (b.arg, hard, lang, label, lang, ", ".join(rule.categories))))
                if soft:
                    out.append(("plural-category-missing", "info",
                                "plural on '%s' lacks %s, which CLDR lists for %s but Localazy's default forms omit; fine "
                                "for a Localazy export, add it if your runtime library needs it (--profile localazy "
                                "checks against Localazy's forms; %s)" % (b.arg, soft, lang, LZ_GET)))
                allowed = rule.allowed if profile == "localazy" else rule.categories
                for c in named:
                    if c in rule.categories:
                        continue
                    if profile == "localazy" and c in allowed:
                        out.append(("plural-category-extra", "info",
                                    "plural on '%s' uses '%s': Localazy does not generate it for %s by default (a Custom "
                                    "plural can add it); fine if your library needs it" % (b.arg, c, lang)))
                    elif lz is not None and c in lz.categories:
                        out.append(("plural-category-extra", "info",
                                    "plural on '%s' uses '%s', which is not a CLDR category for %s but is one of "
                                    "Localazy's default forms" % (b.arg, c, lang)))
                    else:
                        out.append(("plural-category-extra", "info" if c == "zero" else "warning",
                                    "plural on '%s' uses '%s', which %s never selects" % (b.arg, c, lang)))
    if profile == "localazy":
        for lang in (langs or [None]):
            out.extend(localazy_conversion(p, text, lang))
    return out


def _one_branch_digit(p, langs):
    """Find `one {...1...}` branches: `one` also covers 21, 31, ... in several languages."""
    out = []
    segs = p.segs
    for i, s in enumerate(segs):
        if s.kind == "syntax" and re.search(r"(?:^|[\s,}])one\s*\{$", s.text):
            j = i + 1
            body = []
            while j < len(segs) and segs[j].kind in ("text", "arg", "hash", "tag", "entity", "printf"):
                body.append(segs[j])
                j += 1
            if any(x.kind == "text" and re.search(r"(?<![\w.,])1(?![\w.,])", x.text) for x in body):
                wide = [l for l in langs if (cldr_plurals.lookup(l) and
                        any(cldr_plurals.category(l, n) == "one" for n in (21, 31, 101)))]
                if wide:
                    out.append(("icu-hardcoded-one", "warning",
                                "a `one` branch hard-codes '1', but in %s `one` also matches 21, 31, 101...; "
                                "use # or =1" % ", ".join(wide)))
                elif not langs:
                    out.append(("icu-hardcoded-one", "info",
                                "a `one` branch hard-codes '1'; in several languages (ru, uk, sl, ...) `one` also "
                                "matches 21, 31...; use # or =1"))
                else:
                    out.append(("icu-hardcoded-one", "info",
                                "a `one` branch hard-codes '1'; harmless for %s, but translators copy the pattern into "
                                "languages where `one` also matches 21, 31...; use # or =1" % ", ".join(langs)))
    return out


def gather(args):
    items = []     # (label, line, key, text)
    for m in args.message or []:
        items.append(("<message>", None, None, m))
    for path in args.files:
        if path == "-":
            for n, line in enumerate(sys.stdin.read().split("\n"), 1):
                if line.strip():
                    items.append(("<stdin>", n, None, line))
            continue
        try:
            with open(path, encoding="utf-8-sig") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            print("error: cannot read %s: %s" % (path, exc), file=sys.stderr)
            raise SystemExit(3)
        if path.lower().endswith((".json", ".arb")):
            try:
                data = json.loads(text)
            except RecursionError:
                print("error: %s: JSON nested too deeply to read" % path, file=sys.stderr)
                raise SystemExit(3)
            except ValueError as exc:
                print("error: %s: invalid JSON (%s)" % (path, exc), file=sys.stderr)
                raise SystemExit(3)
            if not isinstance(data, dict):
                print("error: %s: top level is not an object" % path, file=sys.stderr)
                raise SystemExit(3)
            index = LineIndex(text)
            for key, val, kpath in iter_json(data):
                items.append((path, index.locate(kpath), key, val))
        elif path.lower().endswith(".txt"):
            for n, line in enumerate(text.split("\n"), 1):
                if line.strip():
                    items.append((path, n, None, line))
        else:
            print("error: %s: unsupported input (use .json, .arb, .txt, '-', or --message); "
                  "for PO/XML/XLIFF use i18n-lint-catalogs" % path, file=sys.stderr)
            raise SystemExit(3)
    return items


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Conservative ICU MessageFormat structural lint.",
        epilog="Exit codes: 0 clean, 1 findings, 2 usage error, 3 MessageFormat 2 / unreadable input.")
    ap.add_argument("files", nargs="*", help="JSON/ARB catalog, .txt (one message per line) or - for stdin")
    ap.add_argument("--message", "-m", action="append", help="a message to lint (repeatable)")
    ap.add_argument("--lang", action="append", default=[],
                    help="language the messages are WRITTEN in; checks that its plural categories are present (repeatable "
                         "only to test one message against several languages; for a source file use its own language)")
    ap.add_argument("--profile", choices=["cldr", "localazy"], default="cldr",
                    help="cldr (default): current CLDR plural categories and ICU quoting. localazy: the forms Localazy "
                         "stores per language, softer apostrophe findings, and info findings on what Localazy's importer "
                         "converts (authoritative per-project forms: GET /projects/{id}/plurals)")
    ap.add_argument("--fail-on", choices=["error", "warning", "info"], default="warning")
    ap.add_argument("--format", choices=["json", "text"], default="json")
    args = ap.parse_args(argv)
    if not args.files and not args.message:
        ap.error("give a file, '-' or --message")
    items = gather(args)
    findings, mf2 = [], False
    for label, line, key, text in items:
        try:
            results = lint_message(text, args.lang, args.profile)
        except RecursionError:
            results = [("icu-parse-error", "error", "nested too deeply to analyse (more than about 100 levels of braces)")]
        for fid, sev, msg in results:
            if fid == "mf2-unsupported":
                mf2 = True
            findings.append({"id": fid, "severity": sev, "file": label, "line": line, "key": key,
                             "message": msg, "text": text if len(text) <= 200 else text[:197] + "..."})
    findings.sort(key=lambda f: (SEV[f["severity"]], f["file"], f["line"] or 0, f["key"] or "", f["id"], f["message"]))
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in SEV}
    if args.format == "json":
        print(json.dumps({"tool": "icu-lint", "version": 1, "messages": len(items), "languages": args.lang, **({"profile": args.profile} if args.profile != "cldr" else {}),
                          "summary": counts, "findings": findings}, indent=2, ensure_ascii=False))
    else:
        for f in findings:
            loc = f["file"] + (":%d" % f["line"] if f["line"] else "")
            print("%s: %s [%s]%s %s" % (loc, f["severity"], f["id"], " " + f["key"] + ":" if f["key"] else "", f["message"]))
            if f["file"] in ("<message>", "<stdin>"):
                print("    | %s" % f["text"])
        print("%d message(s): %d error(s), %d warning(s), %d info" % (len(items), counts["error"], counts["warning"], counts["info"]))
    if mf2:
        return 3
    lim = SEV[args.fail_on]
    return 1 if any(SEV[f["severity"]] <= lim for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
