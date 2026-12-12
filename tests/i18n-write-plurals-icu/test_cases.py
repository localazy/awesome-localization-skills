#!/usr/bin/env python3
"""Run the i18n-write-plurals-icu tests (golden JSON + unit checks).

    python3 tests/run.py i18n-write-plurals-icu                   # run
    UPDATE_GOLDEN=1 python3 tests/run.py i18n-write-plurals-icu   # rewrite goldens (review the diff!)
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import sys
sys.dont_write_bytecode = True
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
SCRIPTS = os.path.join(SKILL, "scripts")
FIX = os.path.join(HERE, "fixtures")
EXPECTED = os.path.join(HERE, "expected")
sys.path.insert(0, SCRIPTS)
import cldr_plurals  # noqa: E402



def run(script, args):
    p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, script)] + args,
                       cwd=FIX, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def golden(test, name, got):
    test.assertEqual(got, testkit.golden(os.path.join(EXPECTED, name + ".json"), got))


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class PluralForms(unittest.TestCase):
    def test_table_golden(self):
        code, out, _ = run("plural_forms.py", ["en", "cs", "ru", "pl", "ar", "ja", "fr", "--format", "json"])
        self.assertEqual(code, 0)
        golden(self, "plural_forms", json.loads(out))

    def test_categories_match_cldr(self):
        want = {"en": ["one", "other"], "cs": ["one", "few", "many", "other"], "ru": ["one", "few", "many", "other"],
                "pl": ["one", "few", "many", "other"], "ar": ["zero", "one", "two", "few", "many", "other"],
                "ja": ["other"], "fr": ["one", "many", "other"]}
        for lang, cats in want.items():
            self.assertEqual(list(cldr_plurals.lookup(lang).categories), cats, lang)

    def test_example_numbers(self):
        C = cldr_plurals.category
        for n, c in ((1, "one"), (2, "few"), (5, "many"), (21, "one"), (1.5, "other"), (11, "many"), (0, "many")):
            self.assertEqual(C("ru", n), c, ("ru", n))
        for n, c in ((1, "one"), (2, "few"), (5, "many"), (22, "few"), (12, "many"), (25, "many")):
            self.assertEqual(C("pl", n), c, ("pl", n))
        for n, c in ((0, "zero"), (1, "one"), (2, "two"), (7, "few"), (11, "many"), (100, "other")):
            self.assertEqual(C("ar", n), c, ("ar", n))
        for n, c in ((1, "one"), (2, "few"), (5, "other"), ("1.5", "many")):
            self.assertEqual(C("cs", n), c, ("cs", n))
        self.assertEqual(C("ja", 1), "other")
        self.assertEqual(C("en", 0), "other")
        self.assertEqual(C("fr", 0), "one")
        self.assertEqual(C("fr", 1.5), "one")

    def test_number_flag(self):
        code, out, _ = run("plural_forms.py", ["ru", "--number", "1", "2", "5", "21", "1.5", "--format", "json"])
        self.assertEqual(json.loads(out)["results"][0]["numbers"],
                         {"1": "one", "2": "few", "5": "many", "21": "one", "1.5": "other"})

    def test_unknown_language_exit_3(self):
        code, out, err = run("plural_forms.py", ["xx"])
        self.assertEqual(code, 3)
        self.assertIn("not guessing", err)

    def test_skeleton(self):
        _, out, _ = run("plural_forms.py", ["ru", "--skeleton", "count", "--format", "json"])
        self.assertEqual(json.loads(out)["results"][0]["skeleton"],
                         "{count, plural, one {# ...} few {# ...} many {# ...} other {# ...}}")

    def test_ordinals(self):
        _, out, _ = run("plural_forms.py", ["en", "--ordinal", "--format", "json"])
        ex = json.loads(out)["results"][0]["examples"]
        self.assertEqual(ex["two"][:2], ["2", "22"])
        self.assertEqual(ex["few"][:2], ["3", "23"])


class IcuLint(unittest.TestCase):
    def test_valid_is_clean(self):
        code, out, _ = run("icu_lint.py", ["icu/valid.json", "--lang", "en"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["findings"], [])

    def test_invalid_golden(self):
        code, out, _ = run("icu_lint.py", ["icu/invalid.json"])
        self.assertEqual(code, 3)       # contains a MessageFormat 2 message
        got = json.loads(out)
        golden(self, "icu_invalid", got)
        ids = {f["key"]: f["id"] for f in got["findings"] if f["key"]}
        self.assertEqual(ids["no_other"], "icu-missing-other")
        self.assertEqual(ids["unbalanced"], "icu-parse-error")
        self.assertEqual(ids["bad_selector"], "icu-invalid-selector")
        self.assertEqual(ids["french_apostrophe"], "icu-unterminated-quote")
        self.assertEqual(ids["swallowed"], "icu-quoted-placeholder")
        self.assertEqual(ids["mf2"], "mf2-unsupported")

    def test_language_requirements(self):
        code, out, _ = run("icu_lint.py", ["-m", "{n, plural, one {# file} other {# files}}", "--lang", "ru", "--lang", "ja"])
        self.assertEqual(code, 1)
        msgs = [f["message"] for f in json.loads(out)["findings"]]
        self.assertTrue(any("['few', 'many']" in m and "ru" in m for m in msgs))
        self.assertTrue(any("'one'" in m and "ja" in m for m in msgs))     # ja never selects `one`

    def test_hardcoded_one_only_flagged_where_it_matters(self):
        msg = "{n, plural, one {1 file} other {# files}}"
        ru = json.loads(run("icu_lint.py", ["-m", msg, "--lang", "ru"])[1])["findings"]
        self.assertTrue(any(f["id"] == "icu-hardcoded-one" and f["severity"] == "warning" for f in ru))
        en = json.loads(run("icu_lint.py", ["-m", msg, "--lang", "en"])[1])["findings"]
        self.assertEqual([f["severity"] for f in en if f["id"] == "icu-hardcoded-one"], ["info"])   # not a warning for en

    def test_usage_and_inputs(self):
        self.assertEqual(run("icu_lint.py", [])[0], 2)
        self.assertEqual(run("icu_lint.py", ["nope.json"])[0], 3)
        self.assertEqual(run("icu_lint.py", ["--help"])[0], 0)
        self.assertEqual(run("plural_forms.py", ["--help"])[0], 0)


class Rewrites(unittest.TestCase):
    """Conditional-plural snippets and their reviewed ICU rewrites."""

    def setUp(self):
        with open(os.path.join(FIX, "rewrite_cases.json"), encoding="utf-8") as fh:
            self.cases = json.load(fh)

    def test_rewrites_are_valid_icu_for_english(self):
        for c in self.cases:
            code, out, _ = run("icu_lint.py", ["-m", c["icu"], "--lang", "en"])
            self.assertEqual(code, 0, c["name"] + out)

    def test_rewrites_need_more_forms_for_russian(self):
        for c in self.cases:
            _, out, _ = run("icu_lint.py", ["-m", c["icu"], "--lang", "ru"])
            ids = [f["id"] for f in json.loads(out)["findings"]]
            self.assertIn("plural-category-missing", ids, c["name"])

    def test_skeleton_uses_case_argument(self):
        for c in self.cases:
            _, out, _ = run("plural_forms.py", ["en", "--skeleton", c["arg"], "--format", "json"])
            self.assertTrue(json.loads(out)["results"][0]["skeleton"].startswith("{%s, plural," % c["arg"]))


class GettextHeaders(unittest.TestCase):
    def test_every_header_agrees_with_cldr(self):
        import plural_forms
        for code, (header, cats) in plural_forms.GETTEXT.items():
            m = re.match(r"nplurals=(\d+); plural=(.*?);?$", header)
            self.assertIsNotNone(m, code)
            self.assertEqual(int(m.group(1)), len(cats), code)
            seen = {}
            for n in range(0, 301):
                idx = plural_forms.eval_plural_expr(m.group(2), n)
                self.assertTrue(0 <= idx < len(cats), (code, n, idx))
                cat = cldr_plurals.category(code, n)
                self.assertEqual(cat, cats[idx], "%s: n=%d gets index %d (%s) but CLDR says %s" % (code, n, idx, cats[idx], cat))
                seen[idx] = True
            self.assertEqual(len(seen), len(cats), code + ": an index is never used for 0..300")

    def test_cli(self):
        code, out, _ = run("plural_forms.py", ["ru", "--gettext", "--format", "json"])
        self.assertEqual(code, 0)
        r = json.loads(out)["results"][0]
        self.assertTrue(r["plural_forms_header"].startswith("Plural-Forms: nplurals=3;"))
        self.assertEqual(r["msgstr_index_to_category"], {"0": "one", "1": "few", "2": "many"})
        self.assertEqual(run("plural_forms.py", ["lv", "--gettext"])[0], 3)       # deliberately not listed


class Regressions(unittest.TestCase):
    """Gaps found by asking the skill about languages and ordinals."""

    def test_languages_added_after_user_asked(self):
        for lang, cats in (("fil", ["one", "other"]), ("tl", ["one", "other"]), ("gd", ["one", "two", "few", "other"]),
                           ("mt", ["one", "two", "few", "many", "other"]), ("fil-PH", ["one", "other"])):
            code, out, _ = run("plural_forms.py", [lang, "--format", "json"])
            self.assertEqual(code, 0, lang)
            self.assertEqual(json.loads(out)["results"][0]["categories"], cats, lang)

    def test_unknown_language_still_exit_3(self):
        self.assertEqual(run("plural_forms.py", ["tlh"])[0], 3)
        self.assertEqual(run("plural_forms.py", ["xx-YY"])[0], 3)

    def test_selectordinal_categories_checked(self):
        msg = "{n, selectordinal, one{#st} two{#nd} few{#rd} other{#th}}"
        ids = {f["id"] for f in json.loads(run("icu_lint.py", ["-m", msg, "--lang", "de"])[1])["findings"]}
        self.assertEqual(ids, {"ordinal-category-extra"})                  # de only has `other`
        ids = {f["id"] for f in json.loads(run("icu_lint.py", ["-m", "{n, selectordinal, other{#.}}", "--lang", "en"])[1])["findings"]}
        self.assertEqual(ids, {"ordinal-category-missing"})
        self.assertEqual(run("icu_lint.py", ["-m", msg, "--lang", "en"])[0], 0)
        ids = {f["id"] for f in json.loads(run("icu_lint.py", ["-m", msg, "--lang", "sw"])[1])["findings"]}
        self.assertIn("ordinal-lang-unknown", ids)                         # no guess for a language outside the table

    def test_apostrophe_before_hash_in_plural(self):
        msg = "{n, plural, one {'# file} other {# files}}"
        out = json.loads(run("icu_lint.py", ["-m", msg])[1])
        self.assertEqual([f["id"] for f in out["findings"]], ["icu-unterminated-quote"])


class LocalazyProfile(unittest.TestCase):
    """Fact-check fix pass: Localazy's own forms and ICU conversion rules."""

    def pf(self, *args):
        code, out, err = run("plural_forms.py", list(args) + ["--format", "json"])
        return code, (json.loads(out) if out.strip() else None), err

    def lint(self, msg, *extra):
        code, out, _ = run("icu_lint.py", ["-m", msg, "--profile", "localazy"] + list(extra))
        return code, json.loads(out)["findings"]

    def test_forms_differ_from_cldr_where_the_report_says(self):
        want = {"ru": ["one", "few", "many"], "uk": ["one", "few", "many"], "pl": ["one", "few", "many"],
                "be": ["one", "few", "many"], "cs": ["one", "few", "other"], "sk": ["one", "few", "other"],
                "lt": ["one", "few", "other"], "fr": ["one", "other"], "es": ["one", "other"], "it": ["one", "other"],
                "pt": ["one", "other"], "pt-PT": ["one", "other"], "ca": ["one", "other"],
                "he": ["one", "two", "many", "other"], "mt": ["one", "few", "many", "other"],
                "en": ["one", "other"], "ar": ["zero", "one", "two", "few", "many", "other"], "ja": ["other"]}
        for lang, cats in want.items():
            code, d, _ = self.pf(lang, "--profile", "localazy")
            self.assertEqual((code, d["results"][0]["categories"]), (0, cats), lang)
            self.assertEqual(d["results"][0]["profile"], "localazy")

    def test_default_profile_is_cldr_and_unchanged(self):
        code, d, _ = self.pf("ru")
        self.assertEqual(d["results"][0]["categories"], ["one", "few", "many", "other"])
        self.assertNotIn("profile", d["results"][0])

    def test_no_data_language_is_other_only_and_unknown_is_exit_3(self):
        code, d, _ = self.pf("ary", "--profile", "localazy")
        self.assertEqual((code, d["results"][0]["categories"]), (0, ["other"]))
        self.assertEqual(self.pf("xx", "--profile", "localazy")[0], 3)
        self.assertEqual(self.pf("tlh", "--profile", "localazy")[0], 3)

    def test_numbers_and_skeleton_and_gettext(self):
        code, d, _ = self.pf("ru", "--profile", "localazy", "--number", "1", "2", "5", "1.5", "--skeleton", "n")
        r = d["results"][0]
        self.assertEqual(r["numbers"], {"1": "one", "2": "few", "5": "many", "1.5": "many"})
        self.assertEqual(r["skeleton"], "{n, plural, one {# ...} few {# ...} many {# ...} other {# ...}}")   # ICU needs other
        self.assertEqual(r["authoritative"], "GET /projects/{projectId}/plurals")
        code, d, _ = self.pf("pl", "--gettext", "--profile", "localazy")
        self.assertEqual(d["results"][0]["localazy_import_by_position"], {"0": "one", "1": "few", "2": "many"})
        out = run("plural_forms.py", ["pl", "--gettext", "--profile", "localazy"])[1]
        self.assertIn("Localazy ignores this header on import", out)

    def test_category_only_languages_cldr_profile(self):
        code, d, _ = self.pf("br")
        self.assertEqual(d["results"][0]["categories"], ["one", "two", "few", "many", "other"])
        code, d, _ = self.pf("br", "--number", "3")
        self.assertIn("n/a", d["results"][0]["numbers"]["3"])

    def test_cldr_table_fixes_ff_hy_kab_lb_is(self):
        code, d, _ = self.pf("ff", "hy", "kab", "lb", "is", "--number", "1.5", "1.0")
        res = {r["language"]: r["numbers"] for r in d["results"]}
        for lang in ("ff", "hy", "kab"):
            self.assertEqual(res[lang]["1.5"], "one", lang)
        self.assertEqual(res["lb"]["1.0"], "one")
        self.assertEqual(res["is"]["1.5"], "other")

    def test_icu_conversion_rules(self):
        # English `=0` is not one of English's forms (one, other): stays a plain string
        _, f = self.lint("{n, plural, =0 {none} one {# file} other {# files}}", "--lang", "en")
        conv = [x for x in f if x["id"] == "localazy-icu-not-converted"]
        self.assertEqual(len(conv), 1)
        self.assertIn("=0", conv[0]["message"])
        self.assertIn("code reading", conv[0]["message"])
        # =5 and offset are never convertible
        _, f = self.lint("{n, plural, =5 {five} one {# file} other {# files}}", "--lang", "en")
        self.assertTrue(any("=5" in x["message"] for x in f))
        _, f = self.lint("{n, plural, offset:1 one {# file} other {# files}}", "--lang", "en")
        self.assertTrue(any("offset:1" in x["message"] for x in f))
        # Russian `other` is not a Localazy ru form
        _, f = self.lint("{n, plural, one {# файл} few {# файла} many {# файлов} other {# файла}}", "--lang", "ru")
        self.assertTrue(any(x["id"] == "localazy-icu-not-converted" and "other" in x["message"] for x in f))
        # a clean single plural spanning the whole string: nothing to report
        code, f = self.lint("{n, plural, one {# file} other {# files}}", "--lang", "en")
        self.assertEqual((code, f), (0, []))

    def test_two_convertible_plurals_and_select_stay_verbatim(self):
        _, f = self.lint("{a, plural, one {# cat} other {# cats}} {b, plural, one {# dog} other {# dogs}}", "--lang", "en")
        self.assertTrue(any("2 convertible plurals" in x["message"] and "verbatim" in x["message"] for x in f))
        _, f = self.lint("{g, select, male {He} other {They}} left", "--lang", "en")
        self.assertTrue(any("select and selectordinal are never converted" in x["message"] for x in f))
        _, f = self.lint("{n, selectordinal, one {#st} two {#nd} few {#rd} other {#th}}", "--lang", "en")
        self.assertTrue(any("never converted" in x["message"] for x in f))

    def test_text_around_plural_is_duplicated_into_branches(self):
        _, f = self.lint("You have {n, plural, one {# file} other {# files}} left.", "--lang", "en")
        rt = [x for x in f if x["id"] == "localazy-icu-round-trip"]
        self.assertEqual(len(rt), 1)
        self.assertIn("every branch", rt[0]["message"])

    def test_russian_without_other_is_info_not_error(self):
        code, f = self.lint("{n, plural, one {# файл} few {# файла} many {# файлов}}", "--lang", "ru")
        self.assertEqual(code, 0)
        self.assertEqual([(x["id"], x["severity"]) for x in f], [("icu-missing-other", "info")])
        code, out, _ = run("icu_lint.py", ["-m", "{n, plural, one {# файл} few {# файла} many {# файлов}}", "--lang", "ru"])
        self.assertEqual(code, 1)                                          # plain ICU/CLDR: `other` is required

    def test_apostrophe_is_softened_under_localazy(self):
        msg = "L'{name}"
        cldr = json.loads(run("icu_lint.py", ["-m", msg])[1])["findings"]
        lz = json.loads(run("icu_lint.py", ["-m", msg, "--profile", "localazy"])[1])["findings"]
        self.assertEqual([f["severity"] for f in cldr], ["error"])
        self.assertEqual([f["severity"] for f in lz], ["warning"])
        self.assertIn("never applies ICU quoting", lz[0]["message"])


