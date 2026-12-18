"""The health check of i18n-start: one cheap offline probe per concern, counts only (never a key, a value or a code
literal). It runs for the scopes in `source-only` or `translated`. A library of check_health.py.

  C1 catalog integrity   C2 strings in code   C3 terminology   C4 style and tone
  C5 translator context  C6 credentials in translation-tool files (no probe: those files are never opened)
  C7 what ships, per scope   C8 CI checks

Each probe returns one row: id, name, severity (high, medium, low, ok, unknown), a result sentence built from counts,
the owners, the data behind it and the locations (repository-relative, printed through routes.show_path).
"""
import sys
sys.dont_write_bytecode = True
import collections
import os
import re
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I (isolated mode) does not add the script folder
import repo_scan  # noqa: E402
import routes  # noqa: E402
import ship_probe  # noqa: E402

UI_FILE_CAP = 2500
TS_FILE_CAP = 1500
VALUE_CAP = 60000
HARVEST_BUDGET = 0.6          # seconds the key-literal harvest may take; beyond it the unused-key estimate is withheld

# C1: the placeholder and tag sets of a message (the lint's rules, re-derived so this skill works alone)
PH_RX = re.compile(r"\{\{?\s*[\w.\-]+\s*(?:,\s*\w+\s*)?\}\}?|%\d*\$?[sdifuxXeEgGcl@]|%\{[^}]+\}|%\(\w+\)[sd]|\$\{[^}]+\}")
TAG_EVENT_RX = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9]*)\b[^<>]*?(/?)>")
LIT1_RX = re.compile(r"(?<![\w{.,#%$-])1(?![\w}]|[.,]\d)")
MARKUP_RX = re.compile(r"<[^<>]*>")
ANY_PH_RX = re.compile(r"\{\{?\s*[A-Za-z_][\w.]*\s*\}?\}|%d|%s|\{\d+\}")
COUNTISH_RX = re.compile(r"\{\{?\s*\w*(?:[cC]ount|[tT]otal|[aA]mount|[nN]um|[qQ]ty|[qQ]uantity|[rR]ows|[iI]tems|[nN])\s*\}?\}|%d")
ICU_ONE_RX = re.compile(r"\bone\s*\{([^{}]*)\}")
KEYISH_RX = re.compile(r"""['"`]([\w.:/@$-]{1,200})['"`]""")
PREFIX_CONCAT_RX = re.compile(r"""['"`]([\w.:-]+\.)['"`]\s*\+""")
PREFIX_TEMPLATE_RX = re.compile(r"`([\w.:-]+)\$\{")
PLURAL_SUFFIX_RX = re.compile(r"[._](?:zero|one|two|few|many|other)$")
# C2: cheap line regexes, never a verdict
JSX_TEXT = re.compile(r">\s*([A-Z][A-Za-z',.!?:-]*(?: [A-Za-z',.!?:-]+)+)\s*<")
ATTR_TEXT = re.compile(r"""\b(?:placeholder|title|alt|aria-label|label)=["']([A-Z][^"'{}<>$]* [^"'{}<>$]*)["']""")
ANDROID_TEXT = re.compile(r'android:(?:text|hint|contentDescription)="(?![@?])([^"]*[A-Za-z]{3}[^"]*)"')
DART_TEXT = re.compile(r"""\bText\(\s*(['"])([A-Z][^'"$]* [^'"$]*)\1""")
SWIFT_TEXT = re.compile(r'\bText\(\s*"([A-Z][^"\\]* [^"\\]*)"')
I18N_CALL = re.compile(r"\$?\bt\(|\bi18n\b|\bformatMessage\b|\btranslate\b|trans\b|L10n\.|AppLocalizations|NSLocalizedString|"
                       r"localizedString|stringResource|\{\{\s*['\"].*\|\s*translate", re.I)
CONCAT_RX = re.compile(r"(?:\$?\bt|i18n\.t)\([^()]*\)\s*\+|\+\s*(?:\$?\bt|i18n\.t)\(|\{\{\s*\$?t\([^)]*\)\s*\}\}\s*\{\{\s*\$?t\(")
PLURAL_COND_RX = re.compile(r"\b(?:count|length|total|n|num|number)\b\s*(?:===?|!==?|>)\s*1\s*\?")
T_CALL_RX = re.compile(r"\$?\bt\(")
T_SIGNAL_RX = re.compile(r"t\([^()\n]{0,300}\)[ \t]*\+|\+[ \t]*\$?t\(|\{\{[ \t]*\$?t\(|[=>][ \t]*1[ \t]*\?")
# C3: brand-like terms (counted, never printed)
BRAND_RX = re.compile(r"\b[A-Z][a-z]+[A-Z][A-Za-z]*\b")
MID_CAP_RX = re.compile(r"(?<=[a-z,;] )[A-Z][A-Za-z0-9]{2,}\b")
ACRONYM_RX = re.compile(r"\b[A-Z]{2,5}\b")
GLOSSARY_RX = re.compile(r"(?i)(glossary|terminology|termbase)[^/]*\.(csv|tsv|json|md|ya?ml|xlsx|txt)$")
# C5: translator notes in the format's own syntax (counts only)
NOTE_EXT = (".po", ".pot", ".xlf", ".xliff", ".arb", ".xml", ".strings", ".xcstrings")
LABEL_BAD = re.compile(r"[{}<>%|]|\$\{|@:")
# C8: a CI workflow, or a package script a workflow runs, that checks the catalogs
CI_FILES = (".gitlab-ci.yml", "Jenkinsfile", ".circleci/config.yml", "bitbucket-pipelines.yml", "azure-pipelines.yml",
            ".travis.yml", "buildspec.yml")
