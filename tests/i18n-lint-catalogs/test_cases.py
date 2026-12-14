#!/usr/bin/env python3
"""Run the i18n-lint-catalogs tests: golden JSON per fixture scenario plus unit checks.

    python3 tests/run.py i18n-lint-catalogs                   # run
    UPDATE_GOLDEN=1 python3 tests/run.py i18n-lint-catalogs   # rewrite goldens (review the diff before committing!)
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
sys.path.insert(0, HERE)
import fixture_tree  # noqa: E402  (the test kit's tests/_kit/fixture_tree.py)

SCRIPTS = os.path.join(SKILL, "scripts")
# a temp copy outside any git work tree: inside the repository the lint would take the repository as the monorepo root
FIX = fixture_tree.materialize(os.path.join(HERE, "fixtures"))
EXPECTED = os.path.join(HERE, "expected")
LINT = os.path.join(SCRIPTS, "lint_catalog.py")

sys.path.insert(0, SCRIPTS)
import cldr_plurals  # noqa: E402
import lint_catalog  # noqa: E402
import tokens  # noqa: E402

# The translation-tool config files of i18n-start's table, by name: with --no-config the lint opens none of them
TOOL_FILES = (".phrase.yml", ".tx/config", ".weblate", ".weblate.ini", "crowdin.yaml", "crowdin.yml", "localazy.json",
              "localazy.keys.json", "weblate.ini")
HOOK_EXIT = 86
# `python3 -I -c READ_HOOK NAMES SCRIPT ARGS...` runs SCRIPT as __main__ with builtins.open, io.open and os.open hooked: opening a
# path whose supplied or resolved name (a link; for `.tx/config`, the last two parts) is in NAMES, in any letter case, ends the
# process at once with HOOK_EXIT and `READ-HOOK <name>` on stderr. os._exit: no `except` in the script can swallow the attempt.
READ_HOOK = r"""
import sys
sys.dont_write_bytecode = True
import builtins, io, os, runpy
NAMES = set(sys.argv[1].split(","))
def _hit(path):
    try:
        p = os.fsdecode(os.fspath(path))
    except TypeError:
        return None
    for q in (os.path.abspath(p), os.path.realpath(p)):
        parts = q.replace(os.sep, "/").lower().split("/")
        if parts[-1] in NAMES or "/".join(parts[-2:]) in NAMES:
            return q
    return None
def _wrap(fn):
    def hooked(file, *a, **k):
        hit = None if isinstance(file, int) else _hit(file)
        if hit:
            os.write(2, ("READ-HOOK %s\n" % os.path.basename(hit)).encode("utf-8", "replace"))
            os._exit(86)
        return fn(file, *a, **k)
    return hooked
builtins.open = io.open = _wrap(io.open)
os.open = _wrap(os.open)
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""

CASES = {
    "placeholders": ["--source", "placeholders/en.json", "--targets", "placeholders/de.json"],
    "parity": ["--source", "parity/en.json", "--targets", "parity/cs.json"],
    "plurals": ["--source", "plurals/en.json", "--targets", "plurals/*.json"],
    "clean": ["--source", "clean/en.json", "--targets", "clean/*.json"],
    "android": ["--source", "formats/android/values/strings.xml", "--targets", "formats/android/values-*/strings.xml"],
    "po": ["--source", "formats/po/messages.pot", "--targets", "formats/po/*.po"],
    "properties": ["--source", "formats/en.properties", "--targets", "formats/de.properties"],
    "yaml": ["--source", "formats/en.yml", "--targets", "formats/de.yml"],
    "strings": ["--source", "formats/en.strings", "--targets", "formats/de.strings"],
    "xliff-inline": ["--targets", "formats/de.xlf"],
    "arb": ["--source", "formats/en.arb", "--targets", "formats/cs.arb"],
    "unused": ["--source", "unused/en.json", "--unused", "unused/src"],
    "vue-i18n": ["--source", "vue/locales/xxa.json", "--targets", "vue/locales/fr.json", "vue/locales/es.json", "vue/locales/cs.json",
                 "--unused", "vue/src", "--missing-keys"],
    "vue-i18n-no-rules": ["--source", "vue-norules/locales/en.json", "--targets", "vue-norules/locales/ru.json",
                          "vue-norules/locales/cs.json", "vue-norules/locales/es.json"],
}
EXPECT_EXIT = {"clean": 0}


