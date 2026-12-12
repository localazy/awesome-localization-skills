#!/usr/bin/env python3
"""Run with: python3 tests/run.py i18n-extract-glossary  (stdlib only)."""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
FX = os.path.join(HERE, "fixtures")
EXTRACT = os.path.join(SKILL, "scripts", "extract_terms.py")
TO = os.path.join(SKILL, "scripts", "to_localazy.py")


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script, *args], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


APP = os.path.join(FX, "pool-app")


def tree(testcase, files):
    root = tempfile.mkdtemp()
    testcase.addCleanup(shutil.rmtree, root, True)
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))
    return root


def concept(word, texts, roots=6, per=4):
    """Catalog in which `word` is a key-path concept: keys r<i>.<word>_<j> under `roots` different prefixes."""
    cat = {}
    n = 0
    for r in range(roots):
        for j in range(per):
            cat.setdefault("r%d" % r, {})["%s_%d" % (word, j)] = texts[n % len(texts)]
            n += 1
    return cat


def pool(*args, rc_ok=0, detect=False):
    # tiny test catalogs have too few English stop words for the language check: say English unless a test wants the detection
    if not detect and "--source-lang" not in args:
        args = args + ("--source-lang", "en")
    rc, out, err = run(EXTRACT, *args, "--format", "json")
    assert rc == rc_ok, (rc, err)
    return (json.loads(out) if out else None), err


def by_term(data):
    return {c["term"]: c for c in data["candidates"]}


class Pool(unittest.TestCase):
    """The pool of the fixture app (tests/fixtures/pool-app): README, localazy.json with fake keys, code, one catalog."""

    @classmethod
    def setUpClass(cls):
        cls.data, cls.err = pool(APP, "--project-dir", APP, "--limit", "0")
        cls.by = by_term(cls.data)

    def test_golden(self):
        got = [{k: c[k] for k in ("term", "category", "kind", "translateTerm", "caseSensitive", "count")} for c in self.data["candidates"]]
        with open(os.path.join(HERE, "expected-pool.json"), encoding="utf-8") as fh:
            exp = json.load(fh)
        self.assertEqual(got, exp["candidates"])
        self.assertEqual(self.data["excluded"]["count"], exp["excluded_count"])

    def test_everyday_words_are_absent_and_counted_as_excluded(self):
        terms = {c["term"].lower() for c in self.data["candidates"]}
        for bad in ("please", "want", "select", "click", "your", "error", "welcome", "save", "close", "create", "again", "try"):
            self.assertNotIn(bad, terms)
        top = {e["word"]: e["reason"] for e in self.data["excluded"]["top"]}
        self.assertTrue(top["please"].startswith("generic"), top)
        self.assertGreater(self.data["excluded"]["count"], 20)

    def test_all_caps_string_does_not_hide_the_lowercase_term(self):
        # regression (shipped bug): one "UPLOAD ALL" string made the term 'upload' vanish; it must be in the pool as a term, not an acronym
        self.assertEqual(self.by["upload"]["category"], "domain-term")
        self.assertTrue(self.by["upload"]["translateTerm"])
        self.assertNotIn("UPLOAD", self.by)
        self.assertNotIn("ALL", self.by)

    def test_brand_block_comes_first_and_is_keep_untranslated(self):
        cats = [c["category"] for c in self.data["candidates"]]
        self.assertEqual(cats[0], "brand/do-not-translate")
        self.assertEqual(cats[-1], "consistency-group")
        for name in ("Taskwave", "GitHub", "taskwave sync"):
            self.assertFalse(self.by[name]["translateTerm"], name)
            self.assertTrue(self.by[name]["caseSensitive"], name)
        self.assertEqual(self.data["candidates"][0]["term"], "Taskwave")   # seeded from package.json / README / homepage domain
        self.assertEqual(self.by["Taskwave"]["kind"], "seed")
        self.assertEqual(self.by["GitHub"]["kind"], "camelcase")
        self.assertEqual(self.by["GitHub"]["category"], "third-party-name")   # 2 mentions, not seeded: not called a brand
        self.assertEqual(self.by["taskwave sync"]["kind"], "code")

    def test_domain_term_has_evidence_lines_and_an_empty_description(self):
        seat = self.by["seat"]
        self.assertEqual(seat["category"], "domain-term")   # not in the common-English list: rare, so a domain term
        text = " | ".join(seat["evidence"])
        self.assertIn("key path", text)
        self.assertIn("code identifier", text)
        self.assertIn("distinctive", text)
        self.assertEqual(seat["description"], "")
        self.assertIn("seat", seat["note_stub"])

    def test_signal_readme_heading_and_code_identifiers(self):
        text = " | ".join(self.by["upload"]["evidence"])
        self.assertIn("README/docs heading", text)
        self.assertIn("code identifier", text)
        self.assertIn("distinctive", text)

    def test_variant_groups_are_found(self):
        groups = {c["term"]: c for c in self.data["candidates"] if c["category"] == "consistency-group"}
        forms = lambda g: {v["form"] for v in g["variants"]}
        self.assertTrue({"canceled", "cancelled"} <= forms(groups["canceled"]))
        self.assertTrue({"style guide", "styleguide"} <= forms(groups["style guide"]))
        self.assertTrue({"key", "string", "phrase"} <= forms(groups["key"]))
        self.assertEqual(groups["key"]["kind"], "synonym family: unit of translation")

    def test_injection_string_skipped_and_reported(self):
        self.assertNotIn("PWNED", self.by)
        self.assertEqual([s["key"] for s in self.data["suspicious_strings"]], ["hack"])
        self.assertIn("suspicious string skipped", self.err)

    def test_keys_in_localazy_json_are_never_read_or_printed(self):
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--format", "text", "--limit", "0", "--show-excluded", "50")
        self.assertEqual(rc, 0)
        self.assertNotIn("zz-fixture", out + err)
        self.assertNotIn("do-not-print", out + err)

    def test_deterministic(self):
        a = run(EXTRACT, APP, "--project-dir", APP)
        b = run(EXTRACT, APP, "--project-dir", APP)
        self.assertEqual(a[1], b[1])
        self.assertEqual(a[2], b[2])

    def test_no_project_signals_flag_is_catalog_only(self):
        data, _ = pool(APP, "--no-project-signals", "--limit", "0")
        self.assertEqual(data["project_signals"]["code_files"], 0)
        text = " | ".join(by_term(data)["upload"]["evidence"]) if "upload" in by_term(data) else ""
        self.assertNotIn("code identifier", text)

    def test_limit_and_zero(self):
        short, err = pool(APP, "--project-dir", APP, "--limit", "4")
        self.assertLessEqual(len([c for c in short["candidates"] if c["category"] not in ("acronym", "consistency-group")]), 4)   # acronyms and groups are extra
        self.assertEqual(short["total_candidates"], len(self.data["candidates"]))
        self.assertIn("showing", err)

    def test_include_and_exclude(self):
        data, _ = pool(APP, "--project-dir", APP, "--limit", "0", "--include", "please", "--exclude", "upload", "--brands", "Wavey")
        b = by_term(data)
        self.assertIn("please", b)
        self.assertIn("included by the agent (--include)", b["please"]["evidence"])
        self.assertNotIn("upload", b)

    def test_csv_columns_and_empty_description(self):
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--format", "csv")
        self.assertEqual(rc, 0)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(list(rows[0].keys()), ["term", "category", "count", "kind", "translateTerm", "caseSensitive", "existing",
                                               "approved", "description", "note_stub", "evidence", "examples"])
        self.assertTrue(all(r["description"] == "" and r["approved"] == "" for r in rows))
        self.assertTrue(all(r["note_stub"] for r in rows))

    def test_text_format_shows_categories_and_evidence(self):
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--format", "text", "--show-excluded", "5")
        self.assertIn("== brand/do-not-translate ==", out)
        self.assertIn("== consistency-group ==", out)
        self.assertIn("excluded:", err)
        self.assertIn("excluded as generic", err)

    def test_existing_marks_rows_with_the_servers_identity_rule(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        ex = os.path.join(d, "ex.json")
        json.dump({"glossaries": [{"id": "a", "exactMatch": False, "term": [{"lang": "en", "term": "seat"}]}]}, open(ex, "w"))
        b = by_term(pool(APP, "--project-dir", APP, "--limit", "0", "--existing", ex)[0])
        self.assertFalse(b["seat"]["existing"])          # a substring term does not block a whole-word term
        json.dump({"glossaries": [{"id": "a", "term": [{"lang": "en", "term": "Seat"}]}]}, open(ex, "w"))
        b = by_term(pool(APP, "--project-dir", APP, "--limit", "0", "--existing", ex)[0])
        self.assertTrue(b["seat"]["existing"])
        self.assertTrue(by_term(pool(APP, "--project-dir", APP, "--limit", "0", "--existing", os.path.join(FX, "existing-api.json"))[0])["GitHub"]["existing"])
        self.assertTrue(by_term(pool(APP, "--project-dir", APP, "--limit", "0", "--existing", os.path.join(FX, "existing-glossary.json"))[0])["Taskwave"]["existing"])

    def test_pool_csv_feeds_the_exporter_and_never_pushes_the_stub(self):
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--format", "csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        for r in rows:
            if r["term"] in ("Taskwave", "seat"):
                r["approved"] = "yes"
        r0 = rows[0]
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "pool.csv")
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(r0.keys()), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        rc, out, err = run(TO, path, "--format", "api", "--source-lang", "en")
        self.assertEqual(rc, 0, err)
        bodies = json.loads(out)["requests"]
        self.assertEqual({b["term"][0]["term"] for b in bodies}, {"Taskwave", "seat"})
        self.assertNotIn("description", bodies[0])               # empty description is omitted; the stub is not copied
        self.assertNotIn("special sense", out)
        self.assertIn("no description", err)
        tw = next(b for b in bodies if b["term"][0]["term"] == "Taskwave")
        self.assertFalse(tw["translateTerm"])
        self.assertTrue(tw["caseSensitive"])
        self.assertIs(tw["exactMatch"], True)