CI_DIRS = (".github/workflows/", ".gitea/workflows/", ".forgejo/workflows/")
CATALOG_CHECK_RX = re.compile(
    r"(?i)lint[-_:]?catalogs?|lint_catalog|i18n[-_:/ ](?:lint|check|validate|verify|missing|unused|coverage)|"
    r"(?:check|verify|validate)[-_:](?:i18n|translations?|locales?)|vue-i18n-extract|i18next-(?:parser|scanner)|"
    r"translations?[-_ ](?:complete|completeness|coverage|check)|missing[-_ ]translations?|unused[-_ ]keys?")
# C4: a style guide in the repository
STYLE_RX = re.compile(r"(?i)^style[^/]*\.md$|style[-_ ]?guide")
DOC_EXT = (".md", ".mdx", ".txt", ".rst", ".adoc")


def tag_events(text):
    """Counter of (open|close|self, element name) per tag, the way the lint compares markup."""
    c = collections.Counter()
    for m in TAG_EVENT_RX.finditer(text):
        c[("close" if m.group(1) else "self" if m.group(3) else "open", m.group(2))] += 1
    return c


def added_html(src_events, tgt_events):
    """The rule of i18n-lint-catalogs `html-in-translation`: the translation only ADDS tags, every added element has a
    lowercase word name and the source has no element of that name. A `{slot}` is not required."""
    miss, extra = src_events - tgt_events, tgt_events - src_events
    if miss or not extra:
        return False
    names = {n for _, n in src_events}
    return all(re.fullmatch(r"[a-z][a-z0-9]*", n) and n not in names for _, n in extra)


def has_lit1(text):
    return LIT1_RX.search(MARKUP_RX.sub(" ", text)) is not None


def literal_one(key, v, vals):
    """The singular form writes the number 1 instead of the count placeholder (pipe plural, ICU `one {1 file}`, or a
    `key_one` beside a `key_other` that carries a placeholder). Translators copy the 1; in ru, fr and others it is wrong."""
    if not isinstance(v, str) or "1" not in v:
        return False
    if "|" in v and not re.search(r"\bplural\s*,", v):
        forms = [f.strip() for f in v.split("|")]
        if 2 <= len(forms) <= 3 and ANY_PH_RX.search(forms[-1]) and (" | " in v or COUNTISH_RX.search(forms[-1])):
            return has_lit1(forms[0 if len(forms) == 2 else 1])
        return False
    if re.search(r"\bplural\s*,", v):
        return any(has_lit1(m.group(1)) for m in ICU_ONE_RX.finditer(v))
    m = re.search(r"([._])one$", key)
    if m:
        other = vals.get(key[:m.start()] + m.group(1) + "other")
        return isinstance(other, str) and bool(ANY_PH_RX.search(other)) and has_lit1(v)
    return False


SEV_ORDER = {"high": 0, "medium": 1, "low": 2, "unknown": 3, "ok": 4}
ROW_ORDER = ("high", "medium", "low", "ok", "unknown")       # a finding in any scope first; `ok` beats a scope that cannot tell


def worst(sevs):
    sevs = list(sevs)
    return next((s for s in ROW_ORDER if s in sevs), "unknown")


def row(cid, severity, result, data, locations=()):
    c = routes.CONCERN_BY_ID[cid]
    return {"id": cid, "name": c["name"], "severity": severity, "result": result, "owners": list(c["owners"]),
            "data": data, "locations": [routes.show_path(p) for p in locations][:5]}


# ---- C1 catalog integrity ----------------------------------------------------------------------------------------------