class UsageErrorsHintsAndRoundTrips(unittest.TestCase):
    def test_bad_number_is_a_usage_error_not_a_traceback(self):
        code, out, err = run("plural_forms.py", ["ru", "--number", "1,5"])
        self.assertEqual(code, 2)
        self.assertIn("decimal point", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_in_cldr_but_known_to_localazy_gets_a_hint(self):
        code, out, err = run("plural_forms.py", ["ary"])
        self.assertEqual(code, 3)
        self.assertIn("--profile localazy", err)

    def test_round_trip_message_names_the_real_surrounding_text(self):
        out = json.loads(run("icu_lint.py", ["-m", "You have {n, plural, one {# file} other {# files}} left.",
                                             "--lang", "en", "--profile", "localazy"])[1])["findings"]
        msg = [f["message"] for f in out if f["id"] == "localazy-icu-round-trip"][0]
        self.assertIn("before: 'You have'", msg)
        self.assertIn("after: 'left.'", msg)


class SharedCopies(unittest.TestCase):
    def test_copies_identical(self):
        # canonical copy of cldr_plurals.py lives here; tokens.py is shared with i18n-lint-catalogs
        pairs = (("cldr_plurals.py", "../../i18n-lint-catalogs/scripts/cldr_plurals.py"),
                 ("localazy_plural_forms.json", "../../i18n-lint-catalogs/scripts/localazy_plural_forms.json"),
                 ("tokens.py", "../../i18n-lint-catalogs/scripts/tokens.py"))
        for name, rel in pairs:
            other = os.path.join(SCRIPTS, rel)
            if os.path.exists(other):
                self.assertEqual(sha(os.path.join(SCRIPTS, name)), sha(other), name + " copy drifted")


class VueRecipe(unittest.TestCase):
    """Regression: the vue-i18n ru rule in library-recipes.md picked the wrong form for 0 and 1 with
    the three choices Localazy stores for ru and pl. The recipe code is run here with node when node exists."""

    def test_recipe_rule_picks_the_right_form(self):
        import shutil
        import tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        with open(os.path.join(SKILL, "references", "library-recipes.md"), encoding="utf-8") as fh:
            text = fh.read()
        sec = text[text.index("## vue-i18n"):text.index("## react-intl")]
        code = re.search(r"```js\n(const rule .*?)createI18n\(", sec, re.S).group(1)
        js = code + """
const out = {}
for (const [loc, nums] of [['ru', [0, 1, 2, 4, 5, 11, 21, 22, 25, 1.5]], ['pl', [0, 1, 2, 5, 12, 22, 25, 1.5]]]) {
  const f = rule(loc, ['one', 'few', 'many']); out[loc] = nums.map(n => f(n, 3))
}
console.log(JSON.stringify(out))
"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.js")
            with open(path, "w") as fh:
                fh.write(js)
            p = subprocess.run([node, path], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        self.assertEqual(got["ru"], [2, 0, 1, 1, 2, 2, 0, 1, 2, 2])
        self.assertEqual(got["pl"], [2, 0, 1, 2, 2, 1, 2, 2])
        self.assertNotIn("choicesLength < 4", text)


class PlaygroundRegressions(unittest.TestCase):
    """Cases found by running the skill on real demo and open-source apps (2026-11-29)."""

    def ids(self, msg, lang, extra=()):
        code, out, err = run("icu_lint.py", ["-m", msg, "--lang", lang] + list(extra))
        return code, [(f["id"], f["severity"]) for f in json.loads(out)["findings"]]

    def test_exact_one_covers_one_only_where_one_is_exactly_1(self):
        msg = "{n, plural, =1 {a} other {b}}"
        self.assertEqual(self.ids(msg, "en"), (0, []))
        self.assertEqual(self.ids(msg, "de"), (0, []))
        self.assertEqual(self.ids(msg, "ru")[1][0], ("plural-category-missing", "error"))     # ru `one` is 1, 21, 31 ...
        self.assertEqual(self.ids(msg, "pt")[1][0], ("plural-category-missing", "error"))     # pt `one` is 0 and 1

    def test_ordinals_for_uk_and_vi(self):
        out = run("plural_forms.py", ["uk", "--ordinal"])[1]
        self.assertIn("few (3 23 33 43)", out)
        out = run("plural_forms.py", ["vi", "--ordinal"])[1]
        self.assertIn("one (1)", out)
        code, ids = self.ids("{n, selectordinal, few {#-e} other {#-e}}", "uk")
        self.assertEqual(ids, [])

    def test_ordinal_table_agrees_with_intl_pluralrules(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("node not installed")
        sys.path.insert(0, SCRIPTS)
        import plural_forms
        langs = sorted(plural_forms.ORDINALS)
        js = ("const o={};for(const l of %s){const r=new Intl.PluralRules(l,{type:'ordinal'});"
              "o[l]=Array.from({length:301},(_,i)=>r.select(i));}console.log(JSON.stringify(o))" % json.dumps(langs))
        got = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        if got.returncode != 0:
            self.skipTest("node failed")
        table = json.loads(got.stdout)
        for lang in langs:
            fn = plural_forms.ORDINALS[lang][1]
            for n in range(301):
                self.assertEqual(fn(n), table[lang][n], (lang, n))

    def test_regex_quantifiers_angular_args_mustache_and_offset(self):
        self.assertEqual(self.ids(r"^(?<Q>\d{1,5}\s\d{1,5})", "en"), (0, []))
        self.assertEqual(self.ids("Welcome back, {$name}!", "en"), (0, []))              # Angular placeholder, not MF2
        self.assertEqual(self.ids("{{count}} {n, plural, one {x}}", "en")[1][0][0], "icu-missing-other")
        self.assertEqual(self.ids("{n, plural, offset: 1 =0 {a} one {b} other {b # c}}", "en"), (0, []))

    def test_line_numbers_follow_the_path_and_big_files_are_fast(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "en.json")
            with open(path, "w") as fh:
                fh.write('{\n"a": {"title": "ok"},\n"b": {\n"title": "{n, plural, one {x}}"},\n"title": "L\'{name}"\n}\n')
            findings = json.loads(run("icu_lint.py", [path, "--lang", "en"])[1])["findings"]
            self.assertEqual({(f["key"], f["line"]) for f in findings}, {("b.title", 4), ("title", 5)})
            big = os.path.join(tmp, "big.json")
            with open(big, "w") as fh:
                json.dump({"k%d" % i: "{n, plural, one {# item} other {# items}}" for i in range(20000)}, fh, indent=1)
            t0 = time.time()
            self.assertEqual(run("icu_lint.py", [big, "--lang", "en"])[0], 0)
            self.assertLess(time.time() - t0, 20)

    def test_deep_nesting_is_a_finding_not_a_traceback(self):
        msg = "{a, select, other {" * 900 + "x" + "}}" * 900
        code, out, err = run("icu_lint.py", ["-m", msg, "--lang", "en"])
        self.assertNotIn("Traceback", err)
        self.assertEqual(code, 1)

    def test_gettext_header_for_plain_pt(self):
        self.assertEqual(run("plural_forms.py", ["pt", "--gettext"])[0], 0)

    def test_the_generic_repair_recipe_names_no_vendor(self):
        # the "any library" recipe runs in repositories without Localazy: its upload step lives in the optional reference
        with open(os.path.join(SKILL, "SKILL.md")) as fh:
            recipe = fh.read().split("## Fix a hardcoded `1` in the singular", 1)[1].split("\n## ", 1)[0]
        self.assertIn("using the project's translation workflow", recipe)
        for word in ("re-upload", "upload the source", "Localazy AI", "Localazy flags"):
            self.assertNotIn(word, recipe)
        with open(os.path.join(SKILL, "references", "localazy-notes.md")) as fh:
            self.assertIn("Localazy flags the translations of a changed source string as source-changed", fh.read())

    def test_angular_recipe_warns_about_hash_ids_of_nested_plurals(self):
        with open(os.path.join(SKILL, "references", "library-recipes.md")) as fh:
            txt = fh.read()
        self.assertIn('i18n="@@cart.count"', txt)
        self.assertIn("its OWN message with its own hash id", txt)


if __name__ == "__main__":
    unittest.main(verbosity=1)