class Signals(unittest.TestCase):
    """One fixture per signal."""

    def test_a_translation_tools_config_marks_an_integration_not_the_apps_own_brand(self):
        # a customer's localazy.json says the app uses Localazy, not that Localazy is the app: no seed from the file name,
        # none from its domain in the strings, and a third-party row kept as-is
        root = tree(self, {
            "localazy.json": '{"upload": {"files": "en.json"}}',
            "en.json": {"a": {"x": "Thanks for using Localazy today"}, "b": {"y": "Open https://localazy.com/p/demo now"},
                        "c": {"z": "Run the localazy upload command"}},
        })
        data, _ = pool(root, "--project-dir", root, "--min-count", "1")
        self.assertNotIn("Localazy", data["project_signals"]["seeded_names"])
        row = by_term(data)["Localazy"]
        self.assertEqual(row["category"], "third-party-name")
        self.assertIn("the project integrates it (localazy.json)", " ".join(row["evidence"]))
        self.assertFalse(row["translateTerm"])
        self.assertTrue(row["caseSensitive"])
        self.assertNotIn("localazy", {c["term"] for c in data["candidates"] if c["translateTerm"]})

    def test_an_empty_config_and_one_mention_seed_no_own_name(self):
        # the review's repro: an empty localazy.json and one entry about the integration
        root = tree(self, {"localazy.json": "{}", "locales/en.json": {"about": "Translations are managed with our Localazy integration"}})
        data, _ = pool(os.path.join(root, "locales", "en.json"), "--project-dir", root, "--min-count", "1")
        self.assertEqual(data["project_signals"]["seeded_names"], [])
        self.assertNotIn("brand/do-not-translate", {r["category"] for r in data["candidates"] if r["term"] == "Localazy"})
        # a seed from independent evidence still holds: Localazy's own package.json names it
        root = tree(self, {"localazy.json": "{}", "package.json": '{"name": "localazy"}',
                           "locales/en.json": {"about": "Translations are managed with Localazy"}})
        data, _ = pool(os.path.join(root, "locales", "en.json"), "--project-dir", root, "--min-count", "1")
        self.assertEqual([s.lower() for s in data["project_signals"]["seeded_names"]], ["localazy"])

    def test_brand_seed_from_domain_name_and_package_json(self):
        root = tree(self, {
            "package.json": '{"name": "@acme/zorbo-app"}',
            "en.json": {"a": {"x": "Zorbo keeps notes"}, "b": {"y": "Ask Zorbo anything"}, "c": {"z": "See https://acme-labs.io/help"}},
        })
        b = by_term(pool(root, "--project-dir", root, "--min-count", "1")[0])
        self.assertEqual(b["Zorbo"]["kind"], "seed")
        self.assertIn("package.json", " ".join(b["Zorbo"]["evidence"]))

    def test_brands_flag_seeds_a_name(self):
        root = tree(self, {"en.json": {"a": {"x": "Welcome to Quillpad now"}, "b": {"y": "Quillpad is ready"}}})
        b = by_term(pool(root, "--no-project-signals", "--brands", "Quillpad")[0])
        self.assertEqual(b["Quillpad"]["kind"], "seed")
        self.assertFalse(b["Quillpad"]["translateTerm"])

    def test_key_path_signal_needs_spread_over_key_prefixes(self):
        # 'webhook' is a key-path concept under several prefixes; 'kyoto' only under one prefix (content data)
        cat = concept("webhook", ["Add a webhook", "Test it now", "The hook failed", "Read about every webhook"], roots=4, per=2)
        for i in range(8):
            cat.setdefault("destinations", {})["kyoto_%d" % i] = "Visit the kyoto temple %d" % i
        b = by_term(pool(tree(self, {"en.json": cat}), "--no-project-signals")[0])
        self.assertIn("webhook", b)
        self.assertIn("key path", " ".join(b["webhook"]["evidence"]))
        self.assertNotIn("kyoto", b)

    def test_nothing_enters_on_frequency_alone(self):
        # 'okay' x60 in plain strings with no identifier evidence: frequent, everyday, not a term
        root = tree(self, {"en.json": {"k%d" % i: "okay then %d" % i for i in range(60)}})
        data, _ = pool(root, "--no-project-signals", "--limit", "0")
        self.assertNotIn("okay", {c["term"] for c in data["candidates"]})

    def test_collocation_phrase_with_key_path_evidence(self):
        cat = concept("translation_memory", ["Translation memory", "Your translation memory is empty", "Search the translation memory",
                                             "Reuse translation memory matches"], roots=3, per=2)
        b = by_term(pool(tree(self, {"en.json": cat}), "--no-project-signals")[0])
        self.assertIn("translation memory", b)
        self.assertEqual(b["translation memory"]["kind"], "phrase")
        self.assertIn("key path", " ".join(b["translation memory"]["evidence"]))

    def test_noun_and_verb_use_is_flagged_as_sense_sensitive(self):
        texts = ["Plan your sprint", "Plan the release", "Your plan renews monthly", "The plan includes ten seats", "Upgrade your plan",
                 "Plan a new board", "Cancel the plan", "Upgrade now", "Ten seats included", "Renews monthly"]
        files = {"en.json": concept("plan", texts, roots=6, per=4)}
        for i in range(12):
            files["src/plan%d.ts" % i] = "export const plan%d = %d; export function planFor%d() {}" % (i, i, i)
        root = self.tree = tree(self, files)
        b = by_term(pool(root, "--project-dir", root)[0])
        self.assertIn("plan", b)
        self.assertEqual(b["plan"]["category"], "special-sense")
        self.assertIn("sense-sensitive", " ".join(b["plan"]["evidence"]))
        self.assertIn("denser here than its rank predicts", " ".join(b["plan"]["evidence"]))
        self.assertIn("special sense", b["plan"]["note_stub"])
        self.assertGreaterEqual(b["plan"]["senses"]["verb"], 2)
        self.assertGreaterEqual(b["plan"]["senses"]["noun"], 2)

    def test_acronyms_and_code_tokens_are_do_not_translate(self):
        cat = {"a": {"x": "Use the CDN for assets"}, "b": {"y": "Serve it over the CDN"}, "c": {"z": "Run `npm run build` first"},
               "d": {"w": "Set --dry-run and API_TOKEN"}}
        b = by_term(pool(tree(self, {"en.json": cat}), "--no-project-signals", "--min-count", "1")[0])
        for t in ("CDN", "npm run build", "--dry-run", "API_TOKEN"):
            self.assertIn(t, b)
            self.assertFalse(b[t]["translateTerm"])

    def test_accents_fold_into_one_brand(self):
        cat = {"a": {"x": "Catch a Pokémon now"}, "b": {"y": "Every Pokémon evolves"}, "c": {"z": "The Pokemon cave"}}
        b = by_term(pool(tree(self, {"en.json": cat}), "--no-project-signals", "--min-count", "1")[0])
        brandish = [t for t in b if t.lower().startswith("pok")]
        self.assertEqual(len(brandish), 1, brandish)

    def test_spelling_variant_groups(self):
        cat = {"a": {"x": "E-mail us"}, "b": {"y": "Send an email"}, "c": {"z": "Your email address"}, "d": {"w": "Another e-mail"},
               "e": {"v": "Set up the pre-translate step"}, "f": {"u": "Pretranslate files"}, "g": {"t": "Pre-translate now"}, "h": {"s": "Run pretranslate again"}}
        data, _ = pool(tree(self, {"en.json": cat}), "--no-project-signals", "--limit", "0")
        groups = {tuple(sorted(v["form"] for v in c["variants"])): c for c in data["candidates"] if c["category"] == "consistency-group"}
        self.assertIn(("e-mail", "email"), groups)
        self.assertTrue(any({"pre-translate", "pretranslate"} <= set(k) for k in groups), list(groups))

    def test_apostrophe_typography_is_not_a_variant_group(self):
        cat = {"a": {"x": "We couldn't save"}, "b": {"y": "It couldn’t load"}, "c": {"z": "Couldn't send"}, "d": {"w": "Couldn’t open"}}
        data, _ = pool(tree(self, {"en.json": cat}), "--no-project-signals", "--limit", "0")
        self.assertFalse([c for c in data["candidates"] if c["category"] == "consistency-group"])

    def test_po_explicit_ids_use_the_msgstr_as_text(self):
        po = 'msgid ""\nmsgstr ""\n\nmsgid "Welcome.title"\nmsgstr "Welcome to Zorbo"\n\nmsgid "Hello.body"\nmsgstr "Ask Zorbo"\n'
        root = tree(self, {"en.po": po})
        data, _ = pool(root, "--no-project-signals", "--min-count", "1", "--brands", "Zorbo")
        self.assertEqual(data["strings_scanned"], 2)
        self.assertNotIn("Welcome.title", {c["term"] for c in data["candidates"]})
        self.assertIn("Zorbo", by_term(data))


