#!/usr/bin/env python3
"""Check that a glossary report (and its judge worksheet) is a PASSING deliverable, not a pasted tool table. Stdlib only.

    python3 scripts/check_report.py report.md --pool pool.json --worksheet judge-worksheet.md      # strict, the default
    python3 scripts/check_report.py --worksheet judge-worksheet.md --pool pool.json                # the worksheet alone
    python3 scripts/check_report.py report.md --pool pool.json --lenient                           # older, lighter contract

Strict (default) needs, with the pool from `extract_terms.py ... --format json` (same arguments as the worksheet):
  1. NO TODO or placeholder cell anywhere in a table, and no `TODO:` line (the note column of every table is checked);
  2. kept terms: a table (Term, Category, Proposed, Evidence, Note) whose notes are real one-liners (at least --min-note characters,
     not the script's stub, not "see worksheet"), each with a proposal (keep / translate / pick / ask);
  3. DROPPED / left-out notable terms, each with a reason (at least 3 when the pool or the worksheet has them), plus a
     "left out as generic: N" line;
  4. a decision row, with a recommended pick, for EVERY consistency group of the pool;
  5. a row (kept, or dropped with a reason) for EVERY acronym of the pool that has key-path, code-identifier or docs evidence;
  6. a row (kept, or dropped with a reason) for EVERY own brand / do-not-translate name of the pool;
  7. the judge worksheet: given with --worksheet, every pool row accounted for (keep, drop or ask), every cell filled, real
     sense and note text, and every kept worksheet term present in the report. A report without the worksheet fails.
--lenient drops 4 to 7 to "at least one row" (and does not need the worksheet) but still fails on a TODO cell.
Exit 0 pass, 1 fail (each reason on stdout, naming what is missing), 2 usage error.
"""
import argparse
import json
import re
import sys
sys.dont_write_bytecode = True

STUB_PREFIXES = ("name or token that stays as written", "acronym that stays as written", "probably another company's or a technical name",
                 "define what '", "is an everyday word used in a special sense here", "pick one wording for this concept",
                 "one-sentence meaning in this product", "name the special sense and the wrong rendering", "what it is; inflected or transliterated",
                 "what it stands for here; expand", "confirm it is not the app's own term", "pick one and say why", "see worksheet",
                 "see the worksheet", "as above", "same as above", "n/a", "tbd")
PLACEHOLDER_RE = re.compile(r"\btodo\b|\btbd\b|\bfixme\b|^\s*\?+\s*$|^\s*\.{3}\s*$|<[^>]*(?:note|fill|rewrite)[^>]*>|\bxxx\b", re.I)
PROPOSAL_RE = re.compile(r"keep|translate|pick|ask|question|do not|don't|leave|drop|prefer|use |expand|decide", re.I)
DECISION_RE = re.compile(r"pick|use |prefer|canonical|recommend|keep|one concept|two concepts|both|choose|standardi[sz]e|not a real", re.I)
FILE_TYPES = {"png", "jpg", "jpeg", "gif", "svg", "zip", "csv", "pdf", "json", "xml", "xls", "xlsx", "txt", "webp", "tsv", "gz"}
MIN_NOTE = 25
MIN_SENSE = 20
MIN_REASON = 8