def run(args):
    p = subprocess.run([sys.executable, "-I", LINT] + args, cwd=FIX, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class Golden(unittest.TestCase):
    def test_cases(self):
        for name, args in CASES.items():
            with self.subTest(case=name):
                code, out, err = run(args + ["--fail-on", "info"] if name in ("unused", "vue-i18n") else args)
                self.assertEqual(code, EXPECT_EXIT.get(name, 1), err)
                got = json.loads(out)
                path = os.path.join(EXPECTED, name + ".json")
                self.assertEqual(got, testkit.golden(path, got))

    def test_deterministic_output(self):
        a = run(CASES["plurals"])[1]
        b = run(CASES["plurals"])[1]
        self.assertEqual(a, b)

    def test_clean_has_zero_findings(self):
        out = json.loads(run(CASES["clean"])[1])
        self.assertEqual(out["findings"], [])

    def test_expected_ids_present(self):
        out = json.loads(run(CASES["placeholders"])[1])
        ids = {f["id"] for f in out["findings"]}
        for want in ("placeholder-missing", "placeholder-extra", "placeholder-renamed",
                     "placeholder-syntax-changed", "placeholder-type-order", "placeholder-order-risk",
                     "tag-mismatch", "tag-unbalanced", "icu-missing-other", "icu-parse-error"):
            self.assertIn(want, ids)
        keys = {f["key"] for f in out["findings"]}
        # reordered numbered printf, matching mustache and literal percent must NOT be flagged
        for ok in ("printf_ok", "printf_reordered", "mustache_ok", "percent_literal", "percent_ok", "entity",
                   "greeting", "tags_ok", "numbered_tags", "icu_ok"):
            self.assertNotIn(ok, keys, ok)

    def test_plural_findings_per_language(self):
        out = json.loads(run(CASES["plurals"])[1])
        by = {(os.path.basename(f["file"]), f["key"], f["id"]) for f in out["findings"]}
        self.assertIn(("ru.json", "item", "plural-category-missing"), by)   # ru missing few
        self.assertIn(("ar.json", "item", "plural-category-missing"), by)   # ar only one/other
        self.assertIn(("ja.json", "item", "plural-category-extra"), by)     # ja never selects `one`
        self.assertFalse([b for b in by if b[0] == "ru.json" and b[1] == "file"])

    def test_exit_codes(self):
        self.assertEqual(run(["--source", "formats/en.properties", "--targets", "formats/x.toml"])[0], 3)
        self.assertEqual(run(["--source", "clean/en.json", "--targets", "nope/*.json"])[0], 2)
        self.assertEqual(run([])[0], 2)
        self.assertEqual(run(["--source", "parity/en.json", "--targets", "parity/cs.json",
                              "--fail-on", "error"])[0], 1)
        self.assertEqual(run(["--source", "parity/en.json", "--targets", "parity/cs.json",
                              "--ignore", "key-missing"])[0], 1)   # warnings remain
        code, out, _ = run(["--source", "parity/en.json", "--targets", "parity/cs.json",
                            "--ignore", "key-missing,key-extra,value-empty", "--fail-on", "warning"])
        self.assertEqual(code, 0)

    def test_help(self):
        p = subprocess.run([sys.executable, "-I", LINT, "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.assertIn("--fail-on", p.stdout)

    def test_text_format(self):
        code, out, _ = run(CASES["parity"] + ["--format", "text"])
        self.assertIn("parity/cs.json:10: warning [value-empty] blank:", out)


class Units(unittest.TestCase):
    def test_cldr_table(self):
        L = cldr_plurals.lookup
        self.assertEqual(L("en").categories, ("one", "other"))
        self.assertEqual(L("ru").categories, ("one", "few", "many", "other"))
        self.assertEqual(len(L("ar").categories), 6)
        self.assertEqual(L("ja").categories, ("other",))
        self.assertEqual(L("pt_BR").code, "pt")
        self.assertEqual(L("pt-PT").code, "pt-PT")
        self.assertIsNone(L("xx"))

    def test_cldr_examples(self):
        C = cldr_plurals.category
        for n, want in ((1, "one"), (2, "few"), (5, "many"), (21, "one"), (11, "many"), ("1.5", "other")):
            self.assertEqual(C("ru", n), want, n)
        self.assertEqual(C("en", 1), "one")
        self.assertEqual(C("en", "1.0"), "other")
        self.assertEqual(C("fr", 0), "one")
        self.assertEqual(C("pl", 22), "few")
        self.assertEqual(C("ar", 0), "zero")

    def test_tokenizer(self):
        p = tokens.parse("Hi {name}, %1$s and %d%% 100% sure &amp; <b>x</b>")
        keys = tokens.placeholder_keys(p)
        self.assertEqual(sorted(keys), ["arg:name", "printf:%1$s", "printf:%d"])
        self.assertEqual("".join(s.text for s in p.segs), "Hi {name}, %1$s and %d%% 100% sure &amp; <b>x</b>")
        q = tokens.parse("{n, plural, one {# file} other {# files}}")
        self.assertEqual(q.mode, "icu")
        self.assertEqual(q.blocks[0].selectors, ("one", "other"))
        self.assertEqual(tokens.parse("L'{x}").mode, "regex")
        self.assertEqual(tokens.parse("it's '{' ok").mode, "icu")

    def test_shared_copies_identical(self):
        siblings = (("../../i18n-write-plurals-icu/scripts/cldr_plurals.py", "cldr_plurals.py"),
                    ("../../i18n-write-plurals-icu/scripts/localazy_plural_forms.json", "localazy_plural_forms.json"),
                    ("../../i18n-write-plurals-icu/scripts/tokens.py", "tokens.py"))
        for rel, name in siblings:
            other = os.path.join(SCRIPTS, rel)
            if os.path.exists(other):
                self.assertEqual(sha(other), sha(os.path.join(SCRIPTS, name)), name + " copy drifted")


class Regressions(unittest.TestCase):
    """False positives and misses found by running the skill on Android/ARB/PO fixtures."""

    def ids(self, args):
        out = json.loads(run(args + ["--fail-on", "info"])[1])
        return {(os.path.basename(os.path.dirname(f["file"])), f["key"], f["id"]) for f in out["findings"]}

    def test_android(self):
        got = self.ids(["--source", "regress/android/values/strings.xml", "--targets", "regress/android/values-de/strings.xml"])
        # `%s` and `%1$s` are the same argument in either direction: no finding
        self.assertFalse([g for g in got if g[1] in ("single", "single_numbered", "two_numbered")], got)
        # a lone % next to a real printf placeholder crashes String.format
        self.assertIn(("values-de", "discount", "printf-bare-percent"), got)
        # no printf placeholder, or formatted="false": a bare % is harmless
        self.assertFalse([g for g in got if g[1] in ("percent_static", "raw")], got)
        # an empty source string has nothing to translate
        self.assertNotIn(("values-de", "empty_src", "key-missing"), got)
        self.assertIn(("values-de", "only_src", "key-missing"), got)

    def test_arb_same_icu_problem_in_target(self):
        got = self.ids(["--source", "regress/en.arb", "--targets", "regress/de.arb"])
        self.assertIn(("regress", "apos", "icu-parse-error"), got)
        files = {f["file"] for f in json.loads(run(["--source", "regress/en.arb", "--targets", "regress/de.arb"])[1])["findings"]
                 if f["id"] == "icu-parse-error"}
        self.assertEqual(sorted(os.path.basename(x) for x in files), ["de.arb", "en.arb"])

    def test_po_fuzzy(self):
        got = self.ids(["--source", "regress/po/messages.pot", "--targets", "regress/po/de.po"])
        self.assertIn(("po", "Save", "po-fuzzy"), got)
        self.assertNotIn(("po", "Open", "po-fuzzy"), got)

    def test_targets_flag_repeated_and_multi_value(self):
        a = json.loads(run(["--source", "parity/en.json", "--targets", "parity/cs.json", "--targets", "plurals/ru.json"])[1])
        self.assertEqual(sorted(os.path.basename(t["file"]) for t in a["targets"]), ["cs.json", "ru.json"])

    def test_po_header_with_too_few_forms_is_an_error(self):
        out = json.loads(run(["--source", "formats/po/messages.pot", "--targets", "formats/po/ru.po"])[1])
        sev = [f["severity"] for f in out["findings"] if f["id"] == "po-nplurals-mismatch" and f["line"] is None]
        self.assertEqual(sev, ["error"])

    def test_new_cldr_languages(self):
        C = cldr_plurals.category
        self.assertEqual([C("fil", n) for n in (1, 2, 3, 4, 5, 6, 9, 10)],
                         ["one", "one", "one", "other", "one", "other", "other", "one"])
        self.assertEqual({C("gd", n) for n in (1, 11)}, {"one"})
        self.assertEqual((C("gd", 2), C("gd", 12), C("gd", 3), C("gd", 19), C("gd", 20)),
                         ("two", "two", "few", "few", "other"))
        self.assertEqual((C("mt", 1), C("mt", 2), C("mt", 0), C("mt", 7), C("mt", 15), C("mt", 20)),
                         ("one", "two", "few", "few", "many", "other"))
        self.assertEqual(cldr_plurals.lookup("tl").code, "tl")
        self.assertEqual(cldr_plurals.lookup("fil-PH").code, "fil")


class LocalazyProfile(unittest.TestCase):
    """Fact-check fix pass: Localazy's own plural forms (old CLDR data) versus current CLDR."""

    def lint(self, src, tgt, *extra):
        code, out, err = run(["--source", src, "--targets", tgt, "--fail-on", "warning"] + list(extra))
        return code, json.loads(out)

    def ids(self, data):
        return sorted(f["id"] + ":" + f["severity"] for f in data["findings"])

    def test_russian_localazy_export_is_accepted_in_both_profiles(self):
        for extra in ([], ["--profile", "localazy"]):
            code, data = self.lint("localazy/en.json", "localazy/ru.json", *extra)
            self.assertEqual(code, 0, data)
        # default profile: only an informational note, with the hint to the authoritative endpoint
        _, data = self.lint("localazy/en.json", "localazy/ru.json")
        self.assertEqual(self.ids(data), ["plural-category-optional-missing:info"])
        self.assertIn("GET /projects/{id}/plurals", data["findings"][0]["message"])
        _, data = self.lint("localazy/en.json", "localazy/ru.json", "--profile", "localazy")
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["profile"], "localazy")

    def test_other_languages_that_differ(self):
        for lang in ("pl", "cs", "fr", "he", "mt"):
            for extra in ([], ["--profile", "localazy"]):
                code, data = self.lint("localazy/en.json", "localazy/%s.json" % lang, *extra)
                self.assertEqual(code, 0, (lang, extra, data["findings"]))
                self.assertFalse([f for f in data["findings"] if f["severity"] != "info"], (lang, extra))
        _, data = self.lint("localazy/en.json", "localazy/he.json", "--profile", "localazy")
        self.assertEqual(data["findings"], [])

    def test_missing_form_is_still_an_error_under_localazy(self):
        code, data = self.lint("localazy/en.json", "localazy/ru_incomplete.json", "--profile", "localazy")
        self.assertEqual(code, 1)
        self.assertEqual(self.ids(data), ["plural-category-missing:error"])
        self.assertIn("['many']", data["findings"][0]["message"])
        code, data = self.lint("localazy/en.json", "localazy/ru_incomplete.json")
        self.assertEqual(code, 1)

    def test_localazy_form_the_language_never_uses_is_a_warning(self):
        # `few` in a German file: neither CLDR nor Localazy has it
        code, data = self.lint("plurals/en.json", "plurals/ja.json", "--profile", "localazy")
        self.assertIn("plural-category-extra:warning", self.ids(data))

    def test_icu_plural_without_other(self):
        code, data = self.lint("localazy/en_icu.json", "localazy/ru_icu.json")
        self.assertIn("icu-missing-other:error", self.ids(data))              # invalid ICU for FormatJS/ICU4J
        code, data = self.lint("localazy/en_icu.json", "localazy/ru_icu.json", "--profile", "localazy")
        self.assertEqual(code, 0, data)
        self.assertEqual(self.ids(data), ["icu-missing-other:info"])
        self.assertIn("Custom plural", data["findings"][0]["message"])

    def test_gettext_polish_localazy_maps_by_position(self):
        code, data = self.lint("localazy/po/messages.pot", "localazy/po/pl.po", "--profile", "localazy")
        self.assertEqual(self.ids(data), ["po-fuzzy:warning"])                 # 3 msgstr == Localazy's 3 forms
        fz = data["findings"][0]["message"]
        self.assertIn("Localazy imports it as a normal translation", fz)
        self.assertIn("strips the flag", fz)
        code, data = self.lint("localazy/po/messages.pot", "localazy/po/pl_four.po", "--profile", "localazy")
        msgs = [f["message"] for f in data["findings"]]
        self.assertEqual(sum("maps msgstr[N] to its own forms by position" in m for m in msgs), 2)
        self.assertTrue(all("Plural-Forms header" in m for m in msgs if "by position" in m))

    def test_laravel_colon_placeholders(self):
        code, data = self.lint("laravel/en.json", "laravel/de.json")
        got = {(f["key"], f["id"]) for f in data["findings"]}
        self.assertEqual(got, {("inbox", "placeholder-renamed"), ("shout", "placeholder-missing")})
        msg = [f["message"] for f in data["findings"] if f["key"] == "inbox"][0]
        self.assertNotIn("letter case", msg)
        code2, d2 = self.lint("laravel/en.json", "laravel/de.json")
        # :Total vs :total differ only in case: said explicitly (Laravel capitalises the value for :Total)
        with tempfile.TemporaryDirectory() as t:
            json.dump({"k": "Total: :Total"}, open(os.path.join(t, "en.json"), "w"))
            json.dump({"k": "Gesamt: :total"}, open(os.path.join(t, "de.json"), "w"))
            p = subprocess.run([sys.executable, "-I", LINT, "--source", os.path.join(t, "en.json"), "--targets",
                                os.path.join(t, "de.json")], capture_output=True, text=True)
            self.assertIn("only the letter case differs", json.loads(p.stdout)["findings"][0]["message"])
        # times, URLs with ports, `host:port`, "Note:" and a smiley are not placeholders
        for f in data["findings"]:
            self.assertNotIn("10", f["message"])
            self.assertNotIn("8080", f["message"])

    def test_tag_rule_literal_angle_word_is_text(self):
        p = tokens.parse("Press <Enter> to continue")
        self.assertEqual(tokens.tag_events(p), [])
        self.assertEqual(tokens.tag_events(tokens.parse("<b>x</b> <br> <a href='u'>y</a> <Enter>")),
                         [("open", "b"), ("close", "b"), ("self", "br"), ("open", "a"), ("close", "a")])
        self.assertEqual(tokens.tag_events(tokens.parse("<0>x</0>")), [("open", "0"), ("close", "0")])

    def test_vue_pipe_plural_form_count(self):
        """Two-form ru/pl pipe plurals must be flagged (0 findings used to mean nothing)."""
        with tempfile.TemporaryDirectory() as d:
            def w(name, data):
                with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False)
            w("en.json", {"reviews": "{count} review | {count} reviews", "note": "A | B", "t": "Tom | Jerry {name}"})
            w("ru.json", {"reviews": "{count} отзыв | {count} отзывов", "note": "А | Б", "t": "Том | Джерри {name}"})
            w("de.json", {"reviews": "{count} Bewertung | {count} Bewertungen", "note": "A | B", "t": "x | {name}"})
            w("pl.json", {"reviews": "{count} opinia | {count} opinie | {count} opinii", "note": "A | B", "t": "x | {name}"})
            r = subprocess.run([sys.executable, LINT, "--source", os.path.join(d, "en.json"), "--targets",
                                os.path.join(d, "[rdp]*.json"), "--profile", "localazy", "--format", "json"],
                               capture_output=True, text=True)
            got = [(f["file"].split(os.sep)[-1], f["id"], f.get("key")) for f in json.loads(r.stdout)["findings"]
                   if f["id"] == "plural-pipe-count"]
            self.assertEqual(got, [("ru.json", "plural-pipe-count", "reviews")], r.stdout)

    def test_profile_units(self):
        L, C = cldr_plurals.lookup, cldr_plurals.category
        self.assertEqual(L("ru", "localazy").categories, ("one", "few", "many"))
        self.assertEqual(L("pl", "localazy").categories, ("one", "few", "many"))
        self.assertEqual(L("cs", "localazy").categories, ("one", "few", "other"))
        self.assertEqual(L("fr", "localazy").categories, ("one", "other"))
        self.assertEqual(L("he", "localazy").categories, ("one", "two", "many", "other"))
        self.assertEqual(L("mt", "localazy").categories, ("one", "few", "many", "other"))
        self.assertEqual(L("pt-PT", "localazy").categories, ("one", "other"))
        self.assertEqual(L("ary", "localazy").categories, ("other",))        # no data: other only
        self.assertIsNone(L("xx", "localazy"))
        self.assertEqual(C("ru", "1.5", "localazy"), "many")                  # last form is the default [code reading]
        self.assertEqual(C("fr", 1000000, "localazy"), "other")
        self.assertEqual(C("fr", 1000000), "many")
        self.assertEqual((C("he", 20, "localazy"), C("he", 20)), ("many", "other"))
        self.assertEqual((C("mt", 2, "localazy"), C("mt", 2)), ("few", "two"))
        self.assertEqual((C("is", "0.5", "localazy"), C("is", "0.5")), ("one", "other"))
        with self.assertRaises(ValueError):
            L("en", "nope")

    def test_cldr_fixes(self):
        C = cldr_plurals.category
        for lang in ("ff", "hy", "kab"):
            self.assertEqual([C(lang, n) for n in (0, 1, "1.5", 2, "2.5")], ["one", "one", "one", "other", "other"], lang)
        self.assertEqual(C("lb", "1.0"), "one")
        self.assertEqual(C("hi", "1.5"), "other")                              # hi keeps i = 0 or n = 1
        self.assertEqual([C("is", x) for x in ("0.1", "0.5", "1.5", "2.1", "21")], ["one", "other", "other", "one", "one"])

    def test_generated_data(self):
        d = cldr_plurals.localazy_data()
        self.assertEqual(len(d["forms"]), 208)
        self.assertEqual(d["base_languages"]["total"], 566)
        self.assertEqual(d["base_languages"]["without_data_count"], 374)
        self.assertIn("generated_on", d["provenance"])
        self.assertIn("source_commit", d["provenance"])
        # codes beyond the old hand table are findable as category-only entries (103 codes)
        self.assertEqual(cldr_plurals.lookup("br").categories, ("one", "two", "few", "many", "other"))
        self.assertIsNone(cldr_plurals.lookup("br").fn)
        self.assertIsNone(cldr_plurals.category("br", 1))
        self.assertEqual(cldr_plurals.lookup("si").categories, ("one", "other"))
        missing = [c for c in d["forms"] if c not in ("pt_pt", "root") and cldr_plurals.lookup(c) is None]
        self.assertEqual(missing, [])

    def test_number_rules_agree_with_localazy_samples(self):
        """Every sample number Localazy's own data lists (1,500+ of them) lands in the category that data says."""
        d = cldr_plurals.localazy_data()
        checked = 0
        for code, per_cat in d["samples"].items():
            rule = cldr_plurals.lookup(code.replace("_", "-"), "localazy")
            if rule is None or rule.fn is None:
                continue
            for cat, v in per_cat.items():
                for n in v["integer"] + v["decimal"]:
                    self.assertEqual(rule.category(n), cat, (code, n))
                    checked += 1
        self.assertGreater(checked, 1000)


class PlaygroundRegressions(unittest.TestCase):
    """Cases found by linting real demo and open-source apps (2026-11-29)."""

    def lint(self, args):
        code, out, err = run(args + ["--format", "json"])
        return code, (json.loads(out) if out.strip() else None), err

    def test_exact_selector_covers_one_for_en_de_but_not_ru(self):
        code, d, err = self.lint(["--source", "playground/icu/en.json", "--targets", "playground/icu/*.json"])
        langs = {(f["file"], f["id"]) for f in d["findings"]}
        self.assertNotIn(("playground/icu/de.json", "plural-category-missing"), langs)
        self.assertNotIn(("playground/icu/en.json", "plural-category-missing"), langs)
        self.assertIn(("playground/icu/ru.json", "plural-category-missing"), langs)      # =1 is not Russian `one`
        # pt-br.json is Brazilian Portuguese, not Breton, and a plural argument used twice is reported once
        by = {t["file"]: t["lang"] for t in d["targets"]}
        self.assertEqual(by["playground/icu/pt-br.json"], "pt-BR")
        pt = [f for f in d["findings"] if f["file"] == "playground/icu/pt-br.json" and f["key"] == "wins"
              and f["id"] == "plural-category-missing"]
        self.assertEqual(len(pt), 1)

    def test_one_file_with_several_languages(self):
        code, d, err = self.lint(["--targets", "playground/translations.json"])
        self.assertEqual(code, 1, err)
        self.assertEqual([t["lang"] for t in d["targets"]], ["de"])
        self.assertEqual([(f["id"], f["key"]) for f in d["findings"] if f["severity"] == "error"], [("key-missing", "logout")])
        self.assertEqual(d["findings"][0]["file"], "playground/translations.json#de")

    def test_angular_localize_json_is_unwrapped(self):
        code, d, err = self.lint(["--source", "playground/messages.en.json", "--targets", "playground/messages.fr.json"])
        ids = sorted((f["id"], f["key"]) for f in d["findings"])
        self.assertIn(("key-missing", "save"), ids)
        self.assertTrue(any(i[0].startswith("placeholder") and i[1] == "intro" for i in ids), ids)
        self.assertEqual(d["targets"][0]["lang"], "fr")

    def test_yaml_multiline_scalars_flow_maps_lone_other_and_document_end(self):
        code, d, err = self.lint(["--source", "playground/yml/en/messages.yaml", "--targets", "playground/yml/*/messages.yaml",
                                  "--source-lang", "en"])
        self.assertIn("qqq", err)                                  # message-documentation pseudo-language is skipped, said so
        by = {}
        for f in d["findings"]:
            by.setdefault(f["id"], []).append(f)
        self.assertEqual([x["id"] for x in d["findings"] if x["severity"] == "error"], ["plural-category-missing"])
        self.assertEqual(by["plural-category-missing"][0]["key"], "details.list")        # lone `list_one` is an incomplete plural
        self.assertNotIn("key-missing", by)                       # `details.educational.other` and the flow map line up
        self.assertNotIn("key-extra", by)
        self.assertNotIn("icu-parse-error", by)                   # regex quantifiers `\\d{1,5}` are not ICU arguments
        self.assertEqual(len(d["targets"]), 1)

    def test_unreadable_file_in_a_glob_is_reported_not_fatal(self):
        code, d, err = self.lint(["--source", "playground/yml/en/messages.yaml", "--targets", "playground/yml/*/messages.yaml",
                                  "--source-lang", "en"])
        self.assertEqual(code, 1)
        # (bad/messages.yaml does not parse)
        self.assertTrue(any(f["id"] == "catalog-unreadable" and "bad" in f["file"] for f in d["findings"]), d["findings"])

    def test_big_catalog_is_not_quadratic(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            for name, word in (("en.json", "Hello"), ("de.json", "Hallo")):
                with open(os.path.join(tmp, name), "w") as fh:
                    json.dump({"k%d" % i: "%s {name} %d" % (word, i) for i in range(15000)}, fh, indent=2)
            t0 = time.time()
            code, out, err = run(["--source", os.path.join(tmp, "en.json"), "--targets", os.path.join(tmp, "de.json")])
            self.assertEqual(code, 0, err)
            self.assertLess(time.time() - t0, 15)

    def test_non_utf8_and_binary_are_clean_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "en.json"), "w") as fh:
                fh.write('{"a": "Hi"}')
            with open(os.path.join(tmp, "de.json"), "wb") as fh:
                fh.write('{"a": "Gr\xfc\xdfe"}'.encode("latin-1"))
            code, out, err = run(["--source", os.path.join(tmp, "en.json"), "--targets", os.path.join(tmp, "de.json")])
            self.assertEqual(code, 3)
            self.assertNotIn("Traceback", err)

    def test_anchor_tags_with_placeholder_attributes_stay_balanced(self):
        """Consecutive balanced `<a href="{x}">..</a>` (ICU and `%{}` forms) are not `tag-unbalanced`; `% {a}` is caught."""
        src = {"a": 'See <a href="{x}">one</a> and <a href="{y}">two</a>',
               "b": 'See <a href="%{x}">one</a><a href="%{y}">two</a>', "c": "Go %{a} ${b}", "d": "One <a href=\"{x}\">link</a>"}
        tgt = {"a": 'Siehe <a href="{x}">eins</a> und <a href="{y}">zwei</a>',
               "b": 'Siehe <a href="%{x}">eins</a><a href="%{y}">zwei</a>', "c": "Los % {a} ${b}", "d": "Ein <a href=\"{x}\">Link"}
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("en.json", src), ("de.json", tgt)):
                with open(os.path.join(tmp, name), "w") as fh:
                    json.dump(data, fh)
            code, out, err = run(["--source", os.path.join(tmp, "en.json"), "--targets", os.path.join(tmp, "de.json"),
                                  "--source-lang", "en", "--format", "json"])
        got = sorted((f["id"], f["key"]) for f in json.loads(out)["findings"])
        self.assertNotIn(("tag-unbalanced", "a"), got)
        self.assertNotIn(("tag-unbalanced", "b"), got)
        self.assertTrue(any(k == "d" and i.startswith("tag-") for i, k in got), got)                   # a really missing </a> is still reported
        self.assertTrue(any(i == "c" for _f, i in got), got)          # `% {a}` no longer hides as text plus {a}

    def test_percent_and_dollar_braces_are_single_tokens(self):
        for text, kind, name in (("Hi %{name}!", "ruby", "name"), ("Total ${total}", "dollar", "total"),
                                 ("{n, plural, one {%{n} item} other {${n} items}}", "ruby", "n")):
            p = tokens.parse(text)
            self.assertEqual(p.mode, "icu", text)
            self.assertIn("%s:%s" % (kind, name), tokens.placeholder_keys(p), text)
        for text in ("Meet at 10:30", "See http://localhost:8080/x", "US$ 5.00", "50% {x}", "a $ {x}"):
            keys = tokens.placeholder_keys(tokens.parse(text))
            self.assertFalse([k for k in keys if k.split(":")[0] in ("ruby", "dollar", "colon")], text)