def compare_group(scan, g, acc, gi=None):
    """Read one catalog group (a source and its targets) into the accumulator `acc` of its scope; the group's own severity
    goes to acc["group_sev"][gi] (high: a placeholder or tag defect; medium: stale keys or plural-literal-one; low: missing)."""
    if g["source_key"] is None or not g["source_files"]:
        acc["ambiguous"] += 1
        return
    skeys = repo_scan.load_catalog(scan, g["source_files"][0])
    if not skeys:
        acc["unread"] += 1
        return
    acc["source_keys"] += len(skeys)
    mine = {"defect": 0, "stale": 0, "missing": 0}
    for k, v in skeys.items():
        if literal_one(k, v, skeys):
            acc["plural_one"] += 1
            mine["stale"] += 1
    sph = {k: (frozenset(PH_RX.findall(v)), tag_events(v)) for k, v in skeys.items()}
    based = {lg for _, lg, kind in g["items"] if kind != "android-override"}
    supplied = {}                                              # a locale with configuration folders only: what they supply
    for rel, lg, kind in g["items"]:
        if lg == g["source_key"]:
            continue
        tk = repo_scan.load_catalog(scan, rel)
        if tk is None:
            acc["unread"] += 1
            continue
        acc["targets_read"] += 1
        override = kind == "android-override"                  # values-fr-rCA-night: only the entries it supplies count;
        missing = 0 if override else sum(1 for k in skeys if k not in tk)       # the locale's base catalog counts once
        if override and lg not in based:
            supplied.setdefault(lg, set()).update(tk)          # no base catalog: counted once for the locale, below
        extra = sum(1 for k in tk if k not in skeys)
        acc["missing"][lg] += missing
        if not override:
            acc["of"][lg] += len(skeys)                        # every compared target counts, a complete one too
        acc["extra"][lg] += extra
        mine["missing"] += missing
        mine["stale"] += extra
        if extra:
            acc["stale_files"].append(rel)
        ph = html = other = 0
        for k, tv in tk.items():
            s = sph.get(k)
            if s is None or not tv:
                continue
            if frozenset(PH_RX.findall(tv)) != s[0]:
                ph += 1
            if "<" not in tv and not s[1]:
                continue
            tags = tag_events(tv)
            if tags != s[1]:
                if tv.count("<x ") <= sum(1 for x in s[1].elements() if x[1] == "x") and added_html(s[1], tags):
                    html += 1
                else:
                    other += 1        # an inline-tag marker leaked by a tool (<x id>) counts here with the other differences
        for name, n in (("ph", ph), ("html", html), ("other_tag", other)):
            if n:
                acc[name][lg] += n
        if ph or html or other:
            acc["defect_files"].append(rel)
            mine["defect"] += 1
    # the default-resources marker and the language it was given (--source-lang, a code hint) are the source, never an absent target
    for lg, keys in supplied.items():                          # an entry no configuration folder of the locale supplies
        n = sum(1 for k in skeys if k not in keys)
        acc["missing"][lg] += n
        acc["of"][lg] += len(skeys)
        mine["missing"] += n
    for lg in set(acc["scope_langs"]) - set(g["langs"]) - {"*", g["source_key"], g["source_lang"]}:
        acc["missing"][lg] += len(skeys)                       # a whole catalog file of that language is absent
        acc["of"][lg] += len(skeys)
        acc["absent_files"][lg] += 1
        mine["missing"] += len(skeys)
    acc["group_sev"][gi] = ("high" if mine["defect"] else "medium" if mine["stale"] else "low" if mine["missing"] else "ok")


def new_acc(langs):
    return {"scope_langs": langs, "source_keys": 0, "targets_read": 0, "unread": 0, "ambiguous": 0, "plural_one": 0,
            "missing": collections.Counter(), "of": collections.Counter(), "extra": collections.Counter(),
            "absent_files": collections.Counter(),
            "ph": collections.Counter(), "html": collections.Counter(), "other_tag": collections.Counter(),
            "stale_files": [], "defect_files": [], "group_sev": {}}


def harvest(scan, live_dirs):
    """String literals and runtime-built key prefixes in the code of the live scopes, with a time cap (for the unused-key
    estimate). Returns (literals, prefixes, state) where state is `ok` or `time cap`."""
    lits, pre, spent = set(), set(), 0.0
    for rel in scan.files:
        if os.path.splitext(rel)[1].lower() not in repo_scan.UI_EXT | {".ts", ".js", ".mjs", ".cjs"}:
            continue
        if repo_scan.TEST_PATH_RX.search(rel) or scan.package_of(os.path.dirname(rel)) not in live_dirs:
            continue
        text = scan.read(rel, 200000)
        if not text:
            continue
        t0 = time.monotonic()
        lits.update(KEYISH_RX.findall(text))
        if "${" in text or "' +" in text or '" +' in text:
            pre.update(PREFIX_TEMPLATE_RX.findall(text))
            pre.update(PREFIX_CONCAT_RX.findall(text))
        spent += time.monotonic() - t0
        if spent > HARVEST_BUDGET:
            return lits, pre, "time cap"
    return lits, pre, "ok"


def unused_estimate(keys, lits, pre):
    """(no literal reference, under a runtime-built prefix) among source keys: an estimate; the lint's --unused gives the list."""
    n = dyn = 0
    prefixes = tuple(sorted(pre))
    for k in keys:
        base = re.sub(r"_\*$", "", re.sub(r"\[\d+\]$", "", k))
        if base in lits or PLURAL_SUFFIX_RX.sub("", base) in lits:
            continue
        if prefixes and base.startswith(prefixes):
            dyn += 1
            continue
        n += 1
    return n, dyn


def c1_severity(acc):
    if acc["targets_read"] == 0:
        return "unknown"
    if sum(acc["ph"].values()) or sum(acc["html"].values()) or sum(acc["other_tag"].values()):
        return "high"
    if sum(acc["extra"].values()) or acc["plural_one"]:
        return "medium"
    if sum(acc["missing"].values()):
        return "low"
    return "ok"