def tables(text):
    """Yield (header cells lowercased, list of row cell lists) for every markdown table."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if lines[i].lstrip().startswith("|") and re.match(r"^\s*\|?\s*:?-{2,}", nxt.replace("|", " ").strip() and nxt or ""):
            head = [c.strip().lower() for c in lines[i].strip().strip("|").split("|")]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            yield head, rows
            i = j
        else:
            i += 1


def column(head, *names):
    for n in names:
        for k, h in enumerate(head):
            if n in h:
                return k
    return None


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[`*_]", "", s)).strip().lower()


def cell(r, k):
    return r[k] if k is not None and len(r) > k else ""


def is_stub(text):
    low = norm(text)
    return not low or any(low.startswith(p) for p in STUB_PREFIXES)


def has_placeholder(text):
    return bool(PLACEHOLDER_RE.search(text))


def short_list(names, n=8):
    names = list(names)
    return ", ".join(names[:n]) + (" (+%d more)" % (len(names) - n) if len(names) > n else "")


# ---------------------------------------------------------------- the worksheet

def parse_worksheet(text):
    """Return (rows, problems). Each row: dict term, category, decision, sense, translate, note, raw."""
    best = None
    for head, rows in tables(text):
        c = {n: column(head, *alts) for n, alts in (("term", ("term",)), ("category", ("category",)), ("decision", ("keep/drop", "keep or drop", "decision")),
                                                     ("sense", ("sense",)), ("translate", ("translate/keep", "translate")), ("note", ("note",)), ("evidence", ("evidence",)))}
        if all(c[n] is not None for n in ("term", "decision", "sense", "note")):
            if best is None or len(rows) > len(best[1]):
                best = (c, rows)
    if best is None:
        return [], ["worksheet: no table with the columns Term, Keep/Drop, Sense in this app, Translate/keep, Note (write it with extract_terms.py --worksheet FILE)"]
    c, rows = best
    out = []
    for r in rows:
        if not cell(r, c["term"]).strip():
            continue
        out.append({"term": cell(r, c["term"]).strip(), "category": cell(r, c["category"]).strip(), "decision": cell(r, c["decision"]).strip(),
                    "sense": cell(r, c["sense"]).strip(), "translate": cell(r, c["translate"]).strip(), "note": cell(r, c["note"]).strip(), "evidence": cell(r, c["evidence"]).strip(), "raw": r})
    return out, []


def decision_of(row):
    d = norm(row["decision"])
    if has_placeholder(d) or not d:
        return None
    if re.match(r"^(keep|kept|yes|in|y)\b", d):
        return "keep"
    if re.match(r"^(drop|dropped|no|out|n|left out|skip)\b", d):
        return "drop"
    if re.match(r"^(ask|question|unsure|maybe)\b", d):
        return "ask"
    return None


def is_group_row(row):
    return "consistency" in row["category"].lower() or "group" in row["category"].lower()


def match_pool(rows, pool):
    """Match every pool candidate to a worksheet row; return (matched {pool index: row}, unmatched pool terms)."""
    cands = pool.get("candidates", [])
    used = set()
    matched, missing = {}, []
    for ci, c in enumerate(cands):
        isg = c.get("category") == "consistency-group"
        forms = {norm(c["term"])} | {norm(v["form"]) for v in c.get("variants", [])}
        hit = None
        for ri, r in enumerate(rows):
            if ri in used or is_group_row(r) != isg:
                continue
            parts = {norm(p) for p in re.split(r"\s+/\s+|\s*/\s*(?=\S)", r["term"]) if p.strip()} if isg else {norm(r["term"])}
            if (not isg and norm(c["term"]) in parts) or (isg and (norm(c["term"]) in parts or len(forms & parts) >= 2)):
                hit = ri
                break
        if hit is None:
            missing.append(c["term"] if not isg else " / ".join(v["form"] for v in c.get("variants", [])[:4]) or c["term"])
        else:
            used.add(hit)
            matched[ci] = rows[hit]
    return matched, missing


def check_worksheet(text, pool=None, min_note=MIN_NOTE, min_sense=MIN_SENSE):
    problems, warnings = [], []
    rows, bad = parse_worksheet(text)
    if bad:
        return rows, problems + bad, warnings
    if pool:
        _, missing = match_pool(rows, pool)
        if missing:
            problems.append("worksheet: %d pool row(s) are not accounted for (every row must be kept or dropped; if the pool was written with --limit 0 "
                            "regenerate it with the default limit): %s" % (len(missing), short_list(missing)))
    undecided = [r["term"] for r in rows if decision_of(r) is None]
    if undecided:
        problems.append("worksheet: %d row(s) have no Keep/Drop decision (write keep, drop or ask): %s" % (len(undecided), short_list(undecided)))
    todo_cells = [r["term"] for r in rows if any(has_placeholder(x) for x in (r["decision"], r["sense"], r["translate"], r["note"]))]
    if todo_cells:
        problems.append("worksheet: %d row(s) still hold a TODO or placeholder cell: %s" % (len(todo_cells), short_list(todo_cells)))
    thin, nosug, stub = [], [], []
    for r in rows:
        d = decision_of(r)
        if d in ("keep", "ask"):
            if len(r["sense"]) < min_sense or norm(r["sense"]) == norm(r["term"]) or is_stub(r["sense"]):
                thin.append(r["term"])
            if len(r["note"]) < min_note or is_stub(r["note"]):
                stub.append(r["term"])
            want = "pick" if is_group_row(r) else None
            if not PROPOSAL_RE.search(r["translate"]) or (want and want not in norm(r["translate"])):
                nosug.append(r["term"])
        elif d == "drop":
            if len(r["note"]) < MIN_REASON or is_stub(r["note"]):
                stub.append(r["term"] + " (drop: give the reason)")
    if thin:
        problems.append("worksheet: %d kept row(s) have no real 'Sense in this app' (at least %d characters in your own words, not the term): %s" % (len(thin), min_sense, short_list(thin)))
    if stub:
        problems.append("worksheet: %d row(s) have a missing, too short or stub Note (kept: at least %d characters of guidance; dropped: the reason): %s" % (len(stub), min_note, short_list(stub)))
    if nosug:
        problems.append("worksheet: %d kept row(s) have no Translate/keep proposal (keep as-is / translate / pick: <wording> for groups): %s" % (len(nosug), short_list(nosug)))
    kept = [r for r in rows if decision_of(r) in ("keep", "ask")]
    for field in ("sense", "note"):
        cnt = {}
        for r in kept:
            cnt[norm(r[field])] = cnt.get(norm(r[field]), 0) + 1
        if kept and len(kept) >= 6 and cnt and max(cnt.values()) > max(2, 0.3 * len(kept)):
            problems.append("worksheet: the same %s text is on %d kept rows (copy-paste, not judging): write each row's own" % (field, max(cnt.values())))
    if pool and len(pool.get("candidates", [])) >= 12 and not any(decision_of(r) in ("drop", "ask") for r in rows):
        warnings.append("worksheet: nothing dropped and nothing asked: check again that every row passes the uncommon-meaning rule")
    return rows, problems, warnings


# ---------------------------------------------------------------- the report

def section(text, pattern):
    """Text of the first heading (or bold line) matching pattern, up to the next heading of the same or higher level."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*)", ln)
        bold = re.match(r"^\*\*(.+?)\*\*\s*:?\s*$", ln)
        title = m.group(2) if m else (bold.group(1) if bold else None)
        if title and re.search(pattern, title, re.I):
            level = len(m.group(1)) if m else 9
            out = []
            for ln2 in lines[i + 1:]:
                m2 = re.match(r"^(#+)\s", ln2)
                if m2 and len(m2.group(1)) <= level:
                    break
                out.append(ln2)
            return "\n".join(out)
    return None