class VueI18nPluralsAndKeys(unittest.TestCase):
    """vue-i18n awareness, plural-literal-one, <x id> leaks, unused keys, missing-key summary (cases from a real vue-i18n app)."""

    def lint(self, *args, cwd=FIX):
        p = subprocess.run([sys.executable, "-I", LINT] + list(args), cwd=cwd, capture_output=True, text=True)
        return p.returncode, (json.loads(p.stdout) if p.stdout.startswith("{") else p.stdout), p.stderr

    VUE = ["--source", "vue/locales/xxa.json", "--targets", "vue/locales/fr.json", "vue/locales/es.json", "vue/locales/cs.json"]

    def ids(self, data, fid):
        return [(f["lang"], f.get("key")) for f in data["findings"] if f["id"] == fid]

    def test_context_is_read_and_reported(self):
        _, d, _ = self.lint(*self.VUE)
        c = d["context"]
        self.assertEqual((c["library"], c["profile_from"], c["plural_suffix_keys"]), ("vue-i18n", "localazy.json", "strict"))
        self.assertEqual(d["profile"], "localazy")
        _, d, _ = self.lint(*self.VUE, "--profile", "cldr")
        self.assertNotIn("profile", d)                                      # cldr is the unmarked default
        self.assertEqual(d["context"]["profile_from"], "--profile")

    def test_vue_i18n_apostrophes_are_not_icu_quotes(self):
        _, d, _ = self.lint(*self.VUE)
        self.assertEqual(self.ids(d, "icu-parse-error"), [])
        self.assertFalse([f for f in d["findings"] if f["lang"] == "fr" and f["id"].startswith("placeholder") and f["key"] != "alerts.confirm_delete" and f["key"] != "alerts.banner"])
        _, d, _ = self.lint(*self.VUE, "--library", "icu")                  # the same files under an ICU runtime
        self.assertTrue(self.ids(d, "icu-parse-error") or [f for f in d["findings"] if f["id"] == "placeholder-missing"])

    def test_plural_literal_one(self):
        _, d, _ = self.lint(*self.VUE)
        got = self.ids(d, "plural-literal-one")
        self.assertEqual(sorted(k for _, k in got), ["alerts.approved", "alerts.projects", "alerts.select_all"])   # not files/rows
        f = [x for x in d["findings"] if x["id"] == "plural-literal-one" and x["key"] == "alerts.projects"][0]
        self.assertIn("pipe form 2", f["message"])                           # the middle form of none | one | many
        self.assertEqual(f["severity"], "warning")
        with tempfile.TemporaryDirectory() as t:
            def w(name, data):
                with open(os.path.join(t, name), "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
            w("en.json", {"tags": {"one": "<0>{{count}}</0> yr, <1>{{months}}</1> mo", "other": "<0>{{count}}</0> yrs, <1>{{months}}</1> mo"},
                          "a_one": "1 file", "a_other": "{count} files", "b": "{n, plural, one {1 file} other {# files}}",
                          "c": "{n, plural, =1 {1 file} one {# file} other {# files}}", "d": {"one": "1 item", "other": "{count} items"},
                          "e": "Page 1 | {site}"})
            _, d, _ = self.lint("--source", os.path.join(t, "en.json"), "--library", "icu")
            self.assertEqual(sorted(k for _, k in self.ids(d, "plural-literal-one")), ["a", "b", "d"])

    def test_x_id_leak_is_named(self):
        _, d, _ = self.lint(*self.VUE)
        f = [x for x in d["findings"] if x["id"] == "tag-mismatch"][0]
        self.assertIn("leaked inline-tag markers", f["message"])
        self.assertIn('<x id="1"/>', f["message"])
        self.assertEqual(f["leaked_markers"], ['<x id="1"/>'])
        self.assertEqual([(x["key"], x["lang"]) for x in d["tag_leaks"]], [("alerts.select_all", "es")])
        _, out, _ = self.lint(*self.VUE, "--format", "text")
        self.assertIn("translation-tool tag leaks", out)

    def test_suffix_keys_are_plural_only_with_a_sibling_form(self):
        _, d, _ = self.lint(*self.VUE)
        keys = {f["key"] for f in d["findings"] if f["id"].startswith("plural-category")}
        fam = [f for f in d["findings"] if f["id"] == "plural-hand-split-family"]
        self.assertEqual([(f["key"], f["severity"]) for f in fam], [("billing.label_*", "info")])   # label_one + label_many: ONE family, info
        self.assertIn("confirm intended", fam[0]["message"])
        self.assertNotIn("billing.label", keys)
        self.assertFalse(any("limit_part" in (k or "") for k in keys))       # part_one + part_two: two paragraphs
        _, d, _ = self.lint(*self.VUE, "--plural-suffix", "on")
        self.assertTrue(any("limit_part" in (f["key"] or "") for f in d["findings"] if f["id"].startswith("plural-category")))
        _, d, _ = self.lint(*self.VUE, "--plural-suffix", "off")
        self.assertFalse(any((f["key"] or "").startswith("billing.label") for f in d["findings"] if f["id"].startswith("plural-category")))

    def test_postfix_feature_keeps_suffix_plurals_on(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "l"))
            with open(os.path.join(t, "localazy.json"), "w") as fh:
                json.dump({"upload": {"features": ["plural_postfix_us"]}}, fh)
            with open(os.path.join(t, "package.json"), "w") as fh:
                json.dump({"dependencies": {"vue-i18n": "11"}}, fh)
            with open(os.path.join(t, "l", "en.json"), "w") as fh:
                json.dump({"part_one": "One", "part_two": "Two"}, fh)
            _, d, _ = self.lint("--source", os.path.join(t, "l", "en.json"), cwd=t)
            self.assertEqual(d["context"]["plural_suffix_keys"], "on")
            self.assertTrue(any(f["id"] == "plural-category-missing" for f in d["findings"]))

    def test_category_name_table_is_not_a_plural(self):
        _, d, _ = self.lint(*self.VUE)
        self.assertFalse([f for f in d["findings"] if (f["key"] or "").startswith("phrase.plural") and f["id"].startswith("plural-")])

    def test_plural_pipe_count_only_when_too_few_and_no_custom_rules(self):
        _, d, _ = self.lint("--source", "vue-norules/locales/en.json", "--targets", "vue-norules/locales/*.json")
        self.assertEqual(sorted(l for l, _ in self.ids(d, "plural-pipe-count")), ["cs", "ru"])      # es with two forms is fine
        _, d, _ = self.lint(*self.VUE)
        self.assertEqual(self.ids(d, "plural-pipe-count"), [])                # cs has 3 forms and localazy needs 3
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(os.path.join(FIX, "vue-norules"), os.path.join(t, "app"))
            with open(os.path.join(t, "app", "i18n.ts"), "w") as fh:
                fh.write("export const pluralRules = { ru: (n) => 0 };\n")
            _, d, _ = self.lint("--source", "locales/en.json", "--targets", "locales/ru.json", "locales/cs.json", cwd=os.path.join(t, "app"))
            self.assertEqual(self.ids(d, "plural-pipe-count"), [])
            self.assertTrue(any("custom pluralRules" in n for n in d["notes"]), d.get("notes"))

    def test_missing_keys_summary(self):
        _, d, _ = self.lint(*self.VUE, "--missing-keys")
        rows = {r["lang"]: r for r in d["missing_keys"]}
        self.assertEqual(rows["cs"]["missing"] + rows["cs"]["extra"] > 0, True)
        miss = [f for f in d["findings"] if f["id"] == "key-missing"]
        self.assertEqual(len(miss), 2)                                       # cs and es: one finding each, not one per key
        self.assertTrue(all("count" in f and "sample" in f for f in miss))
        _, d2, _ = self.lint(*self.VUE)
        self.assertGreater(len([f for f in d2["findings"] if f["id"] == "key-missing"]), 10)
        self.assertNotIn("missing_keys", d2)

    def test_unused_vs_maybe_dynamic(self):
        _, d, _ = self.lint("--source", "unused/en.json", "--unused", "unused/src")
        unused = sorted(f["key"] for f in d["findings"] if f["id"] == "unused-key")
        dyn = sorted(f["key"] for f in d["findings"] if f["id"] == "maybe-dynamic-key")
        self.assertEqual(unused, ["home.legacy", "plain_unused"])
        self.assertEqual(dyn, ["common.api.x", "common.api.y", "errors.a", "errors.b"])   # 'common.api' is a key path used as a literal
        self.assertTrue(any("under runtime-built prefixes" in n for n in d["notes"]))

    def test_unused_keeps_vendor_folders_of_the_app(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "src", "components", "vendor"))
            with open(os.path.join(t, "src", "components", "vendor", "A.vue"), "w") as fh:
                fh.write("<template>{{ $t('vendor.title') }}</template>\n")
            with open(os.path.join(t, "en.json"), "w") as fh:
                json.dump({"vendor": {"title": "Vendor"}}, fh)
            _, d, _ = self.lint("--source", "en.json", "--unused", "src", cwd=t)
            self.assertEqual([f for f in d["findings"] if f["id"] == "unused-key"], [])

    def test_developer_english_source_equals_english_target(self):
        with tempfile.TemporaryDirectory() as t:
            for name, val in (("xxa.json", "Save the file"), ("en.json", "Save the file"), ("de.json", "Datei speichern")):
                with open(os.path.join(t, name), "w") as fh:
                    json.dump({"save": val}, fh)
            _, d, _ = self.lint("--source", "xxa.json", "--targets", "en.json", "de.json", "--source-lang", "xxa", cwd=t)
            self.assertEqual(d["findings"], [])