def place_in_production(acc, prod):
    """Lower a high C1 to medium when every placeholder or tag defect is in a language the scope's production does not ship."""
    defect_langs = set(acc["ph"]) | set(acc["html"]) | set(acc["other_tag"])
    acc["production"] = prod
    acc["reach_production"] = None
    if not prod or not defect_langs:
        return
    acc["reach_production"] = sum(n for k in ("ph", "html", "other_tag") for l, n in acc[k].items() if ship_probe.lang_in(l, prod))
    if acc["severity"] == "high" and not acc["reach_production"]:
        acc["severity"] = "medium"
        acc["staging_only"] = True


def probe_c1(scan, live, ships):
    """Catalog integrity per scope, then one row: missing keys per language (each over its own source keys, whole absent
    files counted), keys the source no longer has, placeholder and tag mismatches as N (html, other), plural-literal-one,
    an unused-key estimate."""
    per, all_keys = [], []
    for sc in live:
        acc = new_acc([l for l in sc["languages"]] + [lg for g in sc["groups"] for lg in g["langs"]])
        for gi, g in enumerate(sc["groups"]):
            compare_group(scan, g, acc, gi)
            if g["source_key"] is not None and g["source_files"]:
                vals = repo_scan.load_catalog(scan, g["source_files"][0]) or {}
                all_keys.extend(vals)
        acc["severity"] = c1_severity(acc)
        place_in_production(acc, ships[sc["dir"]]["production"])
        per.append((sc, acc))
    tot = lambda name: sum(sum(a[name].values()) for _, a in per)          # noqa: E731
    ph, html, other = tot("ph"), tot("html"), tot("other_tag")
    missing, extra = tot("missing"), tot("extra")
    p1 = sum(a["plural_one"] for _, a in per)
    read = sum(a["targets_read"] for _, a in per)
    lits, pre, state = harvest(scan, {sc["dir"] for sc in live})
    unused, dyn = unused_estimate(all_keys, lits, pre) if state == "ok" and all_keys else (None, 0)
    data = {"placeholder": ph, "tag": html + other, "html_in_translation": html, "other_tag": other, "missing": missing,
            "stale": extra, "plural_literal_one": p1, "targets_read": read, "unused_estimate": unused, "unused_dynamic": dyn,
            "unused_withheld": None if unused is not None else ("the code pass was cut by its time cap" if state != "ok" else "no source keys"),
            "scopes": [], "missing_per_language": {}}
    per_lang = {}
    for sc, a in per:                                          # every comparable set and target first, complete ones too...
        for lg in sorted(set(a["of"])):
            cur = per_lang.setdefault(routes.show_locale(lg), {"missing": 0, "of": 0, "absent_files": 0})
            cur["missing"] += a["missing"][lg]
            cur["of"] += a["of"][lg]
            cur["absent_files"] += a["absent_files"][lg]
    data["missing_per_language"] = {lg: c for lg, c in per_lang.items() if c["missing"] or c["absent_files"]}   # ...then the rows
    for sc, a in per:
        data["scopes"].append({"scope": sc["label"], "severity": a["severity"], "placeholder": sum(a["ph"].values()),
                               "html_in_translation": sum(a["html"].values()), "other_tag": sum(a["other_tag"].values()),
                               "stale": sum(a["extra"].values()), "missing": sum(a["missing"].values()),
                               "production_languages": [routes.show_locale(l) for l in a["production"] or []] or None,
                               "reach_production": a["reach_production"], "staging_only": bool(a.get("staging_only")),
                               "defect_languages": sorted(routes.show_locale(l) for l in set(a["ph"]) | set(a["html"]) | set(a["other_tag"]))})
    if read == 0:
        res = "no source and target catalog pair readable offline"
    else:
        res = "%d placeholder mismatch(es), %d tag difference(s) (%d html-in-translation, %d other); %d key(s) the source no " \
              "longer has; %d source key(s) missing in targets; %d plural-literal-one" % (ph, html + other, html, other, extra, missing, p1)
        res += ("; ~%d unused key(s) (estimate; the lint's --unused gives the list)" % unused if unused is not None
                else "; unused keys not estimated (%s)" % data["unused_withheld"])
        for sc, a in per:
            n = sum(sum(a[k].values()) for k in ("ph", "html", "other_tag"))
            if not n:
                continue
            if a["reach_production"] is None:
                res += "; %s: production languages not found, full severity" % sc["label"]
            elif a.get("staging_only"):
                res += "; %s: affects staging/dev only (production ships: %s)" % (
                    sc["label"], ", ".join(routes.show_locale(l) for l in a["production"]))
            else:
                res += "; %s: %d of %d defect(s) reach production (production ships: %s)" % (
                    sc["label"], a["reach_production"], n, ", ".join(routes.show_locale(l) for l in a["production"]))
    sev = worst(a["severity"] for _, a in per)
    locs = sorted({f for _, a in per for f in a["defect_files"] + a["stale_files"]})
    stale = sorted({f for _, a in per for f in a["stale_files"]})
    out = row("C1", sev, res, data, locs)
    # The catalog set the row's finding comes from (internal, removed before output): the first scope at the row's severity,
    # then its worst set, so Do first lints that set and not merely the first one
    for sc, a in per:
        if a["severity"] == sev and sev in ("high", "medium", "low"):
            gi = min(a["group_sev"], key=lambda i: (SEV_ORDER.get(a["group_sev"][i], 9), i), default=None)
            if gi is not None and a["group_sev"][gi] != "ok":
                out["_target"] = (sc["dir"], gi)
            break
    return out, stale


