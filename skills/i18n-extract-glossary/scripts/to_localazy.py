#!/usr/bin/env python3
"""Turn a reviewed candidate list into a glossary file. Stdlib only.

Formats:
  csv, json   a NEUTRAL shape (term, translateTerm, caseSensitive, description, per-language terms)
              that a human can import or map; not a Localazy payload.
  api         request bodies for the glossary API: POST /projects/{projectId}/glossary (server code [V],
              docs https://localazy.com/docs/api/glossary). Needs --source-lang.

Facts for the API [V]: POST needs reviewer role or higher (reading needs viewer) and a project or
organization token (a translation token and CLI keys do not work). The body is `term` (the only required
field: a list of {"lang","term"}, source language included even for non-translatable terms) plus optional
`description` (<= 2000 chars), `translateTerm`, `caseSensitive`, and `exactMatch`, which is real and
DEFAULTS TO TRUE (the UI's "Match whole word": letter boundaries, no stemming; false = substring). Every
body written here carries `exactMatch` explicitly (true, or false with --substring). Term text <= 100 chars
(a row over that is an error: the API answers text_too_long). 1000 own terms per project. A duplicate (same
trimmed source text and same exactMatch; case counts only if BOTH terms are caseSensitive) answers 409
glossary_term_exists. Language codes are accepted leniently (en-US, en_US) and written in the form the API
returns (en_US, pt_BR, zh#Hans). Nothing here is sent: the script only writes a file (on the API side PUT is a full
replace and only /glossary/batch merges).

Only rows marked approved are written. Terms already in --existing (a saved GET list, or the neutral
shape) are skipped by the server's identity rule above and counted toward the 1000-term limit; if the batch
would exceed it, nothing is written.
Exit codes: 0 ok, 1 nothing approved, the 1000-term limit would be exceeded, or a term/description is too
long for the API, 2 usage, 3 unsupported input.
"""
import argparse
import csv
import io
import json
import os
import re
import sys
sys.dont_write_bytecode = True

TRUE = {"1", "true", "yes", "y", "x"}
LIMIT = 1000
TERM_MAX = 100
DESC_MAX = 2000


def u16len(text):
    return len(text.encode("utf-16-le")) // 2


def canonical_lang(code):
    """pt-BR -> pt_BR, zh-Hans -> zh#Hans, es-419 -> es_419 (the form the API returns). Unparseable codes are kept."""
    parts = [p for p in re.split(r"[_\-+#]", (code or "").strip()) if p]
    if not parts or not parts[0].isalpha() or not 2 <= len(parts[0]) <= 3:
        return (code or "").strip()
    script = region = None
    for p in parts[1:]:
        if len(p) == 4 and p.isalpha() and script is None:
            script = p.title()
        elif ((2 <= len(p) <= 3 and p.isalpha()) or (len(p) == 3 and p.isdigit())) and region is None:
            region = p.upper()
        else:
            return code.strip()
    return parts[0].lower() + ("_" + region if region else "") + ("#" + script if script else "")


def truthy(v):
    return v is True or str(v).strip().lower() in TRUE