def dropped_entries(text):
    """(term, reason) pairs from a Dropped / left-out section: table rows with a reason cell, or bullets 'term: reason'."""
    body = section(text, r"dropped|left out|not kept|excluded|rejected")
    if not body:
        return []
    out = []
    for head, rows in tables(body):
        rc = column(head, "reason", "why", "note")
        tc = column(head, "term") or 0
        for r in rows:
            if r and cell(r, tc).strip():
                out.append((cell(r, tc).strip(), cell(r, rc) if rc is not None else cell(r, 1)))
    for ln in body.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.+)", ln)
        if m:
            item = m.group(1)
            mm = re.match(r"^`?\*{0,2}([^:()–—\-]{1,60}?)\*{0,2}`?\s*(?::|–|—|\s-\s|\()\s*(.+)", item)
            if mm:
                out.append((mm.group(1), mm.group(2)))
    return out


def report_tables(text):
    """Classify tables: kept-terms tables (Term + Note) and group tables (Concept/wordings + Decision)."""
    terms, groups = [], []
    for head, rows in tables(text):
        if column(head, "concept") is not None and column(head, "decision") is not None:
            groups.append((head, rows))
        elif column(head, "term") is not None and column(head, "note") is not None and column(head, "category") is not None:
            terms.append((head, rows))
    return terms, groups


