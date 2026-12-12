#!/usr/bin/env python3
"""Turn a COMPLETED judge worksheet into the report: kept terms, consistency decisions, dropped terms with reasons. Stdlib only.

    python3 scripts/render_report.py judge-worksheet.md --pool pool.json --assumptions "domain: ...; own names: ...; source: en" > report.md
    python3 scripts/check_report.py report.md --pool pool.json --worksheet judge-worksheet.md

The report quotes the worksheet; nothing is judged here. The script refuses an unfinished worksheet (exit 1, the reasons are the same as
`check_report.py --worksheet`), so the report cannot be produced from TODO cells. Edit the output freely (add a summary, open questions).
"""
import argparse
import json
import os
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_report as cr  # noqa: E402


def cellx(text, n=400):
    text = " ".join(str(text).split()).replace("|", "/")
    return text if len(text) <= n else text[:n - 1].rstrip() + "..."


def render(ws_rows, pool, assumptions):
    cands = pool.get("candidates", []) if pool else []
    matched, _ = cr.match_pool(ws_rows, pool) if pool else ({}, [])
    by_row = {id(r): cands[ci] for ci, r in matched.items()}
    kept = [r for r in ws_rows if cr.decision_of(r) in ("keep", "ask") and not cr.is_group_row(r)]
    groups = [r for r in ws_rows if cr.is_group_row(r)]
    dropped = [r for r in ws_rows if cr.decision_of(r) == "drop" and not cr.is_group_row(r)]
    asks = [r for r in ws_rows if cr.decision_of(r) == "ask" and not cr.is_group_row(r)]
    out = ["# Glossary report", "",
           "Judged in the worksheet (`judge-worksheet.md`): %d kept, %d dropped, %d to ask a human, %d consistency decisions. "
           "Nothing is approved or exported until a human says yes." % (len(kept) - len(asks), len(dropped), len(asks), len(groups)), "",
           "## Assumptions", "", assumptions or "TODO: state the domain, the own names, the source language and what you could not verify", "",
           "## Kept terms", "", "| # | Term | Category | Proposed | Evidence | Note |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(kept, 1):
        c = by_row.get(id(r))
        ev = cellx(r["evidence"], 120)
        note = r["sense"].rstrip(".") + ". " + r["note"] if r["sense"].strip() not in ("", "-") else r["note"]
        out.append("| %d | %s | %s | %s | %s | %s |" % (i, cellx(r["term"], 60), cellx(r["category"], 30) or "added", cellx(r["translate"], 60), ev, cellx(note)))
    out += ["", "## Consistency groups: decisions", "", "| Concept | Wordings in the source | Decision |", "|---|---|---|"]
    for r in groups:
        c = by_row.get(id(r))
        concept = (c["kind"].replace("synonym family: ", "") if c else "added")
        counts = ", ".join("%s (%d)" % (v["form"], v["count"]) for v in c.get("variants", [])[:5]) if c else r["term"]
        d = r["translate"] if cr.decision_of(r) != "drop" else "No pick needed, not one concept (keep both wordings)"
        out.append("| %s | %s | %s. %s |" % (cellx(concept, 50), cellx(counts, 140), cellx(d, 80), cellx(r["note"])))
    out += ["", "## Dropped / left out", ""]
    for r in dropped:
        out.append("- %s: %s" % (cellx(r["term"], 60), cellx(r["note"], 200)))
    gen = pool.get("excluded", {}) if pool else {}
    ex = [x for x in gen.get("top", []) if str(x.get("reason", "")).startswith("generic")]
    for x in ex[:5]:   # the tool's own exclusions, with its reason
        out.append("- %s: everyday UI word, %d uses, left out by the stoplist (no special sense in this app shown by the evidence)" % (x["word"], x["occurrences"]))
    n_gen = (gen.get("by_reason", {}) or {}).get("generic (UI/boilerplate stoplist)", 0)
    out += ["", "Left out as generic: %d words by the tool's stoplist (please, want, select, click ...). Notable exclusions: %s." % (
        n_gen, ", ".join("%s (%dx)" % (x["word"], x["occurrences"]) for x in ex[:5]) or "none")]
    if asks:
        out += ["", "## Open questions for a human", ""]
        for r in asks:
            out.append("- %s: %s" % (cellx(r["term"], 60), cellx(r["note"], 200)))
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render the glossary report from a completed judge worksheet.")
    ap.add_argument("worksheet")
    ap.add_argument("--pool", help="JSON from extract_terms.py --format json (adds counts, group wordings and the generic-word line)")
    ap.add_argument("--assumptions", help="the assumptions paragraph (domain, own names, source language, what could not be verified)")
    a = ap.parse_args(argv)
    try:
        text = open(a.worksheet, encoding="utf-8").read()
        pool = json.load(open(a.pool, encoding="utf-8")) if a.pool else None
    except (OSError, ValueError) as e:
        print("cannot read input: %s" % e, file=sys.stderr)
        return 2
    rows, problems, _ = cr.check_worksheet(text, pool)
    if problems:
        for p in problems:
            print("FAIL: " + p, file=sys.stderr)
        print("the worksheet is not finished: no report written", file=sys.stderr)
        return 1
    sys.stdout.write(render(rows, pool, a.assumptions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