class SourceLanguage(unittest.TestCase):
    def test_pseudo_locale_source_counts_as_english(self):
        cat = concept("upload", ["Upload the glossary", "Retry it", "Start again please", "Upload a file", "Something failed"], roots=4, per=2)
        root = tree(self, {"xxa.json": cat, "en.json": {"u": {"a": "x"}}, "cs.json": {"u": {"a": "y"}}})
        data, err = pool(root, "--source-lang", "xxa", "--no-project-signals")
        self.assertEqual(data["source_language_mode"], "english")
        self.assertIn("upload", by_term(data))

    def test_non_english_source_uses_language_independent_signals_only(self):
        cat = {"a": {"x": "Wir senden Ihre Dateien an GitHub und DeepL"}, "b": {"y": "Starten Sie die Synchronisation mit GitHub"},
               "c": {"z": "Der Warenkorb ist leer"}, "d": {"w": "Der Warenkorb wird geleert"}, "e": {"v": "Dateien hochladen"}}
        root = tree(self, {"de.json": cat})
        data, err = pool(root, "--source-lang", "de", "--no-project-signals", "--min-count", "1")
        self.assertEqual(data["source_language_mode"], "language-independent")
        self.assertIn("language-independent", err)
        terms = {c["term"] for c in data["candidates"]}
        self.assertTrue({"GitHub", "DeepL"} <= terms)
        self.assertFalse({"Warenkorb", "warenkorb", "Dateien", "dateien"} & terms)

    def test_non_english_text_without_a_flag_is_detected(self):
        cat = {"k%d" % i: "Der Benutzer sieht das Konto und die Einstellungen für die Gruppe %d" % i for i in range(20)}
        data, err = pool(tree(self, {"en.json": cat}), "--no-project-signals", detect=True)
        self.assertEqual(data["source_language_mode"], "language-independent")
        self.assertIn("does not look English", err)

    def test_loanword_kept_in_key_paths_is_a_domain_term_in_other_languages(self):
        cat = concept("upload", ["Upload starten", "Upload fertig", "Upload abbrechen", "Upload wiederholen"], roots=3, per=2)
        data, _ = pool(tree(self, {"de.json": cat}), "--source-lang", "de", "--no-project-signals")
        b = by_term(data)
        self.assertIn("upload", b)
        self.assertIn("loanword", " ".join(b["upload"]["evidence"]))