def read_rows(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8", newline="") as fh:
        if ext == ".csv":
            return list(csv.DictReader(fh))
        if ext == ".json":
            data = json.load(fh)
            return data.get("candidates", data.get("terms", [])) if isinstance(data, dict) else data
    raise ValueError(f"unsupported input type: {path}")


def existing_terms(path):
    """Return (count, identities) of an existing glossary dump. An identity is
    (casefolded text, exactMatch, caseSensitive, exact text); flags default like the server (exactMatch true)."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    items = data.get("glossaries", data.get("terms", [])) if isinstance(data, dict) else data
    ids = []
    for it in items:
        em = it.get("exactMatch")
        em = True if em is None else truthy(em)
        cs = truthy(it.get("caseSensitive"))
        texts = []
        if isinstance(it.get("term"), list):
            texts = [(x.get("term") or "").strip() for x in it["term"] if isinstance(x, dict)]
        elif it.get("term"):
            texts = [str(it["term"]).strip()]
        ids += [(t.casefold(), em, cs, t) for t in texts if t]
    return len(items), ids


def is_duplicate(row_term, row_exact, row_case, ids):
    """The server's duplicate rule: same trimmed text and exactMatch; case only matters if both are caseSensitive."""
    t = row_term.strip()
    for fold, em, cs, raw in ids:
        if fold != t.casefold() or em != row_exact:
            continue
        if row_case and cs and raw != t:
            continue
        return True
    return False


def api_body(item, source_lang, langs, exact_match=True):
    terms = [{"lang": canonical_lang(source_lang), "term": item["term"].strip()}]
    for l in langs:
        v = item["translations"].get(l, "")
        if v:  # drafts stay empty unless filled; empty entries are not sent
            terms.append({"lang": canonical_lang(l), "term": v.strip()})
    body = {"translateTerm": item["translateTerm"], "caseSensitive": item["caseSensitive"],
            "exactMatch": exact_match, "term": terms}
    if item["description"]:
        body = {"description": item["description"], **body}
    return body


def too_long(items):
    """Rows the API would refuse (text_too_long): term text > 100 chars, description > 2000 (UTF-16 units)."""
    bad = []
    for it in items:
        if u16len(it["term"].strip()) > TERM_MAX:
            bad.append("term %r is %d chars (limit %d)" % (it["term"][:30] + "...", u16len(it["term"].strip()), TERM_MAX))
        for l, v in it["translations"].items():
            if v and u16len(v.strip()) > TERM_MAX:
                bad.append("%s translation of %r is %d chars (limit %d)" % (l, it["term"][:30], u16len(v.strip()), TERM_MAX))
        if u16len(it["description"]) > DESC_MAX:
            bad.append("description of %r is %d chars (limit %d)" % (it["term"][:30], u16len(it["description"]), DESC_MAX))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="candidate list (.csv or .json from extract_terms.py) after human review")
    ap.add_argument("--lang", default="", help="comma-separated target languages; adds empty per-language "
                    "columns/entries (drafts stay empty unless you fill them)")
    ap.add_argument("--format", choices=["csv", "json", "api"], default="csv")
    ap.add_argument("--source-lang", default="", help="source language code for --format api; en, en_US and en-US are all accepted, written as the API returns it (en_US)")
    ap.add_argument("--existing", help="saved GET /projects/{id}/glossary body (or neutral JSON): skip these terms, count them toward 1000")
    ap.add_argument("--substring", action="store_true", help="api: write exactMatch=false (substring matching) instead of the default true (whole word)")
    ap.add_argument("--exact-match", action="store_true", help=argparse.SUPPRESS)  # old spelling: exactMatch true is now always written
    ap.add_argument("--include-existing", action="store_true", help="also write rows already in the glossary")
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    langs = [x.strip() for x in a.lang.split(",") if x.strip()]
    if a.format == "api" and not a.source_lang:
        print("--format api needs --source-lang (the term list must include the source language)", file=sys.stderr)
        return 2
    try:
        rows = read_rows(a.input)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 3
    except OSError as e:
        print(f"cannot read input: {e}", file=sys.stderr)
        return 2
    ex_count, ex_ids = 0, []
    exact = not a.substring
    if a.existing:
        try:
            ex_count, ex_ids = existing_terms(a.existing)
        except (OSError, ValueError, AttributeError) as e:
            print(f"cannot read existing glossary: {type(e).__name__}", file=sys.stderr)
            return 2
    if not langs:  # the reviewed list carries lang:<code> columns: use them instead of silently dropping the translations
        seen = []
        for r in rows:
            for k in (r.keys() if isinstance(r, dict) else ()):
                if k and k.startswith("lang:") and k[5:] and k[5:] not in seen \
                        and canonical_lang(k[5:]) != canonical_lang(a.source_lang or "-"):
                    seen.append(k[5:])
        if seen and any(truthy(r.get("approved")) and r.get("lang:" + l) for r in rows if isinstance(r, dict) for l in seen):
            langs = seen
            print("note: no --lang given; using the lang: columns found in the input: %s" % ", ".join(langs), file=sys.stderr)
    keep = [r for r in rows if truthy(r.get("approved")) and (a.include_existing or not truthy(r.get("existing")))
            and (a.include_existing or not is_duplicate(r["term"], exact, truthy(r.get("caseSensitive")), ex_ids))]
    if not keep:
        approved = [r for r in rows if truthy(r.get("approved"))]
        if approved:
            print("all %d approved row(s) are already in the glossary (same text and exactMatch); use --include-existing to write them anyway" % len(approved), file=sys.stderr)
        else:
            print("no approved rows (set approved=yes on the rows a human accepted)", file=sys.stderr)
        return 1
    if a.format == "api" and ex_count + len(keep) > LIMIT:
        print("limit: the project glossary holds at most %d terms (enforced on create); %d exist and %d would be added. "
              "Trim the approved list." % (LIMIT, ex_count, len(keep)), file=sys.stderr)
        return 1
    blank = [r["term"] for r in keep if not (r.get("description") or "").strip()]
    if blank:   # a glossary entry without a description is a bare word: say what it means HERE (the note_stub column is only a prompt)
        print("warning: %d approved row(s) have no description (a glossary term needs its meaning in this product): %s"
              % (len(blank), ", ".join(blank[:6]) + (" ..." if len(blank) > 6 else "")), file=sys.stderr)
    out = []
    for r in keep:
        item = {"term": r["term"], "translateTerm": truthy(r.get("translateTerm")),
                "caseSensitive": truthy(r.get("caseSensitive")), "description": r.get("description", "") or ""}
        item["translations"] = {l: (r.get(f"lang:{l}") or next((v for k, v in r.items() if k and k.startswith("lang:") and canonical_lang(k[5:]) == canonical_lang(l)), "") or "")
                                if isinstance(r, dict) else "" for l in langs}
        out.append(item)
    if a.format == "api":
        for l in langs:
            if not any(it["translations"].get(l) for it in out):
                print("warning: no row has a translation for %s: the payload carries only the source term (the extractor does not "
                      "create lang:<code> columns; add lang:%s columns to the reviewed CSV by hand)" % (l, l), file=sys.stderr)
        if not re.match(r"^[A-Za-z]{2,3}([_\-+#][A-Za-z0-9]{2,4}){0,2}$", a.source_lang):
            print("error: --source-lang %r is not a language code (en, en_US, pt-BR, zh-Hans)" % a.source_lang, file=sys.stderr)
            return 2
    bad = too_long(out)
    if bad:
        for msg in bad:
            print(("error: " if a.format == "api" else "warning: ") + msg + " (the API answers text_too_long)", file=sys.stderr)
        if a.format == "api":
            return 1
    if a.format == "api":
        print(json.dumps({
            "endpoint": "POST /projects/{projectId}/glossary",
            "base_url": "https://api.localazy.com",
            "auth": "Authorization: Bearer <token from a file or an environment variable; never stored here>",
            "role": "reviewer or higher",
            "existing_count": ex_count,
            "limit": LIMIT,
            "exactMatch": exact,
            "requests": [api_body(it, a.source_lang, langs, exact) for it in out],
        }, ensure_ascii=False, indent=2))
    elif a.format == "json":
        print(json.dumps({"_note": "neutral shape, not the Localazy REST payload (use --format api)", "terms": out},
                         ensure_ascii=False, indent=2))
    else:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["term", "translateTerm", "caseSensitive", "description"] + [f"lang:{l}" for l in langs])
        for it in out:
            w.writerow([it["term"], str(it["translateTerm"]).lower(), str(it["caseSensitive"]).lower(),
                        it["description"]] + [it["translations"][l] for l in langs])
        sys.stdout.write(buf.getvalue())
    return 0


if __name__ == "__main__":
    sys.exit(main())