class ConfigAllAndNameTheseBlock(unittest.TestCase):
    """name-these block, html-in-translation, --config --all, identical summary, hand-split family."""

    def lint(self, *args, cwd=FIX):
        p = subprocess.run([sys.executable, "-I", LINT] + list(args), cwd=cwd, capture_output=True, text=True)
        return p.returncode, (json.loads(p.stdout) if p.stdout.startswith("{") else p.stdout), p.stderr

    def monorepo(self, tmp):
        def w(rel, obj):
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(obj if isinstance(obj, str) else json.dumps(obj, indent=2))
        w("apps/shop/localazy.json", {"upload": {"features": ["plural_pipeline"], "files": [
            {"pattern": "src/**/locale/xxa.json", "lang": "inherited", "path": "${path}"},
            {"group": "non-source", "pattern": "src/**/locale/*.json", "excludes": ["src/**/locale/xxa.json"], "lang": "${autodetectLang}"}]},
            "download": {"files": "${path}/${lang}.json"}})
        w("apps/shop/package.json", {"dependencies": {"vue-i18n": "11"}})
        w("apps/shop/src/alerts/locale/xxa.json", {"approved": "1 order was shipped | {count} orders were shipped",
                                                   "see": "See {markup} now", "ok": "Dashboard", "title": "Welcome to the new dashboard",
                                                   "label_one": "one thing", "label_many": "many things"})
        w("apps/shop/src/alerts/locale/es.json", {"approved": "Se envio <x id=\"1\"/> pedido | {count} pedidos",
                                                  "see": "Ver <span class=\"b\">ya</span>", "ok": "Dashboard", "title": "Welcome to the new dashboard",
                                                  "label_one": "una cosa", "label_many": "muchas cosas"})
        w("apps/shop/src/alerts/locale/de.json", {"approved": "{count} Bestellung | {count} Bestellungen", "see": "Siehe {markup}", "ok": "Dashboard",
                                                  "title": "Willkommen", "label_one": "eine", "label_many": "viele"})
        w("apps/shop/src/team/locale/xxa.json", {"hello": "Hello {name}"})
        w("apps/shop/src/team/locale/de.json", {"hello": "Hallo {name}"})
        w("packages/ui/localazy.json", {"upload": {"files": [{"pattern": "src/locales/xxa.json", "lang": "inherited"}]},
                                        "download": {"files": "src/locales/${lang}.json"}})
        w("packages/ui/src/locales/xxa.json", {"close": "Close"})
        w("packages/ui/src/locales/de.json", {"close": "Schliessen"})

    def test_all_lints_every_set_in_one_run_with_a_merged_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            code, d, err = self.lint("--config", ".", "--all", cwd=tmp)
            self.assertEqual(code, 1, err)
            self.assertEqual(d["mode"], "config-all")
            self.assertEqual([(s["scope"], s["sets"]) for s in d["scopes"]], [("apps/shop", 2), ("packages/ui", 1)])
            self.assertEqual({(s["scope"], s["module"]) for s in d["sets"]}, {("apps/shop", "alerts"), ("apps/shop", "team"), ("packages/ui", "src/locales")})
            self.assertTrue(all("scope" in f and "module" in f for f in d["findings"]))
            self.assertEqual(sorted(d["summary"]["by_language"]), ["(source files)", "de", "es"])
            self.assertEqual(d["summary"]["by_language"]["de"]["files"], 3)
            names = {n["id"]: n for n in d["name_these"]}
            self.assertEqual(names["plural-literal-one"]["count"], 1)
            self.assertEqual(names["xliff-tag-leak"]["count"], 1)
            self.assertEqual(names["html-in-translation"]["count"], 1)
            self.assertIn("also_run", d)
            code, d, err = self.lint("--config", "apps/shop/localazy.json", "--all", cwd=tmp)
            self.assertEqual([s["scope"] for s in d["scopes"]], ["apps/shop"])
            code, out, err = self.lint("--config", ".", "--all", "--format", "text", "--details", cwd=tmp)
            self.assertIn("NAME THESE", out)
            self.assertIn("== apps/shop :: alerts", out)
            self.assertIn("per language", out)
            self.assertTrue(out.rstrip().splitlines()[-1].lstrip().startswith("only if the i18n-scan-patterns skill is installed"))

    def test_all_needs_no_source_and_a_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            code, _, err = self.lint("--all", "--source", "x.json", cwd=tmp)
            self.assertEqual(code, 2)
            code, _, err = self.lint("--all", "--config", "nowhere", cwd=tmp)
            self.assertEqual(code, 2)
            self.assertIn("nowhere", err)

    def test_html_in_translation_is_its_own_error_and_names_the_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            _, d, _ = self.lint("--source", "apps/shop/src/alerts/locale/xxa.json", "--targets", "apps/shop/src/alerts/locale/es.json", cwd=tmp)
            f = [x for x in d["findings"] if x["id"] == "html-in-translation"]
            self.assertEqual([(x["key"], x["severity"], x["lang"]) for x in f], [("see", "error", "es")])
            self.assertEqual(f[0]["fragment"], '<span class="b">ya</span>')
            self.assertIn("verify at the usage site", f[0]["message"])
            self.assertFalse([x for x in d["findings"] if x["id"] == "tag-mismatch" and x["key"] == "see"])
            leak = [x for x in d["findings"] if x["id"] == "tag-mismatch" and x["key"] == "approved"]
            self.assertEqual(len(leak), 1)                                   # the <x id> leak keeps its own message
            self.assertEqual(d["tag_leaks"][0]["markers"], 1)

    def test_name_these_block_is_first_in_text_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            _, out, _ = self.lint("--source", "apps/shop/src/alerts/locale/xxa.json", "--targets", "apps/shop/src/alerts/locale/*.json",
                                  "--format", "text", cwd=tmp)
            lines = out.splitlines()
            start = next(i for i, l in enumerate(lines) if l.startswith("NAME THESE"))
            first_finding = next(i for i, l in enumerate(lines) if " [" in l and ": error" in l)
            self.assertLess(start, first_finding)
            self.assertIn("* plural-literal-one: 1 source key(s)", out)
            self.assertIn("* xliff-tag-leak: 1 value(s)", out)
            self.assertIn("* html-in-translation: 1 value(s)", out)

    def test_identical_to_source_is_one_summary_per_file_unless_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            args = ["--source", "apps/shop/src/alerts/locale/xxa.json", "--targets", "apps/shop/src/alerts/locale/es.json"]
            _, d, _ = self.lint(*args, cwd=tmp)
            ident = [f for f in d["findings"] if f["id"] == "identical-to-source"]
            self.assertEqual(len(ident), 1)
            self.assertEqual((ident[0]["count"], ident[0]["multi_word"]), (2, 1))
            self.assertEqual(ident[0]["sample"], [{"key": "ok", "value": "Dashboard"}])
            self.assertEqual(ident[0]["multi_word_sample"][0]["key"], "title")
            _, d, _ = self.lint(*args, "--list-identical", cwd=tmp)
            self.assertEqual(len([f for f in d["findings"] if f["id"] == "identical-to-source"]), 2)

    def test_hand_split_family_is_one_info_not_a_plural_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            _, d, _ = self.lint("--config", ".", "--all", cwd=tmp)
            fam = [f for f in d["findings"] if f["id"] == "plural-hand-split-family"]
            self.assertEqual([(f["severity"], f["key"], f["scope"]) for f in fam], [("info", "label_*", "apps/shop")])
            self.assertIn("(label_one/label_many): confirm intended", fam[0]["message"])
            self.assertFalse([f for f in d["findings"] if f["id"] == "plural-category-missing"])

    def test_text_run_ends_with_one_command_list(self):
        _, out, _ = self.lint("--source", "parity/en.json", "--targets", "parity/cs.json", "--format", "text")
        tail = out.split("also run:")[1]
        self.assertIn("this script again: lint_catalog.py --source", tail)
        self.assertIn("--unused", tail)
        self.assertNotIn("localazy-", tail)              # no command of a skill that is not part of this set
        self.assertIn("only if the i18n-scan-patterns skill is installed, its scripts/scan.py", tail)
        self.assertNotIn("python3 i18n-", out)           # no path that assumes a skill folder in the working folder