# ---- C2 strings in code ------------------------------------------------------------------------------------------------

def probe_c2(scan, live):
    """Capped regex counts over the UI and script files of the live scopes: literal UI text, concatenation around t(), manual
    plural conditionals. A pointer, not a scan."""
    dirs = {sc["dir"] for sc in live}
    hard = concat = pcond = ui_total = ui_seen = ts_seen = 0
    files = []
    for rel in scan.files:
        ext = os.path.splitext(rel)[1].lower()
        is_layout = ext == ".xml" and "/layout" in rel
        is_ts = ext in (".ts", ".js", ".mjs", ".cjs")
        if (ext not in repo_scan.UI_EXT and not is_layout and not is_ts) or repo_scan.TEST_PATH_RX.search(rel):
            continue
        if scan.package_of(os.path.dirname(rel)) not in dirs:
            continue
        if is_ts:
            ts_seen += 1
            if ts_seen > TS_FILE_CAP:
                continue
        else:
            ui_total += 1
            if ui_total > UI_FILE_CAP:
                continue
            ui_seen += 1
        text = scan.read(rel, 200000)
        if not text:
            continue
        rxs = () if is_ts else ((ANDROID_TEXT,) if is_layout else ((DART_TEXT,) if ext == ".dart" else
                                ((SWIFT_TEXT,) if ext == ".swift" else (JSX_TEXT, ATTR_TEXT))))
        want_t, want_h = T_SIGNAL_RX.search(text) is not None, any(rx.search(text) for rx in rxs)
        n = 0
        if want_t or want_h:
            for line in text.splitlines():
                if want_t and T_CALL_RX.search(line):
                    concat += bool(CONCAT_RX.search(line))
                    pcond += bool(PLURAL_COND_RX.search(line))
                if want_h and not I18N_CALL.search(line) and any(rx.search(line) for rx in rxs):
                    n += 1
        if n:
            hard += n
            files.append(rel)
    total = hard + concat + pcond
    sev = "high" if total >= 50 else "medium" if total >= 10 else "low" if total else "unknown"
    res = ("%d line(s) of literal UI text, %d concatenation(s) around t(), %d manual plural conditional(s)" % (hard, concat, pcond)
           if total else "no cheap signal in %d UI file(s); a pointer, not a scan" % ui_seen)
    capped = []
    if ui_total > UI_FILE_CAP:
        capped.append("the first %d of %d UI files" % (UI_FILE_CAP, ui_total))
    if ts_seen > TS_FILE_CAP:
        capped.append("the first %d of %d script files" % (TS_FILE_CAP, ts_seen))
    if capped:
        res += " [%s]" % "; ".join(capped)
    return row("C2", sev, res, {"hardcoded": hard, "concat": concat, "plural_cond": pcond, "ui_files": ui_seen, "capped": capped},
               files)


# ---- C3 terminology, C4 style and tone ---------------------------------------------------------------------------------

def probe_c3(scan, live):
    gl = [f for f in scan.files if GLOSSARY_RX.search(f.split("/")[-1]) and not repo_scan.classify_locale(f)
          and not repo_scan.TEST_PATH_RX.search(f)]
    terms, seen = collections.Counter(), 0
    for sc in live:
        for g in sc["groups"]:
            for rel in g["source_files"][:1]:
                vals = repo_scan.source_values(scan, rel) or {}
                if rel.lower().endswith((".po", ".pot")):       # a source PO often leaves msgstr empty: its text is the msgid
                    vals = {k: v or k for k, v in vals.items()}
                for v in vals.values():
                    seen += 1
                    if seen > VALUE_CAP:
                        break
                    for t in set(BRAND_RX.findall(v)) | set(MID_CAP_RX.findall(v)) | set(ACRONYM_RX.findall(v)):
                        terms[t] += 1
    brand = sum(1 for c in terms.values() if c >= 2)
    if gl:
        sev, res = "ok", "a glossary file is in the repository; %d brand-like term(s) used twice or more in the source strings" % brand
    else:
        sev = "medium" if brand >= 5 else "low"
        res = "no glossary file in the repository; %d brand-like term(s) used twice or more in the source strings" % brand
    return row("C3", sev, res, {"glossary_files": len(gl), "terms": brand}, gl)