def check(text, pool=None, min_rows=20, strict=True, worksheet_text=None, min_note=MIN_NOTE):
    problems, warnings = [], []
    cands = (pool or {}).get("candidates", [])
    tterms, tgroups = report_tables(text)
    if not tterms:
        problems.append("no review table with the columns Term, Category, Proposed, Evidence, Note: a count of pooled candidates is not a report")
        return problems, warnings
    # 1. no placeholder cell in any table, no TODO line
    todo_cells = 0
    for head, rows in tables(text):
        for r in rows:
            if any(has_placeholder(x) for x in r):
                todo_cells += 1
    todo_lines = [ln for ln in text.splitlines() if re.search(r"\bTODO\b", ln) and not ln.lstrip().startswith("|")]
    if todo_cells or todo_lines:
        problems.append("%d table row(s) and %d line(s) still hold TODO or placeholder text: finish the judging, then write every note in your own words" % (todo_cells, len(todo_lines)))
    # 2. kept terms
    rows, cols = [], None
    for head, rs in tterms:
        c = {n: column(head, n) for n in ("term", "category", "proposed", "evidence", "note")}
        cols = cols or c
        for r in rs:
            if cell(r, c["term"]).strip():
                rows.append((c, r))
    for n in ("proposed", "evidence"):
        if cols[n] is None:
            problems.append("the table has no '%s' column" % n.capitalize())
    group_rows = sum(len([r for r in rs if r and r[0].strip()]) for _, rs in tgroups)
    ws_rows = parse_worksheet(worksheet_text)[0] if worksheet_text else []
    if pool:   # a small pool lowers the minimum: only what was kept has to be shown
        kept_n = len([r for r in ws_rows if decision_of(r) in ("keep", "ask")]) if ws_rows else max(1, len(cands) - 3)
        min_rows = min(min_rows, max(1, kept_n))
    if len(rows) + group_rows < min_rows:
        problems.append("the table has %d rows, at least %d are needed (the kept terms; fewer only if the pool is smaller)" % (len(rows) + group_rows, min_rows))
    bad, nop = [], []
    for c, r in rows:
        note = cell(r, c["note"])
        if len(note.strip()) < (min_note if strict else 1) or is_stub(note):
            bad.append(cell(r, c["term"]))
        if c["proposed"] is not None and not PROPOSAL_RE.search(cell(r, c["proposed"])):
            nop.append(cell(r, c["term"]))
    if bad:
        problems.append("%d kept row(s) have an empty, too short (under %d characters), TODO or unedited-stub note (a real one-line note each): %s" % (len(bad), min_note if strict else 1, short_list(bad)))
    if nop:
        problems.append("%d row(s) have no proposal (keep / translate / pick one / ask): %s" % (len(nop), short_list(nop)))
    # 3. dropped terms with a reason, generic count
    m = re.search(r"left out as generic[^0-9\n]{0,60}(\d+)", text, re.I)
    if not m:
        problems.append("no 'left out as generic: N' line with a number")
    drops = dropped_entries(text)
    with_reason = [t for t, why in drops if len(why.strip()) >= MIN_REASON and not has_placeholder(why)]
    m2 = re.search(r"notable exclusions?\s*[:\-]?\s*(.+)", text, re.I)
    notable = [x for x in re.split(r"[,;]", m2.group(1)) if re.search(r"[A-Za-z]{3}", x)] if m2 else []
    ws_drops = [r for r in ws_rows if decision_of(r) == "drop"]
    pool_generic = (pool or {}).get("excluded", {}).get("top", [])
    available = len(ws_drops) + len(pool_generic) if pool else 3
    need = min(3, available) if strict else 0
    if strict and len(with_reason) < need:
        problems.append("dropped terms: %d with a reason, at least %d needed: add a 'Dropped / left out' section with 'term: reason' for notable terms you "
                        "rejected (e.g. `language: everyday noun`, `settings / options: one concept, not a glossary entry`)" % (len(with_reason), need))
    elif not strict and len(with_reason) + len(notable) < 3:
        problems.append("fewer than three notable exclusions named (e.g. 'Notable exclusions: please, want, select')")
    # 4. groups
    pool_groups = [c for c in cands if c.get("category") == "consistency-group"]
    group_text = [" | ".join(r).lower() for _, rs in tgroups for r in rs]
    if pool_groups and not tgroups:
        problems.append("the pool has %d consistency group(s) but the report has no 'Consistency groups' table (Concept, Wordings, Decision)" % len(pool_groups))
    elif pool_groups:
        nodec = []
        for g in pool_groups:
            forms = [norm(v["form"]) for v in g.get("variants", [])] or [norm(g["term"])]
            hit = [t for t in group_text if sum(1 for f in forms if f in t) >= min(2, len(forms))]
            if not hit:
                nodec.append(" / ".join(forms[:4]))
                continue
            ok = False
            for head, rs in tgroups:
                dc = column(head, "decision")
                for r in rs:
                    t = " | ".join(r).lower()
                    if sum(1 for f in forms if f in t) >= min(2, len(forms)):
                        d = cell(r, dc)
                        ok = ok or (len(d.strip()) >= 10 and not has_placeholder(d) and not is_stub(d) and bool(DECISION_RE.search(d)))
            if not ok:
                nodec.append(" / ".join(forms[:4]) + " (no recommended pick in the Decision cell)")
        if nodec and strict:
            problems.append("%d of %d consistency group(s) have no decision row with a recommended pick: %s" % (len(nodec), len(pool_groups), short_list(nodec)))
        elif nodec == pool_groups:
            problems.append("no consistency group of the pool has a decision")
    # 5 and 6. acronyms and own names
    kept_terms = {norm(cell(r, c["term"])) for c, r in rows}
    dropped_terms = {norm(t) for t, why in drops if len(why.strip()) >= MIN_REASON}
    ws_dropped = {norm(r["term"]) for r in ws_drops if len(r["note"]) >= MIN_REASON}

    def accounted(term):
        t = norm(term)
        return t in kept_terms or t in dropped_terms or t in ws_dropped or any(t in k.split(" / ") for k in kept_terms)
    acr = [c for c in cands if c.get("category") == "acronym" and (c.get("key_paths") or c.get("code_files") or c.get("in_docs"))]
    brands = [c for c in cands if c.get("category") == "brand/do-not-translate" and c.get("kind") != "code"]
    if strict:
        miss = [c["term"] for c in acr if not accounted(c["term"])]
        if miss:
            problems.append("%d of %d acronym(s) with key-path or code evidence have no row (kept, or dropped with a reason; file types such as PNG may be dropped): %s" % (len(miss), len(acr), short_list(miss, 14)))
        miss = [c["term"] for c in brands if not accounted(c["term"])]
        if miss:
            problems.append("%d of %d brand / do-not-translate name(s) have no row: %s" % (len(miss), len(brands), short_list(miss)))
    else:
        cats = " ".join(norm(cell(r, c["category"])) for c, r in rows)
        if acr and not (kept_terms & {norm(a["term"]) for a in acr}) and "acronym" not in cats:
            problems.append("the pool has acronyms (%s) but none is in the table" % ", ".join(a["term"] for a in acr[:5]))
    # 7. the worksheet
    if strict:
        if worksheet_text is None:
            problems.append("no judge worksheet given (--worksheet judge-worksheet.md): judging happens in the worksheet BEFORE the report, and the report quotes it; a report without it is a failed report")
        else:
            _, wprob, wwarn = check_worksheet(worksheet_text, pool, min_note)
            problems += wprob
            warnings += wwarn
            kept_ws = [r["term"] for r in ws_rows if decision_of(r) in ("keep", "ask") and not is_group_row(r)]
            absent = [t for t in kept_ws if norm(t) not in kept_terms]
            if absent:
                problems.append("%d term(s) kept in the worksheet are missing from the report's table (the report quotes the worksheet): %s" % (len(absent), short_list(absent)))
    if not re.search(r"assum", text, re.I):
        warnings.append("no stated assumptions (needed when you could not ask the user)")
    return problems, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(description="Validate a glossary report and its judge worksheet: a real deliverable, not the tool's table.")
    ap.add_argument("report", nargs="?", help="the report as a markdown file (omit to check only --worksheet)")
    ap.add_argument("--pool", help="JSON from extract_terms.py --format json (enables the completeness checks: groups, acronyms, names, worksheet rows)")
    ap.add_argument("--worksheet", help="the completed judge worksheet (written by extract_terms.py --worksheet FILE)")
    ap.add_argument("--min-rows", type=int, default=20, help="minimum kept rows (default 20; lower when the pool is smaller)")
    ap.add_argument("--min-note", type=int, default=MIN_NOTE, help="shortest accepted note, in characters (default %d)" % MIN_NOTE)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--strict", action="store_true", help="the default: all seven requirements")
    mode.add_argument("--lenient", action="store_true", help="skip the completeness checks and the worksheet requirement; TODO cells still fail")
    a = ap.parse_args(argv)
    if not a.report and not a.worksheet:
        ap.error("give a report, a --worksheet, or both")
    try:
        text = open(a.report, encoding="utf-8").read() if a.report else None
        ws = open(a.worksheet, encoding="utf-8").read() if a.worksheet else None
        pool = json.load(open(a.pool, encoding="utf-8")) if a.pool else None
    except (OSError, ValueError) as e:
        print("cannot read input: %s" % e, file=sys.stderr)
        return 2
    if text is None:
        _, problems, warnings = check_worksheet(ws, pool, a.min_note)
        label = "PASS: the worksheet is complete"
    else:
        problems, warnings = check(text, pool, a.min_rows, strict=not a.lenient, worksheet_text=ws, min_note=a.min_note)
        if a.lenient and ws is not None:
            problems += check_worksheet(ws, pool, a.min_note)[1]
        label = "PASS: the report is a judged glossary"
    if not pool and not a.lenient:
        warnings.append("no --pool: groups, acronyms, names and worksheet rows could not be checked against the pool")
    for w in warnings:
        print("warning: " + w)
    if problems:
        for p in problems:
            print("FAIL: " + p)
        return 1
    print(label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