class Misc(unittest.TestCase):
    def test_wordlists_ship_with_provenance(self):
        with open(os.path.join(SKILL, "references", "common-words.txt"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Provenance: AUTHORED", text)
        words = [w for line in text.splitlines() if not line.startswith("#") for w in line.split()]
        self.assertGreater(len(words), 2500)
        self.assertEqual(len(words), len(set(words)))
        stop = open(os.path.join(SKILL, "references", "ui-stoplist.txt"), encoding="utf-8").read()
        for w in ("please", "want", "select", "click", "your", "error", "success", "welcome"):
            self.assertIn(w, stop.split())
        self.assertNotIn("upload", words)   # domain words carry the signal: they must not be in the common list

    def test_zero_candidates_hints_min_count(self):
        root = tree(self, {"en.json": {"a": "Hello", "b": "Goodbye"}})
        rc, out, err = run(EXTRACT, root, "--format", "csv", "--no-project-signals")
        self.assertEqual(rc, 0)
        self.assertIn("--min-count 1", err)

    def test_exit_codes(self):
        self.assertEqual(run(EXTRACT, os.path.join(FX, "nothing.bin"))[0], 3)
        self.assertEqual(run(EXTRACT)[0], 2)
        self.assertEqual(run(EXTRACT, "--help")[0], 0)
        self.assertEqual(run(EXTRACT, APP, "--limit", "-1")[0], 2)

    def test_other_formats_are_read(self):
        # PO msgids, Android XML and docs read as sources; --include shows the word passed the loader
        for name in ("messages.po", "strings.xml"):
            data, _ = pool(os.path.join(FX, name), "--include", "invoice", "--no-project-signals")
            self.assertIn("invoice", by_term(data), name)
        data, _ = pool(os.path.join(FX, "docs.md"), "--no-project-signals", "--min-count", "1", "--brands", "Localazy")
        self.assertTrue({"Localazy", "GitHub"} <= set(by_term(data)))

def names_catalog(extra=None, own=(), keys_for=()):
    """Catalog with `own` capitalised names repeated in 6 strings each (own-name evidence) and optional extra entries."""
    cat = {}
    for n in own:
        for i in range(6):
            cat.setdefault("n_%s" % n.lower(), {})["t%d" % i] = "Connect your store to %s today and sync %d items" % (n, i)
    for k, v in (extra or {}).items():
        cat[k] = v
    return cat


class AcronymsNamesAndReviewTable(unittest.TestCase):
    """Acronym block, evidence-based names, third-party names, concept-family members, the md review table."""

    def test_acronyms_with_key_path_evidence_form_their_own_block_and_outrank_name_guesses(self):
        own = ["Alpha%s" % x for x in "wxyz"] + ["Bravo%s" % x for x in "wxyz"] + ["Delta%s" % x for x in "wxyz"]
        extra = {"cdn": {"title": "Serve files through the CDN", "hint": "The CDN is fast"},
                 "net": {"cdn_a": "Purge the CDN cache", "cdn_b": "CDN usage this month"},
                 "x": {"zip": "Download a ZIP archive"}}
        data, _ = pool(tree(self, {"en.json": names_catalog(extra, own)}), "--no-project-signals", "--limit", "20")
        b = by_term(data)
        self.assertEqual(b["CDN"]["category"], "acronym")
        self.assertFalse(b["CDN"]["translateTerm"])
        order = [c["term"] for c in data["candidates"]]
        self.assertLess(order.index("CDN"), 12)   # inside the shortlist although 12 own names compete for the name cap
        self.assertIn("key path", " ".join(b["CDN"]["evidence"]))
        self.assertTrue([c for c in data["candidates"] if c["category"] == "brand/do-not-translate"])
        if "ZIP" in b:
            self.assertLess(order.index("CDN"), order.index("ZIP"))   # key-path evidence outranks a bare mention

    def test_single_capitalised_mention_is_a_third_party_name_not_a_brand(self):
        extra = {"zendesk": {"x": "Send tickets to Zendesk automatically"}, "login": {"google": "Sign in with Google"}}
        own = ["Autopilot"]
        data, _ = pool(tree(self, {"en.json": names_catalog(extra, own)}), "--no-project-signals", "--min-count", "1", "--limit", "20")
        b = by_term(data)
        self.assertEqual(b["Autopilot"]["category"], "brand/do-not-translate")
        for n in ("Zendesk", "Google"):
            self.assertEqual(b[n]["category"], "third-party-name", n)
            self.assertFalse(b[n]["translateTerm"])
            self.assertIn("no sign it is this app's own name", " ".join(b[n]["evidence"]))
        order = [c["term"] for c in data["candidates"]]
        self.assertLess(order.index("Autopilot"), order.index("Zendesk"))   # own names rank before third-party names

    def test_third_party_block_is_capped_small(self):
        names = ["Vexora", "Quiblet", "Narwix", "Plomber", "Zentrio", "Marbelo", "Tavrex", "Okonto", "Brindle", "Yarrowel", "Kestrix", "Dumbrel"]
        extra = {"i%d" % i: {"x": "Import from %s now" % n} for i, n in enumerate(names)}
        data, _ = pool(tree(self, {"en.json": names_catalog(extra, ())}), "--no-project-signals", "--min-count", "1", "--limit", "40")
        third = [c for c in data["candidates"] if c["category"] == "third-party-name"]
        self.assertLessEqual(len(third), 4)   # 8% of 40, at least 3

    def test_brand_needs_evidence_seed_repetition_or_key_paths(self):
        root = tree(self, {"package.json": '{"name": "zorbo-app"}',
                           "en.json": {"a": {"x": "Welcome to Zorbo today"}, "b": {"y": "Ask Quillix about it"}, "c": {"z": "Tell Quillix now"}}})
        b = by_term(pool(root, "--project-dir", root, "--min-count", "1")[0])
        self.assertEqual(b["Zorbo"]["category"], "brand/do-not-translate")      # seeded from package.json
        self.assertEqual(b["Quillix"]["category"], "third-party-name")          # two capitalised mentions, nothing else
        b2 = by_term(pool(tree(self, {"en.json": names_catalog({}, ["Quillix"])}), "--no-project-signals")[0])
        self.assertEqual(b2["Quillix"]["category"], "brand/do-not-translate")   # six strings: repeated use

    def test_concept_family_members_keep_a_row_even_when_common(self):
        texts = ["Edit the string and the key", "Each phrase has a key", "Copy the string", "Add a phrase", "Delete the key",
                 "Rename the string", "Open the key", "Share the phrase"]
        cat = {}
        for w in ("string", "phrase", "key"):
            for r, d in concept(w, texts, roots=4, per=3).items():
                cat["%s_%s" % (w, r)] = d
        data, _ = pool(tree(self, {"en.json": cat}), "--no-project-signals", "--limit", "0")
        b = {c["term"]: c for c in data["candidates"] if c["category"] != "consistency-group"}
        for w in ("string", "key", "phrase"):
            self.assertIn(w, b, w)
            self.assertIn("member of the consistency group", " ".join(b[w]["evidence"]))
        self.assertNotIn("user", b)   # stoplisted words never get a member row
        self.assertTrue([c for c in data["candidates"] if c["category"] == "consistency-group"])

    def test_one_key_path_and_two_uses_do_not_make_a_term(self):
        # a lower gate (a key-path segment seen twice) was tried and dropped: it added many pool rows and no real
        # term; content ids (pokemon.entei.name) and nutrient names rode in on it. Spread over key prefixes still decides.
        cat = {"quorbit": {"title": "The quorbit panel", "hint": "Open the quorbit view"}, "other": {"a": "Nothing else here at all"}}
        self.assertNotIn("quorbit", by_term(pool(tree(self, {"en.json": cat}), "--no-project-signals")[0]))
        cat3 = {"a": {"x": "The quorbit panel"}, "b": {"y": "Open the quorbit view"}}
        self.assertNotIn("quorbit", by_term(pool(tree(self, {"en.json": cat3}), "--no-project-signals")[0]))
        self.assertIn("quorbit", by_term(pool(tree(self, {"en.json": concept("quorbit", ["The quorbit panel", "Open the quorbit view"], roots=6, per=3)}),
                                              "--no-project-signals")[0]))   # spread over six prefixes does

    def test_generic_nouns_and_words_never_appear(self):
        texts = ["Please select a file", "Your request needs access", "Choose a language", "We want your file", "Request access to the file"]
        cat = {}
        for w in ("file", "language", "access", "request", "please", "want", "select"):
            cat.update(concept(w, texts, roots=5, per=3))
        data, _ = pool(tree(self, {"en.json": cat}), "--no-project-signals", "--limit", "0")
        terms = {c["term"].lower() for c in data["candidates"]}
        for w in ("file", "language", "access", "request", "please", "want", "select"):
            self.assertNotIn(w, terms, w)

    def test_md_format_is_the_review_table_with_judge_checklist(self):
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "md")
        self.assertEqual(rc, 0, err)
        self.assertIn("| # | Term | Category | Proposed | Evidence | Note", out)
        self.assertIn("| Taskwave | own brand/product | keep as-is |", out)
        self.assertIn("Left out as generic:", out)
        self.assertIn("Notable exclusions:", out)
        self.assertIn("## Consistency groups needing a decision", out)
        self.assertIn("## Judge checklist", out)
        self.assertIn("TODO:", out)
        self.assertIn("never waits", out.replace("this step never waits for answers", "never waits"))

    def test_md_top_limits_the_table(self):
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "md", "--top", "3")
        rows = [l for l in out.splitlines() if l.startswith("| ") and l.split("|")[1].strip().isdigit()]
        self.assertLessEqual(len([l for l in rows if "acronym to keep" not in l]), 3)


CHECK = os.path.join(SKILL, "scripts", "check_report.py")
RENDER = os.path.join(SKILL, "scripts", "render_report.py")
DROP_TERMS = {"upload", "github"}


def fill_worksheet(text, drop=DROP_TERMS, same_note=False, skip_row=None, leave_todo=None):
    """Complete a worksheet the way a judging agent would: a decision and own words on every row (the test's wording is synthetic)."""
    out, n = [], 0
    for ln in text.splitlines():
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if ln.startswith("|") and len(c) == 8 and c[0].isdigit():
            n += 1
            if skip_row and c[1].lower() == skip_row:
                continue
            term, cat = c[1], c[2]
            if term.lower() in drop:
                c[4], c[5], c[6], c[7] = "drop", "-", "-", "a content word of this fixture, an everyday noun (%s)" % term
            else:
                c[4] = "keep"
                c[5] = "what %s means in this app, row %d, and what a translator would wrongly pick" % (term, n)
                c[6] = ("pick: " + term.split(" / ")[0]) if "consistency" in cat else ("keep as-is" if cat.split()[0] in ("own", "acronym", "third-party") else "translate")
                c[7] = "Same text on every row, a long enough guidance line" if same_note else "Guidance %d for translators about %s: render it consistently" % (n, term)
            if leave_todo and c[1].lower() == leave_todo:
                c[7] = "TODO"
            ln = "| " + " | ".join(c) + " |"
        out.append(ln)
    return "\n".join(out) + "\n"