def probe_c4(scan, live):
    found = [f for f in scan.files if not repo_scan.TEST_PATH_RX.search(f) and f.lower().endswith(DOC_EXT) and (
        STYLE_RX.search(f.split("/")[-1]) or (f.lower().startswith("docs/") and f.split("/")[-1].lower().startswith("style")))]
    targets = max([len({lg for g in sc["groups"] for lg in g["targets"] if lg not in ("*", g["source_lang"])}) for sc in live] or [0])
    if found:
        sev, res = "ok", "a style-guide file is in the repository"
    elif targets >= 2:
        sev, res = "medium", "no style-guide file in the repository; %d target languages" % targets
    else:
        sev, res = "low", "no style-guide file in the repository; %d target language(s)" % targets
    return row("C4", sev, res, {"style_files": len(found), "target_languages": targets}, found)


def is_label_like(v):
    """A string a translator cannot place without a note: three words or fewer, no placeholder, not a sentence."""
    v = v.strip()
    if not v or len(v) > 40 or LABEL_BAD.search(v) or not re.search(r"[A-Za-z\u00c0-\u024f]", v) or v[-1] in ".!?":
        return False
    return len(v.split()) <= 3


def source_notes(scan, rel):
    """({key: text} or None, notes or None) of a source catalog. notes is None for a format without note syntax."""
    ext = os.path.splitext(rel)[1].lower()
    if ext not in NOTE_EXT:
        return repo_scan.source_values(scan, rel), None
    text = scan.read(rel, repo_scan.CATALOG_BYTES)
    if text is None:
        return None, None
    try:
        if ext == ".arb":
            obj = repo_scan.json.loads(text)
            notes = sum(1 for k, v in obj.items() if k.startswith("@") and not k.startswith("@@") and isinstance(v, dict)
                        and str(v.get("description") or "").strip())
            return repo_scan.load_catalog(scan, rel), notes
        if ext == ".xcstrings":
            strings = repo_scan.json.loads(text).get("strings") or {}
            return ({k: k for k in strings},
                    sum(1 for v in strings.values() if isinstance(v, dict) and str(v.get("comment") or "").strip()))
    except (ValueError, AttributeError, RecursionError):
        return None, None
    if ext in (".xlf", ".xliff"):
        vals = {"u%d" % i: m.group(1) for i, m in enumerate(re.finditer(r"<source[^>]*>(.*?)</source>", text, re.S))}
        return vals, len(re.findall(r"<note\b", text))
    if ext in (".po", ".pot"):
        vals = repo_scan.load_catalog(scan, rel)       # a source PO often leaves msgstr empty: its text is the msgid
        return ({k: v or k for k, v in vals.items()} if vals else vals,
                sum(1 for blk in re.split(r"\n\s*\n", text) if re.search(r"(?m)^#\.", blk) and "msgid" in blk))
    if ext == ".xml":
        return (repo_scan.load_catalog(scan, rel),
                len(re.findall(r"<!--(?:(?!-->).)*-->\s*<(?:string|plurals|string-array)\b", text, re.S)))
    return (repo_scan.load_catalog(scan, rel),
            len(re.findall(r"(?:/\*(?:(?!\*/).)*\*/|//[^\n]*)[ \t]*\n[ \t]*\"", text, re.S)))


def probe_c5(scan, live):
    n = k = lab = lab_all = 0
    unknown = collections.Counter()
    for sc in live:
        for g in sc["groups"]:
            if g["source_key"] is None or not g["source_files"]:
                continue
            vals, notes = source_notes(scan, g["source_files"][0])
            vals = vals or {}
            labels = sum(1 for v in vals.values() if isinstance(v, str) and is_label_like(v))
            lab_all += labels
            if notes is None:
                unknown[os.path.splitext(g["source_files"][0])[1].lower() or "?"] += 1
                continue
            n, k, lab = n + len(vals), k + notes, lab + labels
    unk = ", ".join("%s x%d" % (e, c) for e, c in sorted(unknown.items()))
    if n == 0:
        sev = "unknown"
        res = "no source catalog in a format with note syntax; notes cannot be counted in repo files (%s)" % (unk or "no source catalog")
    else:
        sev = ("high" if k == 0 and lab >= 20 else "medium" if (lab >= 20 and k < 0.1 * lab) or (k == 0 and n >= 10) else "low")
        res = "%d of %d source string(s) have a translator note in repo files; %d label-like string(s)" % (k, n, lab)
        if unk:
            res += "; formats without note syntax, unknown: %s" % unk
    return row("C5", sev, res, {"strings": n, "notes": k, "notes_scope": "repo files", "label_like": lab, "label_like_all": lab_all,
                                "unknown_formats": dict(unknown)})


def probe_c6(scan):
    """Translation-tool files are recognised by name and never opened: their absence is known, what they hold is not."""
    n = len(scan.tool_files)
    if not n:
        return row("C6", "ok", "no translation-tool file in the repository (recognised by name; none is ever opened)", {"tool_files": 0})
    return row("C6", "unknown", "%d translation-tool file(s) seen by name and never opened" % n, {"tool_files": n})