class NoConfig(unittest.TestCase):
    """--no-config: no translation-tool config is looked for or opened (every run here is under the read hook)."""

    JSON_CONFIG = '{"upload": {"features": ["plural_postfix_us"]}}'

    def hooked(self, *args, cwd=FIX):
        """The lint as a child under the read hook: (exit code, JSON or text stdout, stderr)."""
        p = subprocess.run([sys.executable, "-I", "-c", READ_HOOK, ",".join(TOOL_FILES), LINT] + list(args), cwd=cwd,
                           capture_output=True, text=True)
        return p.returncode, (json.loads(p.stdout) if p.stdout.startswith("{") else p.stdout), p.stderr

    def assertNoRead(self, code, err):
        self.assertNotEqual(code, HOOK_EXIT, err)
        self.assertNotIn("READ-HOOK", err)

    def plant(self, folder, content=None):
        """Every file of TOOL_FILES in folder, with fixed harmless content (the JSON ones hold an upload feature)."""
        for name in TOOL_FILES:
            path = os.path.join(folder, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content or (self.JSON_CONFIG if name.endswith(".json") else "# planted by the test\n"))

    def app(self, tmp):
        """tmp/app: locales/en.json and de.json, src/App.vue, every tool file planted in app, locales and src."""
        for rel, text in (("app/locales/en.json", '{"used": "Used", "gone": "Gone {n}"}'),
                          ("app/locales/de.json", '{"used": "Benutzt", "gone": "Weg"}'),
                          ("app/src/App.vue", "<template>{{ $t('used') }}</template>\n")):
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        for sub in ("app", "app/locales", "app/src", "app/src/deep"):
            self.plant(os.path.join(tmp, sub))

    def test_the_table_is_i18n_starts_and_the_hook_catches_a_read(self):
        self.assertEqual(lint_catalog.TOOL_FILES, TOOL_FILES)
        self.assertEqual(list(TOOL_FILES), sorted(TOOL_FILES))
        with tempfile.TemporaryDirectory() as t:           # without the flag the same runs open a config: the hook is not vacuous
            self.app(t)
            code, _, err = self.hooked("--source", "app/locales/en.json", "--targets", "app/locales/de.json", cwd=t)
            self.assertEqual((code, err.strip()), (HOOK_EXIT, "READ-HOOK localazy.json"))
            os.remove(os.path.join(t, "app", "localazy.json"))
            os.remove(os.path.join(t, "app", "locales", "localazy.json"))
            code, _, err = self.hooked("--source", "app/locales/en.json", "--targets", "app/locales/*", cwd=t)
            self.assertEqual(code, HOOK_EXIT)
            self.assertTrue(err.startswith("READ-HOOK "), err)

    def test_a_config_above_the_catalog_is_not_looked_for(self):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(os.path.join(FIX, "vue"), os.path.join(t, "vue"))
            os.remove(os.path.join(t, "vue", "localazy.json"))
            self.plant(os.path.join(t, "vue"), '{"upload": {"features": ["plural_pipeline"]}}')
            args = ["--source", "vue/locales/xxa.json", "--targets", "vue/locales/fr.json", "vue/locales/cs.json"]
            _, before, _ = VueI18nPluralsAndKeys.lint(self, *args, cwd=t)
            self.assertEqual((before["context"]["profile_from"], before["profile"]), ("localazy.json", "localazy"))
            code, d, err = self.hooked("--no-config", *args, cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual(code, 1)
            self.assertEqual(d["context"], {"profile_from": "default", "library": "vue-i18n", "plural_suffix_keys": "strict",
                                            "library_reason": "package.json depends on vue-i18n"})
            self.assertNotIn("profile", d)                     # cldr, the unmarked default
        with tempfile.TemporaryDirectory() as t:              # plural suffixes: the rule of a project without a config
            os.makedirs(os.path.join(t, "l"))
            self.plant(t, '{"upload": {"features": []}}')
            with open(os.path.join(t, "l", "en.json"), "w") as fh:
                json.dump({"part_one": "One", "part_two": "Two"}, fh)
            _, before, _ = VueI18nPluralsAndKeys.lint(self, "--source", "l/en.json", cwd=t)
            self.assertEqual(before["context"]["plural_suffix_keys"], "strict")
            code, d, err = self.hooked("--no-config", "--source", "l/en.json", cwd=t)
            self.assertNoRead(code, err)
            self.assertNotIn("context", d)
            self.assertTrue(any(f["id"] == "plural-category-missing" for f in d["findings"]))

    def test_a_config_matched_by_the_targets_is_left_out_unread(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            hidden = ["app/locales/" + n for n in TOOL_FILES if n.startswith(".")]      # a glob `*` skips dot files: name them
            code, d, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/*", *hidden, cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual([x["file"] for x in d["targets"]], ["app/locales/de.json"])
            self.assertIn("--no-config: %d file(s) matched by --targets are translation-tool config files; left out, not read"
                          % len(TOOL_FILES), d["notes"])
            code, out, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/crowdin.yml",
                                         "app/locales/.tx/config", cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual(code, 2)
            self.assertIn("matched only translation-tool config files", err)

    def test_a_source_with_a_tool_file_name_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            for name in TOOL_FILES:
                code, _, err = self.hooked("--no-config", "--source", "app/locales/" + name, "--targets", "app/locales/de.json", cwd=t)
                self.assertNoRead(code, err)
                self.assertEqual(code, 2, name)
                self.assertIn("is a translation-tool config file; it is not read", err)

    def test_a_config_inside_the_unused_folder_is_skipped(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            code, d, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/de.json",
                                       "--unused", "app/src", "--fail-on", "error", cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual([f["key"] for f in d["findings"] if f["id"] == "unused-key"], ["gone"])
            code, _, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--unused", "auto", cwd=t)
            self.assertNoRead(code, err)
        with tempfile.TemporaryDirectory() as t:              # the walk skips the names even where their extension would be read
            self.plant(t, "TOOL-CANARY")
            self.plant(os.path.join(t, "sub"), "TOOL-CANARY")
            with open(os.path.join(t, "sub", "a.js"), "w") as fh:
                fh.write("t('used')\n")
            saved = lint_catalog.CODE_EXT
            lint_catalog.CODE_EXT = saved | {".json", ".yml", ".yaml", ".ini", ""}
            try:
                corpus = lint_catalog._read_corpus(t)
            finally:
                lint_catalog.CODE_EXT = saved
            self.assertIn("t('used')", corpus)
            self.assertNotIn("TOOL-CANARY", corpus)

    def link(self, target, path):
        """A symbolic link at `path` to `target` (relative); the test is skipped where links cannot be made."""
        try:
            os.symlink(target, path)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symbolic links are not available here")

    def test_a_linked_input_is_screened_by_its_resolved_name(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            self.link("crowdin.yml", os.path.join(t, "app", "locales", "fr.json"))          # a target named like a catalog
            code, d, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/*.json", cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual([x["file"] for x in d["targets"]], ["app/locales/de.json"])
            self.assertIn("--no-config: 3 file(s) matched by --targets are translation-tool config files; left out, not read",
                          d["notes"])                                   # the link and the two planted .json tool files
            self.link("../localazy.json", os.path.join(t, "app", "locales", "pt.json"))     # a source named like a catalog
            code, _, err = self.hooked("--no-config", "--source", "app/locales/pt.json", "--targets", "app/locales/de.json", cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual(code, 2)
            self.assertIn("is a translation-tool config file; it is not read", err)

    def test_a_linked_file_in_a_walked_folder_is_not_opened(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            with open(os.path.join(t, "app", "package.json"), "w") as fh:
                json.dump({"dependencies": {"vue-i18n": "11"}}, fh)                   # vue-i18n: the pluralRules walk runs too
            self.link("../crowdin.yml", os.path.join(t, "app", "src", "app.js"))
            self.link("../.weblate", os.path.join(t, "app", "src", "rules.ts"))
            code, d, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/de.json",
                                       "--unused", "app/src", "--fail-on", "error", cwd=t)
            self.assertNoRead(code, err)
            self.assertEqual(d["context"]["library"], "vue-i18n")
            self.assertEqual([f["key"] for f in d["findings"] if f["id"] == "unused-key"], ["gone"])
        with tempfile.TemporaryDirectory() as t:                 # a package.json that is a link to a tool file is not read
            self.app(t)
            self.link("crowdin.yml", os.path.join(t, "app", "package.json"))
            code, d, err = self.hooked("--no-config", "--source", "app/locales/en.json", "--targets", "app/locales/de.json", cwd=t)
            self.assertNoRead(code, err)
            self.assertNotIn("context", d)

    def test_refused_with_all_or_config_before_any_discovery(self):
        with tempfile.TemporaryDirectory() as t:
            self.app(t)
            self.plant(t)
            for args in (["--all"], ["--all", "--config", "."], ["--config", "localazy.json", "--source", "app/locales/en.json"],
                         ["--config", "app", "--source", "app/locales/en.json", "--targets", "app/locales/de.json"]):
                code, out, err = self.hooked("--no-config", *args, cwd=t)
                self.assertNoRead(code, err)
                self.assertEqual((code, out), (2, ""), args)
                self.assertIn("--no-config reads no translation-tool config", err)

    def test_without_the_flag_every_golden_is_byte_for_byte_and_with_it_nothing_changes_where_no_config_is(self):
        for name, args in CASES.items():
            with self.subTest(case=name):
                if name in ("unused", "vue-i18n"):
                    args = args + ["--fail-on", "info"]
                code, out, err = run(args)
                with open(os.path.join(EXPECTED, name + ".json"), encoding="utf-8") as fh:
                    self.assertEqual(out, fh.read())
                if name == "vue-i18n":                         # its catalogs sit below a localazy.json (the test above)
                    continue
                p = subprocess.run([sys.executable, "-I", "-c", READ_HOOK, ",".join(TOOL_FILES), LINT, "--no-config"] + args,
                                   cwd=FIX, capture_output=True, text=True)
                self.assertNoRead(p.returncode, p.stderr)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (code, out, err))

    def test_help_and_the_text_run_keep_the_flag(self):
        p = subprocess.run([sys.executable, "-I", LINT, "--help"], capture_output=True, text=True)
        self.assertIn("--no-config", p.stdout)
        code, out, err = self.hooked("--no-config", "--source", "parity/en.json", "--targets", "parity/cs.json", "--format", "text")
        self.assertNoRead(code, err)
        self.assertIn("this script again: lint_catalog.py --no-config --source parity/en.json --unused", out.split("also run:")[1])


class SummaryDetailsAndDenominators(unittest.TestCase):
    """Template literals are not dynamic keys, summary-by-default text, --details/--severity, denominators, summary.counts."""

    lint = ConfigAllAndNameTheseBlock.lint
    monorepo = ConfigAllAndNameTheseBlock.monorepo

    def test_plain_template_literals_are_not_dynamic_key_calls(self):
        _, d, _ = self.lint("--source", "templates/en.json", "--unused", "templates/src")
        c = d["summary"]["counts"]
        # fixture: 8 plain template literals (`${a} and ${b}`, `item-${i}`, ...) must not count; real sites are 5:
        # t(`ns.${x}`), :keypath="`kp.${x}`", t(someKey), $t(otherKey, ...), :keypath="dynamicPath"
        self.assertEqual((c["dynamic_key_calls"], c["dynamic_key_calls_variable"]), (5, 3))
        self.assertTrue(any(n.startswith("3 call(s) pass a variable as the whole key") for n in d["notes"]))
        by = {f["key"]: f["id"] for f in d["findings"]}
        self.assertEqual(by["ns.a"], "maybe-dynamic-key")           # prefix built inside t()
        self.assertEqual(by["kp.x"], "maybe-dynamic-key")           # prefix built inside :keypath
        self.assertEqual(by["status.open"], "maybe-dynamic-key")    # key-shaped template outside a call, real namespace
        self.assertEqual(by["css.never_used"], "unused-key")
        self.assertEqual(by["plain.unused"], "unused-key")
        self.assertEqual((c["unused_key"], c["maybe_dynamic_key"]), (2, 5))

    def test_maybe_dynamic_uses_the_same_rule(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "src"))
            with open(os.path.join(t, "en.json"), "w") as fh:
                json.dump({"item": {"a": "A"}, "ghost": {"b": "B"}}, fh)
            with open(os.path.join(t, "src", "x.js"), "w") as fh:
                fh.write("const cls = `item.${x}`;\nconst u = `${base}/ghost.${y}`;\n")   # strings, no key construction
            _, d, _ = self.lint("--source", "en.json", "--unused", "src", cwd=t)
            self.assertEqual({f["key"]: f["id"] for f in d["findings"]}, {"item.a": "maybe-dynamic-key", "ghost.b": "unused-key"})
            self.assertEqual(d["summary"]["counts"]["dynamic_key_calls"], 0)

    def many(self, tmp, n=120):
        self.monorepo(tmp)
        with open(os.path.join(tmp, "apps/shop/src/team/locale/xxa.json"), "w") as fh:
            json.dump({"k%03d" % i: "Value number %d" % i for i in range(n)}, fh)
        os.makedirs(os.path.join(tmp, "apps/shop/src/team/code"), exist_ok=True)

    def test_text_is_a_summary_by_default_and_details_lists_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.many(tmp)
            _, out, _ = self.lint("--config", "apps/shop/localazy.json", "--all", "--unused", "auto", "--format", "text", cwd=tmp)
            _, full, _ = self.lint("--config", "apps/shop/localazy.json", "--all", "--unused", "auto", "--format", "text", "--details", cwd=tmp)
            self.assertLess(len(out.splitlines()), 80)
            self.assertGreater(len(full.splitlines()), 120)
            self.assertIn("findings by rule", out)
            self.assertIn("... ", out)                                   # the long tail is cut
            self.assertIn("NAME THESE", out)
            self.assertIn("--details", out)
            self.assertTrue(out.rstrip().splitlines()[-1].lstrip().startswith("only if the i18n-scan-patterns skill is installed"))   # also run: stays
            _, d, _ = self.lint("--config", "apps/shop/localazy.json", "--all", "--unused", "auto", cwd=tmp)
            self.assertGreaterEqual(d["summary"]["by_id"]["unused-key"], 120)   # JSON is complete either way
            self.assertEqual(len([f for f in d["findings"] if f["id"] == "unused-key"]), d["summary"]["by_id"]["unused-key"])

    def test_severity_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.many(tmp, 10)
            code, d, _ = self.lint("--config", ".", "--all", "--unused", "auto", "--severity", "error", cwd=tmp)
            self.assertTrue(d["findings"] and all(f["severity"] == "error" for f in d["findings"]))
            self.assertGreater(d["summary"]["info"], 0)                    # the totals still count everything
            _, out, _ = self.lint("--config", ".", "--all", "--unused", "auto", "--severity", "warning", "--format", "text", cwd=tmp)
            self.assertNotIn("[unused-key]", out.split("per language")[-1])

    def test_per_language_denominator_with_absent_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            _, d, _ = self.lint("--config", "apps/shop/localazy.json", "--all", cwd=tmp)
            es = d["summary"]["by_language"]["es"]
            self.assertEqual((es["absent_files"], es["absent_keys"]), (1, 1))      # no es file for the `team` module (1 key)
            self.assertEqual(es["source_keys"], 7)
            self.assertEqual(es["missing_total"], es["missing"] + 1)
            self.assertEqual(d["absent_files"], [{"scope": "apps/shop", "module": "team", "lang": "es",
                                                 "source": "apps/shop/src/team/locale/xxa.json", "source_keys": 1}])
            _, out, _ = self.lint("--config", "apps/shop/localazy.json", "--all", "--format", "text", cwd=tmp)
            self.assertIn("incl. 1 absent file(s) (1 keys)", out)
            self.assertIn("source keys", out)

    def test_html_rule_counts_values_with_and_without_a_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.monorepo(tmp)
            for name, val in (("xxa", "Publish draft"), ("es", "<b>Publicar</b> borrador")):
                path = os.path.join(tmp, "apps/shop/src/alerts/locale/%s.json" % name)
                with open(path, encoding="utf-8") as fh:
                    obj = json.load(fh)
                obj["publish_draft"] = val
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(obj, fh)
            _, d, _ = self.lint("--config", "apps/shop/localazy.json", "--all", cwd=tmp)
            c = d["summary"]["counts"]
            self.assertEqual(c["html_in_translation"], 2)          # one with a {slot} source, one whose source has no slot at all
            self.assertEqual(c["xliff_tag_leak_values"], 1)
            self.assertEqual(c["tag_related"], 2 + 1 + c["tag_related_other"])
            self.assertEqual(c["plural_literal_one"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