class ReportContract(unittest.TestCase):
    """A passing report is a judged one: worksheet complete, kept terms with real notes, dropped terms with reasons, a decision for every group,
    every acronym and name accounted for. '150 candidates found', or the tool's own table with TODO notes, is a failed report."""

    def md(self):
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "md")
        return out

    def setUp(self):
        root = tree(self, {})
        self.root = root
        self.pj = os.path.join(root, "pool.json")
        self.ws = os.path.join(root, "judge-worksheet.md")
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "json", "--worksheet", self.ws)
        with open(self.pj, "w", encoding="utf-8") as fh:
            fh.write(out)
        with open(self.ws, encoding="utf-8") as fh:
            self.ws_blank = fh.read()
        self.pooldata = json.loads(out)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def full(self, **kw):
        """worksheet filled, report rendered from it: returns (worksheet path, report text)."""
        ws = self.write("done.md", fill_worksheet(self.ws_blank, **kw))
        rc, out, err = run(RENDER, ws, "--pool", self.pj, "--assumptions", "Assumptions: a task app, source en, own name Taskwave.")
        self.assertEqual(rc, 0, err)
        return ws, out

    def check(self, report, ws=None, *args):
        rep = self.write("report.md", report)
        extra = ["--worksheet", ws] if ws else []
        return run(CHECK, rep, "--pool", self.pj, *extra, *args)

    def test_counts_only_fails(self):
        rc, out, _ = self.check("150 candidates found. Localazy, ShareTM and DeepL are brands.")
        self.assertEqual(rc, 1)
        self.assertIn("no review table", out)

    def test_a_pasted_tool_table_fails_on_every_count(self):
        """A report that pastes the tool's table (TODO notes), judges nothing and drops acronyms and groups fails."""
        rc, out, _ = self.check(self.md())
        self.assertEqual(rc, 1)
        self.assertIn("TODO or placeholder", out)
        self.assertIn("no judge worksheet", out)
        self.assertIn("dropped terms: 0 with a reason", out)

    def test_pipeline_worksheet_to_report_passes(self):
        ws, report = self.full()
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS", out)
        self.assertIn("upload: ", report)   # the dropped row and its reason

    def test_worksheet_alone_passes_and_blank_one_fails(self):
        ws, _ = self.full()
        self.assertEqual(run(CHECK, "--worksheet", ws, "--pool", self.pj)[0], 0)
        rc, out, _ = run(CHECK, "--worksheet", self.ws, "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertIn("no Keep/Drop decision", out)
        self.assertIn("TODO or placeholder cell", out)

    def test_render_refuses_an_unfinished_worksheet(self):
        rc, out, err = run(RENDER, self.ws, "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("not finished", err)

    def test_a_missing_worksheet_row_is_named(self):
        ws = self.write("missing.md", fill_worksheet(self.ws_blank, skip_row="cdn"))
        rc, out, _ = run(CHECK, "--worksheet", ws, "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertIn("not accounted for", out)
        self.assertIn("CDN", out)

    def test_a_todo_note_in_the_worksheet_fails(self):
        ws = self.write("todo.md", fill_worksheet(self.ws_blank, leave_todo="seat"))
        rc, out, _ = run(CHECK, "--worksheet", ws, "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertIn("seat", out)

    def test_copy_pasted_notes_fail(self):
        ws = self.write("same.md", fill_worksheet(self.ws_blank, same_note=True))
        rc, out, _ = run(CHECK, "--worksheet", ws, "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertIn("same note text", out)

    def test_script_stub_and_short_notes_fail(self):
        text = fill_worksheet(self.ws_blank).replace("Guidance 1 for translators about Taskwave: render it consistently", "Name or token that stays as written")
        rc, out, _ = run(CHECK, "--worksheet", self.write("stub.md", text), "--pool", self.pj)
        self.assertEqual(rc, 1)
        self.assertIn("Taskwave", out)

    def test_one_todo_cell_in_the_report_fails(self):
        ws, report = self.full()
        lines = report.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith("| 1 |"))
        cells = lines[i].split("|")
        cells[-2] = " TODO: write this "
        lines[i] = "|".join(cells)
        rc, out, _ = self.check("\n".join(lines), ws)
        self.assertEqual(rc, 1)
        self.assertIn("TODO or placeholder", out)

    def test_short_report_note_fails(self):
        ws, report = self.full()
        lines = report.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith("| 1 |"))
        cells = lines[i].split("|")
        cells[-2] = " ok "
        lines[i] = "|".join(cells)
        rc, out, _ = self.check("\n".join(lines), ws)
        self.assertEqual(rc, 1)
        self.assertIn("too short", out)

    def test_group_without_a_decision_row_is_named(self):
        ws, report = self.full()
        report = "\n".join(l for l in report.splitlines() if not l.startswith("| style guide") and "styleguide" not in l)
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 1)
        self.assertIn("consistency group", out)
        self.assertIn("style guide", out)

    def test_group_without_a_pick_fails(self):
        ws, report = self.full()
        report = report.replace("pick: key", "x").replace("Guidance", "Text")
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 1)
        self.assertIn("consistency group", out)

    def test_missing_acronym_rows_are_named(self):
        ws, report = self.full()
        report = "\n".join(l for l in report.splitlines() if "| CDN |" not in l and "| OTA |" not in l)
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 1)
        self.assertIn("acronym", out)
        self.assertIn("CDN", out)

    def test_missing_brand_row_is_named(self):
        ws, report = self.full()
        report = "\n".join(l for l in report.splitlines() if "| Taskwave |" not in l)
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 1)
        self.assertIn("brand", out)
        self.assertIn("Taskwave", out)

    def test_dropped_terms_need_reasons(self):
        ws, report = self.full(drop=DROP_TERMS | {"seat"})
        stripped = "\n".join(l for l in report.splitlines() if not l.startswith("- "))
        rc, out, _ = self.check(stripped, ws)
        self.assertEqual(rc, 1)
        self.assertIn("dropped terms", out)

    def test_report_must_quote_the_worksheet(self):
        ws, report = self.full()
        report = "\n".join(l for l in report.splitlines() if "| seat |" not in l)
        rc, out, _ = self.check(report, ws)
        self.assertEqual(rc, 1)
        self.assertIn("missing from the report", out)

    def test_too_few_rows_fails(self):
        ws, report = self.full()
        rc, out, _ = self.check(report, ws, "--min-rows", "400")
        self.assertEqual(rc, 0)   # a pool smaller than the minimum lowers it
        rep = self.write("r2.md", "# Report\n\n| Term | Category | Proposed | Evidence | Note |\n|---|---|---|---|---|\n| a | b | keep | c | a real note of enough length here |\n\nLeft out as generic: 3\n")
        rc, out, _ = run(CHECK, rep, "--lenient", "--min-rows", "5")
        self.assertEqual(rc, 1)
        self.assertIn("at least 5 are needed", out)

    def test_lenient_still_fails_on_a_todo_cell_but_not_on_missing_worksheet(self):
        ws, report = self.full()
        rc, out, _ = run(CHECK, self.write("l.md", report), "--pool", self.pj, "--lenient")
        self.assertEqual(rc, 0, out)
        rc, out, _ = run(CHECK, self.write("l2.md", self.md()), "--pool", self.pj, "--lenient")
        self.assertEqual(rc, 1)
        self.assertIn("TODO", out)

    def test_exit_code_2_on_missing_file(self):
        self.assertEqual(run(CHECK, os.path.join(FX, "does-not-exist.md"))[0], 2)
        self.assertEqual(run(CHECK)[0], 2)