def ships_for(scan, entries, sc, n_scopes):
    """The language lists that belong to a scope: the files in its folder; root-level ones only when the repository has one scope."""
    own = [e for e in entries if scan.package_of(e["dir"]) == sc["dir"]]
    if n_scopes == 1 and sc["dir"]:
        own += [e for e in entries if scan.package_of(e["dir"]) == ""]
    return ship_probe.summarise_environments(own)


def at(file, line):
    return "%s:%d" % (routes.show_path(file), line)


def probe_c7(live, ships):
    parts, sevs, scopes, files = [], [], [], []
    for sc in live:
        sh = ships[sc["dir"]]
        sevs.append("ok" if sh["entries"] else "unknown")
        files += [e["file"] for e in sh["entries"]]
        by_env = {env: [routes.show_locale(l) for l in langs] for env, langs in sh["by_env"].items()}
        scopes.append({"scope": sc["label"], "production": [routes.show_locale(l) for l in sh["production"] or []] or None,
                       "production_at": [at(f, l) + (" (inherited from .env)" if inh else "") for f, l, inh in sh["production_at"]],
                       "languages_per_environment": by_env,
                       "entries": [{"env": e["env"], "at": at(e["file"], e["line"]), "locales": [routes.show_locale(l) for l in e["locales"]]}
                                   for e in sh["entries"]]})
        s = scopes[-1]
        if s["production"]:
            parts.append("%s: production ships %s (%s)" % (sc["label"], ", ".join(s["production"]), ", ".join(s["production_at"])))
        elif sh["entries"]:
            parts.append("%s: languages per environment: %s; production is not stated" % (sc["label"], "; ".join(
                "%s %s (%s)" % (e["env"], ", ".join(e["locales"]), e["at"]) for e in s["entries"][:4])))
        else:
            parts.append("%s: no language list found" % sc["label"])
    return row("C7", worst(sevs), "; ".join(parts), {"scopes": scopes}, files)


def ci_files(scan):
    return [f for f in scan.files if (f.startswith(CI_DIRS) and f.endswith((".yml", ".yaml"))) or f in CI_FILES]


# the keys whose value is a command: GitHub/Gitea run and uses, GitLab script lists, Azure script/bash/pwsh/powershell steps
CMD_KEY_RX = re.compile(r"^(\s*(?:-\s+)?)(?:run|script|before_script|after_script|commands?|uses|bash|pwsh|powershell)\s*:\s*(.*)$")


def _uncomment(line):
    """A line without its comment: a whole-line `#` or `//` comment is dropped, and a ` #` comment after balanced quotes."""
    if line.lstrip().startswith(("#", "//")):
        return ""
    m = re.search(r"\s#", line)
    while m and (line[:m.start()].count('"') % 2 or line[:m.start()].count("'") % 2):
        m = re.compile(r"\s#").search(line, m.end())
    return line[:m.start()] if m else line


DISABLED_RX = re.compile(r"^(?:enabled\s*:\s*false|if\s*:\s*(?:false|\$\{\{\s*false\s*\}\}))\s*$")


SCALAR_KEY_RX = re.compile(r"^(\s*(?:-\s+)?)[^\s#:-][^:]*:\s*[|>][-+0-9]*\s*$")


def _scalar_lines(lines, ind):
    """The indices of block-scalar content: the lines after `key: |` or `key: >` (any chomping or indent indicator, also as a
    list item) up to the first line at or left of the key's column."""
    out, col = set(), None
    for i, l in enumerate(lines):
        if col is not None and (not l.strip() or ind[i] > col):
            out.add(i)
            continue
        m = SCALAR_KEY_RX.match(l)
        col = len(m.group(1)) if m else None
    return out


def _drop_disabled(lines):
    """YAML lines without the steps and jobs switched off: a list item or a mapping one of whose own keys is `enabled: false`
    (Azure) or `if: false` / `if: ${{ false }}` (GitHub Actions) is dropped whole. A block scalar's lines (a script) are
    never a start or an own key."""
    keep = [True] * len(lines)
    ind = [len(l) - len(l.lstrip()) for l in lines]
    scalar = _scalar_lines(lines, ind)
    for i, l in enumerate(lines):
        s = l.strip()
        if not keep[i] or i in scalar or not (s.startswith("- ") or s.endswith(":")):
            continue
        end = i + 1
        while end < len(lines) and (not lines[end].strip() or ind[end] > ind[i]):
            end += 1
        block = [j for j in range(i + 1, end) if lines[j].strip() and j not in scalar]
        own = min((ind[j] for j in block), default=None)
        keys = [lines[j].strip() for j in block if ind[j] == own and not lines[j].strip().startswith("- ")]
        if s.startswith("- "):
            keys.append(s[2:].strip())
        if any(DISABLED_RX.match(k) for k in keys):
            for j in range(i, end):
                keep[j] = False
    return [l for l, k in zip(lines, keep) if k]