class ShortlistBlocks(unittest.TestCase):
    """Every acronym with evidence and every group is shown whatever --limit says; app nouns are not third-party names."""

    def test_acronym_block_is_not_subject_to_limit(self):
        data, _ = pool(APP, "--project-dir", APP, "--limit", "3")
        terms = {c["term"] for c in data["candidates"]}
        self.assertTrue({"CDN", "OTA"} <= terms, terms)
        self.assertTrue({c["term"] for c in data["candidates"] if c["category"] == "consistency-group"} >= {"key", "canceled", "style guide"})

    def test_groups_are_capped_at_max_groups(self):
        cat = {}
        for i, x in enumerate(a + b for a in "abcde" for b in "fghijk"):   # 30 hyphen/space spelling pairs, each variant used twice
            cat["a%d" % i] = "Open the kor%s-plex%s tool now" % (x, x)
            cat["b%d" % i] = "Open the kor%s-plex%s tool again" % (x, x)
            cat["c%d" % i] = "Run the kor%splex%s tool now" % (x, x)
            cat["e%d" % i] = "Run the kor%splex%s tool again" % (x, x)
        data, _ = pool(tree_dir(self, {"en.json": cat}), "--limit", "5")
        self.assertEqual(len([c for c in data["candidates"] if c["category"] == "consistency-group"]), 25)

    def test_localization_is_a_noun_of_the_app_not_a_third_party_name(self):
        data, _ = pool(APP, "--project-dir", APP, "--limit", "0")
        bad = [c for c in data["candidates"] if c["term"].lower() == "localization" and c["category"] in ("third-party-name", "brand/do-not-translate")]
        self.assertEqual(bad, [])

    def test_a_concept_a_whole_module_is_built_around_enters_without_key_prefix_spread(self):
        cat = {"referral": {}}
        for i in range(12):
            cat["referral"]["step_%d" % i] = "Invite a friend with your referral link number %d today" % i
        root = tree(self, {"src/locales/en.json": cat, "src/ReferralPage.vue": "<template/>", "src/useReferral.ts": "export const referral = 1", "package.json": "{}"})
        for i in range(12):
            with open(os.path.join(root, "src", "referral_%d.ts" % i), "w") as fh:
                fh.write("export const referral = %d\nconst referralLink = 1\n" % i)
        data, _ = pool(os.path.join(root, "src", "locales", "en.json"), "--project-dir", root, "--limit", "0")
        self.assertIn("referral", {c["term"].lower() for c in data["candidates"]})

    def test_an_existing_worksheet_file_is_never_replaced(self):
        root = tree(self, {})
        ws = os.path.join(root, "judge-worksheet.md")
        with open(ws, "w", encoding="utf-8") as fh:
            fh.write("the user's own notes\n")
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "json", "--worksheet", ws)
        self.assertEqual(rc, 2, err)
        self.assertIn("exists", err)
        with open(ws, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "the user's own notes\n")

    def test_worksheet_file_is_written_with_every_shown_row(self):
        root = tree(self, {})
        ws = os.path.join(root, "w.md")
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--source-lang", "en", "--format", "json", "--worksheet", ws)
        n = json.loads(out)["candidates"]
        text = open(ws, encoding="utf-8").read()
        rows = [l for l in text.splitlines() if l.startswith("| ") and l.split("|")[1].strip().isdigit()]
        self.assertEqual(len(rows), len(n))
        self.assertIn("Keep/Drop", text)
        self.assertIn("TODO", text)


def tree_dir(testcase, files):
    return tree(testcase, files)


class DirWalk(unittest.TestCase):
    """Playground findings (2026-11-29): pointing the extractor at an app directory used to crash on tsconfig.json
    comments, read package.json / lockfiles / README as catalogs, and mix every translation into the source list."""

    def tree(self, files):
        return tree(self, files)

    def extract(self, root, *args, rc_ok=0):
        rc, out, err = run(EXTRACT, root, "--format", "json", "--min-count", "1", "--no-project-signals", *args)
        self.assertEqual(rc, rc_ok, err)
        return (json.loads(out) if out else None), err

    @staticmethod
    def read(data):
        return sorted(os.path.basename(f) for f in data["files_read"])

    APP = {
        "package.json": '{"name": "widget-shop", "description": "Webpack bundler tooling"}',
        "tsconfig.json": '{\n  // comment makes this invalid JSON\n  "compilerOptions": {"strict": true},\n}',
        "node_modules/dep/en.json": '{"dep": "Dependency noise"}',
        "src/locales/en/common.json": '{"cart": "Your cart is empty", "checkout": "Go to checkout"}',
        "src/locales/cs/common.json": '{"cart": "Vas kosik je prazdny", "checkout": "K pokladne"}',
        "src/demo/seed.json": '{"fixture": "Seeded fixture row"}',
        "README.md": "# Widget shop\n\nInstall with pnpm.",
    }

    def test_directory_scan_keeps_only_source_catalog(self):
        data, err = self.extract(self.tree(self.APP), "--include", "checkout,kosik,pokladne,bundler,dependency,fixture,pnpm,strict")
        self.assertEqual(self.read(data), ["common.json"])
        self.assertEqual(data["strings_scanned"], 2)
        terms = {c["term"].lower() for c in data["candidates"]}
        self.assertIn("checkout", terms)
        for noise in ("kosik", "pokladne", "bundler", "dependency", "fixture", "pnpm", "strict"):
            self.assertNotIn(noise, terms)
        self.assertIn("using source language 'en'", err)
        self.assertIn("without a language hint skipped", err)

    def test_explicit_bad_json_still_fails_but_walk_skips_it(self):
        root = self.tree(self.APP)
        rc, _, err = run(EXTRACT, os.path.join(root, "tsconfig.json"))
        self.assertEqual(rc, 2)

    def test_non_english_source_needs_source_lang_and_is_picked(self):
        files = {"locales/de.json": '{"a": "Warenkorb leeren"}', "locales/fr.json": '{"a": "Vider le panier"}'}
        root = self.tree(files)
        rc, _, err = run(EXTRACT, root)
        self.assertEqual(rc, 2)
        self.assertIn("--source-lang", err)
        data, err = self.extract(root, "--source-lang", "de")
        self.assertEqual(self.read(data), ["de.json"])

    def test_unknown_language_codes_are_found_through_their_siblings(self):
        files = {"i18n/en.json": '{"a": "Open the map"}', "i18n/ckb.json": '{"a": "Kurdish text"}', "i18n/ar.json": '{"a": "Arabic text"}'}
        data, err = self.extract(self.tree(files))
        self.assertEqual(self.read(data), ["en.json"])

    def test_yaml_and_strings_and_arb_catalogs(self):
        files = {
            "locales/en.yml": 'button:\n  save: Save draft  # trailing comment\n  quoted: "Say \\"hi\\""\nintro:\n  body: |\n    Long multi line\n    text here\nlist:\n  - Alpha item\n',
            "ios/en.lproj/Localizable.strings": '/* c */\n"greet" = "Hello \\"Zed\\"";\n',
            "app_en.arb": '{"@@locale": "en", "title": "Dashboard title", "@title": {"description": "Metadata description"}}',
        }
        root = self.tree(files)
        rc, out, err = run(EXTRACT, os.path.join(root, "locales/en.yml"), os.path.join(root, "ios/en.lproj/Localizable.strings"),
                           os.path.join(root, "app_en.arb"), "--min-count", "1", "--no-project-signals", "--format", "json",
                           "--include", "metadata,trailing,hello,alpha")
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(data["strings_scanned"], 6)    # yaml 4, .strings 1, arb 1 (metadata skipped)
        terms = {c["term"].lower() for c in data["candidates"]}
        self.assertTrue({"hello", "alpha"} <= terms, terms)       # from the .strings and the yaml list
        self.assertFalse(any("metadata" in t or "trailing" in t for t in terms), terms)

    def test_combining_marks_stay_inside_words_and_cjk_is_flagged(self):
        files = {"a.json": json.dumps({str(i): "\u1797\u17b6\u1796\u1799\u1793\u17d2\u178f \u1797\u17b6\u1796\u1799\u1793\u17d2\u178f %d" % i for i in range(40)}, ensure_ascii=False)}
        data, err = self.extract(self.tree(files))
        self.assertTrue(all(len(c["term"]) >= 4 for c in data["candidates"]), data["candidates"][:3])
        self.assertIn("does not split into words", err)

    def test_contractions_and_possessives_are_not_names(self):
        files = {"en.json": json.dumps({"a": "Today I'm happy with Lingui's output", "b": "Then I'll ask Lingui's team", "c": "Sure, I've seen Lingui's docs"})}
        data, err = self.extract(self.tree(files))
        terms = {c["term"] for c in data["candidates"]}
        self.assertNotIn("I'm", terms)
        self.assertNotIn("I'll", terms)
        self.assertNotIn("I've", terms)
        self.assertNotIn("Lingui's", terms)
        self.assertIn("Lingui", terms)

    def test_huge_catalog_is_capped_with_a_note(self):
        cat = {"k%d" % i: "Use FooBar%sKit today and aB%sCd soon" % ("".join(chr(97 + int(d)) for d in str(i)),
                                                                     "".join(chr(97 + int(d)) for d in str(i))) for i in range(30)}
        data, err = self.extract(self.tree({"en.json": json.dumps(cat)}), "--limit", "5")
        self.assertLessEqual(len(data["candidates"]), 5)   # one-off names are third-party names: a small block of their own
        self.assertGreater(data["total_candidates"], 5)
        self.assertIn("showing %d" % len(data["candidates"]), err)

    def test_android_item_in_styles_and_translatable_false_are_ignored(self):
        files = {"values/strings.xml": '<resources><string name="a">Real text</string><string name="b" translatable="false">Keepout</string></resources>',
                 "values/styles.xml": '<resources><style name="T"><item name="x">@color/stylenoise</item></style></resources>'}
        root = self.tree(files)
        rc, out, err = run(EXTRACT, os.path.join(root, "values/strings.xml"), os.path.join(root, "values/styles.xml"),
                           "--min-count", "1", "--no-project-signals", "--format", "json", "--include", "keepout,stylenoise")
        data = json.loads(out)
        self.assertEqual(data["strings_scanned"], 1)
        self.assertFalse(any("keepout" in c["term"].lower() or "stylenoise" in c["term"].lower() for c in data["candidates"]))


class ToLocalazy(unittest.TestCase):
    def test_only_approved(self):
        src = os.path.join(FX, "reviewed.csv")
        rc, out, _ = run(TO, src, "--lang", "de,fr")
        self.assertEqual(rc, 0)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual([r["term"] for r in rows], ["GitHub", "workspace"])
        self.assertEqual(rows[0]["translateTerm"], "false")
        self.assertEqual(rows[1]["lang:de"], "")
        self.assertEqual(list(rows[0].keys()), ["term", "translateTerm", "caseSensitive", "description", "lang:de", "lang:fr"])

    def test_json_and_none_approved(self):
        rc, out, _ = run(TO, os.path.join(FX, "reviewed.csv"), "--format", "json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["terms"][1]["translateTerm"], True)
        self.assertEqual(run(TO, os.path.join(FX, "none-approved.csv"))[0], 1)
        self.assertEqual(run(TO, os.path.join(FX, "nothing.bin"))[0], 3)


class LangColumnsAreUsed(unittest.TestCase):
    """Regression: `--format api` without --lang silently dropped the Czech column the reviewer had filled in,
    and the downstream glossary check then reported nothing."""

    def test_lang_columns_used_when_lang_flag_is_missing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            rows = os.path.join(d, "r.csv")
            with open(rows, "w", encoding="utf-8") as fh:
                fh.write("term,translateTerm,caseSensitive,approved,description,lang:cs,lang:en\nMacro,true,false,yes,,makro,Macro\nSLA,false,false,yes,,,\n")
            rc, out, err = run(TO, rows, "--format", "api", "--source-lang", "en")
            self.assertEqual(rc, 0, err)
            self.assertIn("using the lang: columns found in the input: cs", err)
            body = json.loads(out)["requests"]
            self.assertEqual(body[0]["term"], [{"lang": "en", "term": "Macro"}, {"lang": "cs", "term": "makro"}])
            self.assertEqual(body[1]["term"], [{"lang": "en", "term": "SLA"}])
            # an explicit --lang still wins and the old behaviour is unchanged
            rc, out, err = run(TO, rows, "--format", "api", "--source-lang", "en", "--lang", "de")
            self.assertNotIn("using the lang: columns", err)
            self.assertEqual(json.loads(out)["requests"][0]["term"], [{"lang": "en", "term": "Macro"}])


class ApiPayload(unittest.TestCase):
    """Regression: the glossary API is documented, so a payload can be emitted."""

    def payload(self, *args):
        rc, out, err = run(TO, os.path.join(FX, "reviewed.csv"), "--format", "api", *args)
        return rc, out, err

    def test_bodies_follow_the_documented_shape(self):
        rc, out, err = self.payload("--source-lang", "en", "--lang", "de")
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(data["endpoint"], "POST /projects/{projectId}/glossary")
        self.assertEqual(data["limit"], 1000)
        self.assertEqual(len(data["requests"]), 2)  # Localazy is existing=true and skipped
        gh, ws = data["requests"]
        self.assertEqual(gh, {"description": "Code host name", "translateTerm": False, "caseSensitive": True,
                              "exactMatch": True, "term": [{"lang": "en", "term": "GitHub"}]})
        self.assertEqual(ws["term"], [{"lang": "en", "term": "workspace"}])  # source language always present, empty drafts not sent
        self.assertNotIn("unverified", data)  # exactMatch, required fields and code format are resolved facts now

    def test_exact_match_is_always_explicit_default_true_and_substring_flag_writes_false(self):
        d = json.loads(self.payload("--source-lang", "en")[1])
        self.assertTrue(all(b["exactMatch"] is True for b in d["requests"]))
        d = json.loads(self.payload("--source-lang", "en", "--substring")[1])
        self.assertTrue(all(b["exactMatch"] is False for b in d["requests"]))
        self.assertIs(d["exactMatch"], False)
        old = json.loads(self.payload("--source-lang", "en", "--exact-match")[1])   # old flag still accepted
        self.assertTrue(all(b["exactMatch"] is True for b in old["requests"]))

    def test_language_codes_are_written_in_the_api_form(self):
        with tempfile.TemporaryDirectory() as scratch:      # never inside the skill: the tree may be copied meanwhile
            rows = os.path.join(scratch, "langs.csv")
            with open(rows, "w", encoding="utf-8") as fh:
                fh.write("term,translateTerm,caseSensitive,approved,description,lang:pt-BR,lang:zh-Hans\nOrder,true,false,yes,,Pedido,订单\n")
            body = json.loads(run(TO, rows, "--format", "api", "--source-lang", "en-US", "--lang", "pt-BR,zh-Hans")[1])["requests"][0]
        self.assertEqual([t["lang"] for t in body["term"]], ["en_US", "pt_BR", "zh#Hans"])

    def test_term_over_100_chars_or_description_over_2000_refuses_api_format(self):
        with tempfile.TemporaryDirectory() as scratch:      # never inside the skill: the tree may be copied meanwhile
            rows = os.path.join(scratch, "long.csv")
            with open(rows, "w", encoding="utf-8") as fh:
                fh.write("term,translateTerm,caseSensitive,approved,description\n%s,true,false,yes,\nOk,true,false,yes,%s\n" % ("x" * 101, "d" * 2001))
            rc, out, err = run(TO, rows, "--format", "api", "--source-lang", "en")
            rc2, out2, err2 = run(TO, rows, "--format", "csv")   # neutral file: warning only
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("101 chars", err)
        self.assertIn("2001 chars", err)
        self.assertEqual(rc2, 0)
        self.assertIn("warning", err2)

    def test_existing_dedupe_follows_server_identity_text_plus_exact_match(self):
        import tempfile
        d = tempfile.mkdtemp()
        ex = os.path.join(d, "ex.json")
        # remote "github" is a whole-word term (exactMatch default true): our GitHub row collides (409 on the server)
        json.dump({"glossaries": [{"id": "a", "term": [{"lang": "en", "term": "github"}]}]}, open(ex, "w"))
        d1 = json.loads(self.payload("--source-lang", "en", "--existing", ex)[1])
        self.assertEqual([b["term"][0]["term"] for b in d1["requests"]], ["workspace"])
        # the same text with exactMatch false is a DIFFERENT term for the server: a whole-word GitHub is creatable
        json.dump({"glossaries": [{"id": "a", "exactMatch": False, "term": [{"lang": "en", "term": "github"}]}]}, open(ex, "w"))
        d2 = json.loads(self.payload("--source-lang", "en", "--existing", ex)[1])
        self.assertEqual([b["term"][0]["term"] for b in d2["requests"]], ["GitHub", "workspace"])
        # and with --substring the colliding identity is the exactMatch:false one
        d3 = json.loads(self.payload("--source-lang", "en", "--existing", ex, "--substring")[1])
        self.assertEqual([b["term"][0]["term"] for b in d3["requests"]], ["workspace"])
        # both caseSensitive: "GitHub" and "github" are different terms
        json.dump({"glossaries": [{"id": "a", "caseSensitive": True, "term": [{"lang": "en", "term": "github"}]}]}, open(ex, "w"))
        d4 = json.loads(self.payload("--source-lang", "en", "--existing", ex)[1])
        self.assertIn("GitHub", [b["term"][0]["term"] for b in d4["requests"]])

    def test_empty_description_omitted(self):
        with tempfile.TemporaryDirectory() as scratch:      # never inside the skill: the tree may be copied meanwhile
            rows = os.path.join(scratch, "nodesc.csv")
            with open(rows, "w") as fh:
                fh.write("term,translateTerm,caseSensitive,approved,description\nPDF,false,true,yes,\n")
            body = json.loads(run(TO, rows, "--format", "api", "--source-lang", "en")[1])["requests"][0]
        self.assertNotIn("description", body)

    def test_missing_lang_columns_warn_and_bad_source_lang_rejected(self):
        rc, out, err = run(TO, os.path.join(FX, "reviewed.csv"), "--format", "api", "--source-lang", "en", "--lang", "pt-BR")
        self.assertEqual(rc, 0)
        self.assertIn("no row has a translation for pt-BR", err)
        self.assertEqual(run(TO, os.path.join(FX, "reviewed.csv"), "--format", "api", "--source-lang", "english")[0], 2)

    def test_lang_column_spelling_may_differ_from_lang_flag(self):
        with tempfile.TemporaryDirectory() as scratch:      # never inside the skill: the tree may be copied meanwhile
            rows = os.path.join(scratch, "col.csv")
            with open(rows, "w", encoding="utf-8") as fh:
                fh.write("term,translateTerm,caseSensitive,approved,description,lang:pt-BR\nOrder,true,false,yes,,Pedido\n")
            body = json.loads(run(TO, rows, "--format", "api", "--source-lang", "en", "--lang", "pt_BR")[1])["requests"][0]
        self.assertEqual(body["term"][1], {"lang": "pt_BR", "term": "Pedido"})

    def test_extract_existing_uses_the_same_identity_rule_and_exit_message_is_precise(self):
        import tempfile
        d = tempfile.mkdtemp()
        ex = os.path.join(d, "ex.json")
        json.dump({"glossaries": [{"id": "a", "exactMatch": False, "term": [{"lang": "en", "term": "seat"}]}]}, open(ex, "w"))
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--limit", "0", "--existing", ex, "--format", "json")
        by = {c["term"]: c for c in json.loads(out)["candidates"]}
        self.assertFalse(by["seat"]["existing"])                # substring term does not block a whole-word term
        json.dump({"glossaries": [{"id": "a", "term": [{"lang": "en", "term": "Seat"}]}]}, open(ex, "w"))
        rc, out, _ = run(EXTRACT, APP, "--project-dir", APP, "--limit", "0", "--existing", ex, "--format", "json")
        by = {c["term"]: c for c in json.loads(out)["candidates"]}
        self.assertTrue(by["seat"]["existing"])
        rows = os.path.join(d, "r.csv")
        open(rows, "w").write("term,translateTerm,caseSensitive,approved,description\nseat,true,false,yes,\n")
        rc, out, err = run(TO, rows, "--format", "api", "--source-lang", "en", "--existing", ex)
        self.assertEqual(rc, 1)
        self.assertIn("already in the glossary", err)

    def test_needs_source_lang(self):
        self.assertEqual(self.payload()[0], 2)

    def test_existing_dump_dedupes_and_counts(self):
        rc, out, _ = self.payload("--source-lang", "en", "--existing", os.path.join(FX, "existing-api.json"))
        data = json.loads(out)
        self.assertEqual([b["term"][0]["term"] for b in data["requests"]], ["workspace"])  # GitHub already exists
        self.assertEqual(data["existing_count"], 1)

    def test_thousand_term_limit(self):
        import tempfile
        d = tempfile.mkdtemp()
        big = os.path.join(d, "big.json")
        with open(big, "w") as fh:
            json.dump({"glossaries": [{"term": [{"lang": "en", "term": "t%d" % i}]} for i in range(999)]}, fh)
        rc, out, err = self.payload("--source-lang", "en", "--existing", big)
        self.assertEqual(rc, 1)  # 999 existing + 2 new > 1000
        self.assertIn("1000", err)
        self.assertEqual(out, "")

    def test_extract_accepts_api_shaped_existing(self):
        rc, out, err = run(EXTRACT, APP, "--project-dir", APP, "--limit", "0", "--existing", os.path.join(FX, "existing-api.json"), "--format", "json")
        self.assertEqual(rc, 0, err)
        by = {c["term"]: c for c in json.loads(out)["candidates"]}
        self.assertTrue(by["GitHub"]["existing"])

    def test_the_rule_is_stated_directly_and_attributed_to_no_one(self):
        # users cannot tell whose "rule" they are asked to follow: the skill states the criterion itself, also in the worksheet
        found = []
        for d, _dirs, names in os.walk(SKILL):
            for n in names:
                with open(os.path.join(d, n), encoding="utf-8", errors="replace") as fh:
                    if re.search(r"owner'?s rule", fh.read(), re.I):
                        found.append(os.path.relpath(os.path.join(d, n), SKILL))
        self.assertEqual(found, [])
        ws = os.path.join(tree(self, {}), "ws.md")
        run(EXTRACT, APP, "--project-dir", APP, "--worksheet", ws, "--format", "json")
        with open(ws, encoding="utf-8") as fh:
            self.assertIn("The uncommon-meaning rule: everyday words such as 'please' stay out of a glossary", fh.read())

    def test_the_working_folder_is_removed_on_every_path(self):
        with open(os.path.join(SKILL, "SKILL.md")) as fh:
            skill = fh.read()
        step = skill.split("8. **Clean up, on every path.**", 1)[1].split("\n", 1)[0]
        for needle in ('rm -rf "$WORK"', "After the hand-over", "declines the export", "nobody can answer", "the report is already in your answer"):
            self.assertIn(needle, step)
        self.assertIn("stop here and go to step 8", skill)

    def test_docs_state_documented_facts(self):
        with open(os.path.join(SKILL, "references", "localazy-glossary.md")) as fh:
            ref = fh.read()
        with open(os.path.join(SKILL, "SKILL.md")) as fh:
            skill = fh.read()
        for needle in ("1000 terms per project", "reviewer", "viewer", "Include the source language", "No glossary export", "exactMatch",
                       "defaults to true", "100 chars", "full replace", "glossary_term_exists", "empty glossary", "10 MB"):
            self.assertIn(needle, ref)
        for needle in ("to_localazy.py", "--format api", "dry run", "explicit yes", "uncommon meaning", "sends nothing",
                       "common-words.txt", "ui-stoplist.txt", "please"):
            self.assertIn(needle, skill)
        self.assertFalse(os.path.exists(os.path.join(SKILL, "scripts", "push_glossary.py")))      # no network write ships
        self.assertNotIn("Push** is not available yet", skill)


if __name__ == "__main__":
    unittest.main(verbosity=2)