def active_commands(rel, text):
    """What a CI file runs, comments left out: in YAML the values of run, script, before_script, after_script, command(s), uses,
    bash, pwsh and powershell (inline, a block scalar, or a list, its dashes deeper than the key or at its column); other CI
    files (a Jenkinsfile) line by line."""
    lines = [_uncomment(l) for l in text.splitlines()]
    if not rel.lower().endswith((".yml", ".yaml")):
        return "\n".join(l for l in lines if l.strip())
    lines = _drop_disabled(lines)                 # a step or job switched off runs nothing
    out, block = [], None                     # block: (the key's column, whether its value is a block scalar)
    for l in lines:
        if not l.strip():
            continue
        indent = len(l) - len(l.lstrip())
        if block is not None and (indent > block[0] or (indent == block[0] and not block[1] and l.lstrip().startswith("- "))):
            out.append(l.strip())                 # deeper lines; for a list, also `- ` entries at the key's own column
            continue
        block = None
        m = CMD_KEY_RX.match(l)
        if m:
            val = m.group(2).strip()
            if val and not re.fullmatch(r"[|>][-+]?", val):
                out.append(val)
            else:
                block = (len(m.group(1)), bool(val))
    return "\n".join(out)


def probe_c8(scan):
    ci = ci_files(scan)
    texts = {f: active_commands(f, scan.read(f, 300000) or "") for f in ci}     # the commands, never a comment or a name
    checks = [f for f in ci if CATALOG_CHECK_RX.search(texts[f])]
    for rel in scan.files:
        if rel.split("/")[-1] != "package.json" or repo_scan.TEST_PATH_RX.search(rel):
            continue
        try:
            scripts = (repo_scan.json.loads(scan.read(rel, 500000) or "") or {}).get("scripts") or {}
        except (ValueError, AttributeError):
            continue
        for name, cmd in sorted(scripts.items()) if isinstance(scripts, dict) else []:
            if isinstance(cmd, str) and CATALOG_CHECK_RX.search(name + " " + cmd) and any(
                    re.search(r"(?:run|exec|pnpm|yarn|npm|bun|turbo)\b[^\n]*[\s:]%s(?![\w:-])" % re.escape(name), t) for t in texts.values()):
                checks.append(rel)
    checks = sorted(set(checks))
    if checks:
        sev, res = "ok", "%d CI file(s); the catalogs are checked in CI (%s)" % (len(ci), ", ".join(routes.show_path(f) for f in checks[:3]))
    elif ci:
        sev, res = "low", "%d CI file(s); none of them checks the catalogs" % len(ci)
    else:
        sev, res = "unknown", "no CI configuration found"
    return row("C8", sev, res, {"ci_files": len(ci), "catalog_checks": len(checks)}, checks or ci)


def no_skill_for(rows):
    """The fixed sentence of every concern no skill in this set owns that is a finding, and the C6 sentence while C6 is unknown."""
    out = []
    for r in rows:
        c = routes.CONCERN_BY_ID[r["id"]]
        if not c["owners"] and (r["severity"] in ("high", "medium", "low") or (r["id"] == "C6" and r["severity"] == "unknown")):
            out.append({"concern": r["id"], "advice": c["advice"]})
    return out


def run(res):
    """The rows of the health check for the scopes in source-only or translated, and the `stale-targets` flag."""
    live = [sc for sc in res["scopes"] if sc["state"] in ("source-only", "translated")]
    if not live:
        return []
    scan = res["scan"]
    entries = ship_probe.locales_per_environment(scan)
    ships = {sc["dir"]: ships_for(scan, entries, sc, len(res["scopes"])) for sc in live}
    c1, stale = probe_c1(scan, live, ships)
    if stale:
        res["flags"]["stale-targets"] = ["%d target file(s) hold keys the source no longer has" % len(stale)]
    return [c1, probe_c2(scan, live), probe_c3(scan, live), probe_c4(scan, live), probe_c5(scan, live), probe_c6(scan),
            probe_c7(live, ships), probe_c8(scan)]


def do_first(rows, scopes, limit=5):
    """The findings first: severity (high, medium, low), then routes.CONCERN_RANK within a severity; a concern no skill owns
    carries its advice instead of a skill. A package that is not internationalized adds its first hand-off."""
    rank = {c: i for i, c in enumerate(routes.CONCERN_RANK)}
    found = sorted((r for r in rows if r["severity"] in ("high", "medium", "low") and r["id"] in rank),
                   key=lambda r: (SEV_ORDER[r["severity"]], rank[r["id"]]))
    out = []
    for r in found:
        d = {"concern": r["id"], "severity": r["severity"], "skill": r["owners"][0] if r["owners"] else None,
             "why": "%s: %s" % (r["name"], r["result"])}
        if not r["owners"]:
            d["advice"] = routes.CONCERN_BY_ID[r["id"]]["advice"]
        out.append(d)
    for sc in scopes:
        if sc["state"] == "not-internationalized" and not any(d["skill"] == "i18n-scan-patterns" for d in out):
            first = routes.STATE_NEXT["not-internationalized"][0]
            out.append({"concern": None, "severity": None, "skill": first["skill"],
                        "why": "%s is not internationalized: %s" % (sc["label"], first["why"])})
    return out[:limit]
