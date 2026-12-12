#!/usr/bin/env python3
"""Run the i18n-scan-patterns tests.

    python3 tests/run.py i18n-scan-patterns                   # run
    UPDATE_GOLDEN=1 python3 tests/run.py i18n-scan-patterns   # rewrite goldens (review the diff before committing!)

Precision rule: `clean/` and `tricky/` must yield ZERO findings. Every false positive
found in the wild becomes a new file under tricky/.
"""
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
SCAN = os.path.join(SKILL, "scripts", "scan.py")
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import redact  # noqa: E402
FIX = os.path.join(HERE, "fixtures")
EXPECTED = os.path.join(HERE, "expected", "positive.json")


def scan(args, cwd=FIX, text=True):
    """The scanner's exit code, stdout and stderr. Most tests read the messages, so they pass --show-text; text=False runs the
    default, which prints no text of the scanned files."""
    p = subprocess.run([sys.executable, "-I", SCAN] + args + (["--show-text"] if text else []), cwd=cwd, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def compact(out):
    data = json.loads(out)
    keep = ("files_scanned", "findings", "by_rule", "files_skipped")
    return {"summary": {k: data["summary"][k] for k in keep},
            "findings": [{"file": f["file"], "line": f["line"], "rule": f["rule"], "severity": f["severity"],
                          "message": f["message"]} for f in data["findings"]]}


class Positives(unittest.TestCase):
    def test_golden(self):
        code, out, err = scan(["positive"], text=False)                  # the golden is the default output: no scanned text
        self.assertEqual(code, 1, err)
        got = compact(out)
        self.assertEqual(got, testkit.golden(EXPECTED, got))

    def test_every_rule_fires(self):
        got = compact(scan(["positive"])[1])
        rules = {f["rule"] for f in got["findings"]}
        self.assertEqual(rules, {"R-CONCAT", "R-FRAGMENT", "R-PLURAL-CONDITIONAL", "R-PLURAL-MISSING",
                                 "R-HARDCODED", "R-FORMAT-CODE", "R-FORMAT-CATALOG", "R-ORDER", "R-FIXEDWIDTH", "R-CASE", "R-HTML",
                                 "R-DYNAMIC-KEY", "R-POSITIONAL", "R-DATA-TABLE", "R-DEFAULT-STRING", "R-MAILTO"})

    def test_each_rule_is_selected_and_excluded_on_its_own(self):
        # --rules X alone gives exactly the X findings of the full scan, --exclude-rules X exactly the rest, in every format
        full = {(f["file"], f["line"], f["rule"]) for f in json.loads(scan(["positive"], text=False)[1])["findings"]}
        for rid in redact_rules():
            own = {x for x in full if x[2] == rid}
            self.assertTrue(own, rid)
            got = {(f["file"], f["line"], f["rule"]) for f in json.loads(scan(["positive", "--rules", rid], text=False)[1])["findings"]}
            self.assertEqual(got, own, rid)
            got = {(f["file"], f["line"], f["rule"]) for f in json.loads(scan(["positive", "--exclude-rules", rid], text=False)[1])["findings"]}
            self.assertEqual(got, full - own, rid)
            for fmt in (["--format", "text"], ["--format", "text", "--details"]):
                code, out, _e = scan(["positive", "--rules", rid] + fmt, text=False)
                self.assertEqual(code, 1, (rid, fmt))
                self.assertIn("[%s]" % rid, out)
                self.assertEqual(set(re.findall(r"\[(R-[A-Z-]+)\]", out)), {rid}, (rid, fmt))
                self.assertNotIn("[%s]" % rid, scan(["positive", "--exclude-rules", rid] + fmt, text=False)[1], (rid, fmt))

    def test_expected_lines(self):
        got = {(f["file"], f["line"], f["rule"]) for f in compact(scan(["positive"])[1])["findings"]}
        for want in (("positive/concat.js", 2, "R-CONCAT"), ("positive/concat.js", 5, "R-CONCAT"),
                     ("positive/concat.vue", 7, "R-HARDCODED"), ("positive/plural_conditional.tsx", 2, "R-PLURAL-CONDITIONAL"),
                     ("positive/locales/plural_missing.json", 2, "R-PLURAL-MISSING"),
                     ("positive/python_gettext.py", 5, "R-CONCAT"), ("positive/kotlin.kt", 5, "R-CONCAT"),
                     ("positive/res/values/strings.xml", 2, "R-PLURAL-MISSING"), ("positive/locales/order.json", 2, "R-ORDER")):
            self.assertIn(want, got)
        # correct usages sitting next to the bad ones must not be reported
        for ok in (("positive/python_gettext.py", 7, "R-CONCAT"), ("positive/locales/plural_missing.json", 3, "R-PLURAL-MISSING"),
                   ("positive/locales/plural_missing.json", 5, "R-PLURAL-MISSING"), ("positive/locales/plural_missing.json", 7, "R-PLURAL-MISSING"),
                   ("positive/locales/order.json", 4, "R-ORDER"), ("positive/locales/fragments.json", 6, "R-FRAGMENT"),
                   ("positive/res/values/strings.xml", 5, "R-PLURAL-MISSING")):
            self.assertNotIn(ok, got)

    def test_no_duplicate_hardcoded_on_concat_lines(self):
        got = compact(scan(["positive/concat.js"])[1])["findings"]
        self.assertEqual([f["rule"] for f in got if f["line"] == 3], ["R-CONCAT"])


class Precision(unittest.TestCase):
    def test_clean_has_zero_findings(self):
        code, out, _ = scan(["clean", "--exclude-rules", "R-DYNAMIC-KEY"])     # an inventory rule (info), tested on its own
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["findings"], [])
        self.assertGreaterEqual(json.loads(out)["summary"]["files_scanned"], 4)

    def test_tricky_true_negatives_have_zero_findings(self):
        code, out, _ = scan(["tricky", "--exclude-rules", "R-DYNAMIC-KEY"])
        data = json.loads(out)
        self.assertEqual(data["findings"], [], data["findings"])
        self.assertEqual(code, 0)
        self.assertGreaterEqual(data["summary"]["files_scanned"], 7)

    def test_suppression_comments(self):
        code, out, _ = scan(["tricky/ignored.js", "tricky/ignored_file.js"])
        self.assertEqual(code, 0, out)


class Options(unittest.TestCase):
    def test_rule_selection(self):
        got = compact(scan(["positive", "--rules", "R-FORMAT"])[1])          # the old id means both halves
        self.assertEqual({f["rule"] for f in got["findings"]}, {"R-FORMAT-CODE", "R-FORMAT-CATALOG"})
        got = compact(scan(["positive", "--rules", "R-FORMAT-CODE"])[1])
        self.assertEqual({f["rule"] for f in got["findings"]}, {"R-FORMAT-CODE"})
        got = compact(scan(["positive", "--exclude-rules", "R-FORMAT"])[1])
        self.assertFalse({f["rule"] for f in got["findings"]} & {"R-FORMAT-CODE", "R-FORMAT-CATALOG", "R-FORMAT"})
        got = compact(scan(["positive", "--exclude-rules", "R-CONCAT,R-HARDCODED"])[1])
        self.assertNotIn("R-CONCAT", {f["rule"] for f in got["findings"]})

    def test_min_severity(self):
        got = compact(scan(["positive", "--min-severity", "warning"])[1])
        self.assertNotIn("R-FIXEDWIDTH", {f["rule"] for f in got["findings"]})

    def test_text_format_has_file_line(self):
        code, out, _ = scan(["positive/concat.js", "--format", "text"])
        self.assertIn("positive/concat.js:2: warning [R-CONCAT]", out)
        self.assertIn("fix:", out)

    def test_exit_codes(self):
        self.assertEqual(scan(["nope"])[0], 2)
        self.assertEqual(scan(["positive", "--rules", "R-NOPE"])[0], 2)
        self.assertEqual(scan(["--help"])[0], 0)
        self.assertEqual(scan([])[0], 2)

    def test_catalog_flag_forces_catalog_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "copy.json"), "w") as fh:
                fh.write('{\n  "k": "Hello, "\n}\n')
            self.assertEqual(json.loads(scan(["copy.json"], cwd=tmp)[1])["findings"], [])
            got = json.loads(scan(["copy.json", "--catalog", "copy.json"], cwd=tmp)[1])["findings"]
            self.assertEqual([f["rule"] for f in got], ["R-FRAGMENT"])

    def test_test_dirs_skipped_unless_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "src", "__tests__"))
            for rel in ("src/a.js", "src/__tests__/b.js", "src/c.test.js"):
                with open(os.path.join(tmp, rel), "w") as fh:
                    fh.write('alert("You have " + n + " items");\n')
            files = {f["file"] for f in json.loads(scan(["src"], cwd=tmp)[1])["findings"]}
            self.assertEqual(files, {"src/a.js"})
            files = {f["file"] for f in json.loads(scan(["src", "--include-tests"], cwd=tmp)[1])["findings"]}
            self.assertEqual(len(files), 3)


class DiffMode(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_only_added_lines_are_reported(self):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

        def git(*a):
            subprocess.run(["git"] + list(a), cwd=tmp, env=env, check=True, capture_output=True)

        with tempfile.TemporaryDirectory() as tmp:
            git("init", "-q")
            path = os.path.join(tmp, "a.js")
            with open(path, "w") as fh:
                fh.write('const old = t("Old " + user + " text");\nconst fine = t("ok");\n')
            git("add", ".")
            git("commit", "-q", "-m", "base")
            with open(path, "a") as fh:
                fh.write('const label = count === 1 ? "item" : "items";\nconst added = t("New " + name + " here");\n')
            git("add", ".")
            git("commit", "-q", "-m", "change")
            code, out, err = scan(["--diff", "HEAD~1...HEAD", "."], cwd=tmp)
            self.assertEqual(code, 1, err)
            got = [(f["file"], f["line"], f["rule"]) for f in json.loads(out)["findings"]]
            self.assertEqual(got, [("a.js", 3, "R-PLURAL-CONDITIONAL"), ("a.js", 4, "R-CONCAT")])
            full = json.loads(scan(["."], cwd=tmp)[1])["findings"]
            self.assertEqual(len(full), 3)                       # the old line is reported without --diff
            self.assertEqual(scan(["--diff", "no-such-ref", "."], cwd=tmp)[0], 2)


class Regressions(unittest.TestCase):
    """Misses and bugs found by running the skill on a React/Vue fixture app."""

    def test_idioms_that_were_missed(self):
        got = {(f["file"], f["line"], f["rule"]) for f in compact(scan(["positive"])[1])["findings"]}
        for want in (("positive/jsx_idioms.tsx", 5, "R-FORMAT-CODE"),        # `: ${total.toFixed(2)}` literal $ in JSX
                     ("positive/jsx_idioms.tsx", 6, "R-HARDCODED"),      # title={`Remove ${n} items`}
                     ("positive/jsx_idioms.tsx", 7, "R-CONCAT"),         # t() <b>{x}</b> t()
                     ("positive/jsx_idioms.tsx", 8, "R-CONCAT"),         # `${t('a')} ${name}`
                     ("positive/jsx_idioms.tsx", 9, "R-HARDCODED"),      # {count} file(s) selected
                     ("positive/jsx_idioms.tsx", 9, "R-PLURAL-CONDITIONAL"),
                     ("positive/jsx_idioms.tsx", 11, "R-HARDCODED"),     # {loading ? 'Loading...' : 'Done'}
                     ("positive/jsx_idioms.tsx", 12, "R-HARDCODED"),     # <a>terms</a>
                     ("positive/jsx_idioms.tsx", 13, "R-HARDCODED"),     # placeholder={'Search products'}
                     ("positive/jsx_idioms.tsx", 14, "R-PLURAL-CONDITIONAL"),  # unread !== 1 ? 's' : ''
                     ("positive/jsx_idioms.tsx", 15, "R-CONCAT"),        # {'Total: ' + total}
                     ("positive/vue_idioms.vue", 2, "R-CONCAT"),
                     ("positive/vue_idioms.vue", 3, "R-HARDCODED"),      # :aria-label="'Name'"
                     ("positive/vue_idioms.vue", 4, "R-CONCAT"),         # {{ 'Error: ' + error }}
                     ("positive/vue_idioms.vue", 5, "R-FORMAT-CODE"),         # {{ price.toFixed(2) }} EUR
                     ("positive/vue_idioms.vue", 6, "R-PLURAL-CONDITIONAL"),
                     ("positive/vue_idioms.vue", 10, "R-CONCAT")):       # this.$toast.success('..' + x)
            self.assertIn(want, got)

    def test_round2_idioms(self):
        got = {(f["file"], f["line"], f["rule"]) for f in compact(scan(["positive"])[1])["findings"]}
        for want in (("positive/idioms2.kt", 3, "R-HARDCODED"),         # title = "Settings"
                     ("positive/idioms2.kt", 4, "R-CONCAT"),            # .text = "You have " + count + " items"
                     ("positive/idioms2.kt", 5, "R-CONCAT"),            # .text = "You have $count items"
                     ("positive/idioms2.kt", 8, "R-CONCAT"),            # Compose Text("Hello $name")
                     ("positive/idioms2.py", 2, "R-PLURAL-MISSING"),    # _("Uploaded %d files") instead of ngettext
                     ("positive/idioms2.py", 3, "R-CONCAT"),            # flash(f"...")
                     ("positive/idioms2.svelte", 4, "R-CONCAT"),        # {$_('a')} {name} {$_('b')}
                     ("positive/idioms2.svelte", 5, "R-FORMAT-CODE")):       # €{price.toFixed(2)}
            self.assertIn(want, got)

    def test_catalog_in_dir_named_like_a_language_is_not_skipped(self):
        # a directory called foo/tmp/app/pkg must not be read as a language code and skip the catalog. The scan gets a
        # relative, fixed path from inside the temp folder: the temp folder's own random name (`tmpk3j1a_de` happens) would
        # otherwise reach the scanner and be read as a language
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tmp", "app", "pkg", "foo", "locales"))
            with open(os.path.join(tmp, "tmp", "app", "pkg", "foo", "locales", "messages.json"), "w") as fh:
                fh.write('{\n  "a": "Welcome to "\n}\n')
            code, out, _ = scan(["tmp", "--format", "json"], cwd=tmp)
            self.assertEqual(code, 1, out)
            self.assertEqual([f["rule"] for f in json.loads(out)["findings"]], ["R-FRAGMENT"])

    def test_paths_are_reported_as_given(self):
        code, out, _ = scan([os.path.join(FIX, "positive", "concat.js"), "--format", "json"], cwd=HERE)
        got = json.loads(out)["findings"][0]["file"]
        self.assertTrue(got.endswith("positive/concat.js") and not got.startswith(".."), got)

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_diff_head_reports_uncommitted_lines_only(self):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

        def git(*a):
            subprocess.run(["git"] + list(a), cwd=tmp, env=env, check=True, capture_output=True)

        with tempfile.TemporaryDirectory() as tmp:
            git("init", "-q")
            path = os.path.join(tmp, "a.js")
            with open(path, "w") as fh:
                fh.write('const old = t("Old " + user + " text");\n')
            git("add", ".")
            git("commit", "-q", "-m", "base")
            with open(path, "a") as fh:
                fh.write('const added = t("New " + name + " here");\n')
            with open(os.path.join(tmp, "new.js"), "w") as fh:        # untracked files are new code too
                fh.write('const x = t("Fresh " + who + " text");\n')
            got = sorted((f["file"], f["line"]) for f in json.loads(scan(["--diff", "HEAD", "."], cwd=tmp)[1])["findings"])
            self.assertEqual(got, [("a.js", 2), ("new.js", 1)])


class CatalogLinesMarkersAndTernaries(unittest.TestCase):
    def test_single_line_json_catalog_is_scanned(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "resources", "lang"))
            with open(os.path.join(d, "resources", "lang", "en.json"), "w", encoding="utf-8") as fh:
                fh.write('{ "sent": "%s sent %d files to %s", "ok": "OK" }\n')
            code, out, _ = scan(["resources"], cwd=d)
            rules = {f["rule"] for f in json.loads(out)["findings"]} if code == 1 else set()
            self.assertEqual(code, 1)
            self.assertIn("R-ORDER", rules)

    def test_jsx_element_ternary_on_any_count_name_is_a_plural_conditional(self):
        """A JSX element ternary on a count: `seatsLeft === 1 ? <p>1 seat remaining</p> : <p>{seatsLeft} seats remaining</p>`."""
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "A.jsx"), "w", encoding="utf-8") as fh:
                fh.write('export const A = ({ seatsLeft, step }) => (\n  <div>\n'
                         '    {seatsLeft === 1 ? <p>1 seat remaining</p> : <p>{seatsLeft} seats remaining</p>}\n'
                         '    {step === 1 ? <p>Welcome aboard</p> : <p>Keep going</p>}\n'
                         '    {step === 1 ? <Intro /> : <Outro />}\n  </div>\n)\n')
            code, out, _ = scan(["A.jsx", "--format", "json", "--rules", "R-PLURAL-CONDITIONAL"], cwd=d)
            lines = sorted(f["line"] for f in json.loads(out)["findings"] if f["rule"] == "R-PLURAL-CONDITIONAL")
            self.assertEqual(lines, [3])

    def test_end_of_line_marker_does_not_hide_the_next_line(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "A.jsx"), "w", encoding="utf-8") as fh:
                fh.write('export const A = () => (\n  <div>\n    <h2>Welcome back</h2> {/* i18n-scan-ignore */}\n'
                         '    <button>Save changes</button>\n  </div>\n)\n')
            code, out, _ = scan(["A.jsx", "--format", "json"], cwd=d)
            lines = sorted(f["line"] for f in json.loads(out)["findings"])
            self.assertEqual(lines, [4])                 # line 3 suppressed on its own line; line 4 still reported

    def test_comment_only_previous_line_still_suppresses(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "A.jsx"), "w", encoding="utf-8") as fh:
                fh.write('export const A = () => (\n  <div>\n    {/* i18n-scan-ignore: brand */}\n'
                         '    <button>Save changes</button>\n  </div>\n)\n')
            self.assertEqual(scan(["A.jsx"], cwd=d)[0], 0)

    def test_footer_counts_files_with_findings(self):
        code, out, _ = scan(["positive", "clean", "--format", "text"])
        self.assertRegex(out, r"\d+ finding\(s\) in \d+ file\(s\) with findings \(\d+ file\(s\) scanned\)")

    def test_angular_text_inside_a_link_within_an_i18n_parent_is_marked(self):
        html = ('<p i18n="@@intro">Read the <a href="/docs">documentation</a> first.</p>\n'
                '<p i18n>\n  Multi line <a href="x">linked text here</a>\n  more\n</p>\n'
                '<p>See the <a href="/docs">documentation page</a> first.</p>\n')
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.component.html"), "w", encoding="utf-8") as fh:
                fh.write(html)
            code, out, _ = scan(["a.component.html"], cwd=d)
        lines = [f["line"] for f in json.loads(out)["findings"] if f["rule"] == "R-HARDCODED"]
        self.assertEqual(lines, [6])                         # only the element without an i18n ancestor


class RulesForCommonAppPatterns(unittest.TestCase):
    """Rules for common app patterns (each fixture is an invented example of its pattern)."""

    def findings(self, path, rules=None):
        args = [path] + (["--rules", rules] if rules else [])
        return json.loads(scan(args)[1])["findings"]

    def at(self, path):
        return {(f["line"], f["rule"]) for f in self.findings(path)}

    def test_case_on_translation_and_html_sinks(self):
        got = self.at("positive/case_html.vue")
        self.assertIn((3, "R-CASE"), got)
        self.assertNotIn((4, "R-CASE"), got)
        by_line = {f["line"]: f for f in self.findings("positive/case_html.vue") if f["rule"] == "R-HTML"}
        self.assertEqual(by_line[5]["severity"], "info")           # unknown content
        self.assertEqual(by_line[6]["severity"], "warning")        # the expression is a translation

    def test_two_translated_pieces_in_one_text_node(self):
        got = self.at("positive/multi_t.vue")
        self.assertIn((4, "R-CONCAT"), got)                       # two consecutive $t lines (two settings lines)
        self.assertIn((7, "R-CONCAT"), got)                       # {{ $t(a) }} ({{ $t(b) }}): (a code and its copy hint)
        for ok in (8, 9, 10, 11):                                 # label: value, a ternary, two separate spans
            self.assertNotIn((ok, "R-CONCAT"), got)

    def test_script_literals_skip_analytics_payloads_and_templates(self):
        got = self.at("positive/script_literals.vue")
        for line in (7, 9, 12, 13):
            self.assertIn((line, "R-HARDCODED"), got)
        self.assertNotIn((18, "R-HARDCODED"), got)                 # `label` inside a trackEvent payload
        self.assertNotIn((20, "R-HARDCODED"), got)                 # '{folder}/{locale}/{name}.json'

    def test_locale_pinned_helpers_count_their_call_sites(self):
        fs = {f["line"]: f for f in self.findings("positive/helpers") if f["file"].endswith("format-number.ts")}
        self.assertEqual(fs[2]["helper"], "formatAmount")
        self.assertEqual((fs[2]["call_sites"], fs[2]["call_files"]), (3, 1))
        self.assertEqual(fs[6]["call_sites"], 1)
        self.assertEqual(fs[12]["helper"], "formatPrice")      # a default parameter pinned to en-US
        self.assertIn("call sites", fs[2]["message"])

    def test_locale_less_formatting_and_locale_tables(self):
        got = self.at("positive/helpers/no_locale.ts")
        for line in (1, 2, 4, 5, 6):
            self.assertIn((line, "R-FORMAT-CODE"), got)
        self.assertNotIn((3, "R-FORMAT-CODE"), got)                     # a locale variable is passed
        self.assertIn((4, "R-FORMAT-CODE"), self.at("positive/helpers/plural-table.ts"))

    def test_dynamic_keys_are_counted_not_flooded(self):
        fs = self.findings("positive/dynamic.ts")
        self.assertEqual([(f["line"], f.get("count")) for f in fs], [(1, 2), (3, 1), (4, 1)])
        data = json.loads(scan(["positive/dynamic.ts"])[1])
        self.assertEqual(data["summary"]["dynamic_keys"]["sites"], 4)

    def test_positional_placeholders_in_catalogs_and_code(self):
        self.assertEqual({l for l, r in self.at("positive/locales/positional.json")}, {2, 3})   # not {guestName}, not [a-z]{2}
        got = self.at("positive/list_interp.ts")
        self.assertEqual({l for l, r in got if r == "R-POSITIONAL"}, {1, 3})

    def test_data_table_reported_once(self):
        fs = self.findings("positive/data_table.ts")
        self.assertEqual([f["rule"] for f in fs], ["R-DATA-TABLE"])
        self.assertEqual(fs[0]["count"], 64)

    def test_complete_labels_are_not_fragments(self):
        by_line = {f["line"]: f for f in self.findings("positive/locales/fragments2.json")}
        self.assertEqual(by_line[2]["severity"], "info")           # stray trailing space on a full sentence
        for ok in (3, 4, 5, 6, 7, 8):                              # Use this, Resolve this, .csv list, Save changes, {n} cancelled, {count} remaining
            self.assertNotIn(ok, by_line)
        self.assertEqual(by_line[9]["rule"], "R-PLURAL-MISSING")   # a noun follows the participle
        self.assertEqual(by_line[10]["rule"], "R-FRAGMENT")

    def test_dev_labels_and_label_colon_value_are_clean(self):
        self.assertEqual(self.findings("tricky/dev_labels.vue"), [])

    def test_dynamic_key_rule_is_info_only(self):
        self.assertEqual({f["severity"] for f in self.findings("positive/dynamic.ts")}, {"info"})

    def test_kind_groups_catalog_and_code(self):
        data = json.loads(scan(["positive"])[1])
        kinds = {(f["rule"], f["kind"]) for f in data["findings"]}
        self.assertIn(("R-FRAGMENT", "catalog"), kinds)
        self.assertIn(("R-CONCAT", "code"), kinds)
        self.assertEqual(data["summary"]["by_kind"]["catalog"] + data["summary"]["by_kind"]["code"], data["summary"]["findings"])
        out = scan(["positive", "--format", "text"])[1]
        self.assertIn("different units", out)


class ServicesMailtoMoneyAndFragments(unittest.TestCase):
    def findings(self, *args):
        return json.loads(scan(list(args))[1])["findings"]

    def test_default_strings_in_services(self):
        f = [x for x in self.findings("positive/service_defaults.ts") if x["rule"] == "R-DEFAULT-STRING"]
        self.assertEqual(sorted(x["line"] for x in f), [3, 5, 8, 12])
        self.assertEqual([x for x in self.findings("tricky/negatives_defaults.ts") if x["rule"] == "R-DEFAULT-STRING"], [])

    def test_mailto_subject_and_link_text(self):
        f = [x for x in self.findings("positive/mailto.vue") if x["rule"] == "R-MAILTO"]
        self.assertEqual([(x["line"], x["severity"]) for x in f], [(3, "warning"), (4, "info"), (5, "warning")])

    def test_money_with_tofixed_is_found_but_a_percentage_is_not(self):
        lines = {x["line"] for x in self.findings("positive/currency.ts") if x["rule"] == "R-FORMAT-CODE"}
        self.assertEqual(lines, {2, 5})

    def test_glyph_table_is_one_finding_with_a_count(self):
        f = [x for x in self.findings("positive/emoji_names.ts") if x["rule"] == "R-DATA-TABLE"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["count"], 64)

    def test_fragment_named_keys_in_catalog_and_code(self):
        f = self.findings("positive/fragment_keys.vue", "positive/locales/stray_dollar.json")
        frag = [(x["file"].split("/")[-1], x["kind"]) for x in f if x["rule"] == "R-FRAGMENT"]
        self.assertEqual(sorted(frag), [("fragment_keys.vue", "code"), ("stray_dollar.json", "catalog")])   # `Content suffix` is a label about suffixes
        self.assertTrue(any(x["rule"] == "R-FORMAT-CATALOG" and "'$' directly before" in x["message"] for x in f))

    def test_leak_pointer_counts_values_not_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "locales"))
            with open(os.path.join(tmp, "locales", "es.json"), "w") as fh:
                fh.write('{\n"a": "Todos los <x id=\\"1\\"/> idiomas",\n"b": "<x id=\\"2\\"/> y <x id=\\"3\\"/>"\n}\n')
            with open(os.path.join(tmp, "locales", "en.json"), "w") as fh:
                fh.write('{"a": "All languages"}\n')
            d = json.loads(scan(["locales", "--source-lang", ""], cwd=tmp)[1])
            ptr = d["summary"]["pointers"][0]
            self.assertEqual((ptr["values"], ptr["markers"]), (2, 3))
            out = scan(["locales", "--source-lang", "", "--format", "text"], cwd=tmp)[1]
            self.assertIn("2 value(s) (3 markers)", out)

    def test_text_output_ends_with_one_command_list(self):
        out = scan(["positive", "--format", "text"])[1]
        tail = out.split("also run (otherwise this scan is the result):")[1]
        self.assertIn("only if the i18n-lint-catalogs skill is installed, its scripts/lint_catalog.py", tail)
        self.assertNotIn("localazy-", tail)              # no command of a skill that is not part of this set
        self.assertNotIn("python3 i18n-lint-catalogs/", out)      # no path that assumes the sibling sits in the working folder
        also = json.loads(scan(["positive"])[1])["summary"]["also_run"]
        self.assertTrue(all(line.startswith("only if the i18n-lint-catalogs skill is installed") for line in also), also)

    def test_a_token_in_a_snippet_is_redacted_in_both_formats(self):
        token = "SYNTHETIC_" + "TOKEN_VALUE"
        key = "123456-" + "3f9c2b7a1d4e8f60" * 4
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "canary"))
            with open(os.path.join(d, "canary", "Button.jsx"), "w") as fh:
                fh.write('export const B = () => <button data-api-token="%s">Save changes</button>;\n' % token)
                fh.write('export const C = () => <p title="Read more">{"%s"} Upload the file now</p>;\n' % key)
            code, out, _ = scan(["canary", "--format", "json"], cwd=d)
            findings = json.loads(out)["findings"]
            self.assertTrue(findings)                          # the lines are reported, the values are not
            self.assertNotIn(token, out)
            self.assertNotIn(key, out)
            self.assertTrue("[redacted]" in out or "[snippet hidden" in out)
            text = scan(["canary", "--format", "text", "--details"], cwd=d)[1]
            self.assertNotIn(token, text)
            self.assertNotIn(key, text)


class Redaction(unittest.TestCase):
    """The whole value of a credential goes, in every quoting and escaping form the scanner reads (dummy values)."""
    FORMS = (
        ('password = "correct horse battery"', "correct horse battery"),                    # double quotes, several words
        ("{'password': 'open sesame now'}", "open sesame now"),                               # single quotes, a quoted key
        ('"accessToken": "aaa bbb ccc"', "aaa bbb ccc"),                                       # a JSON key and value
        ('password = "xq\\"zv kwrd"', 'xq zv kwrd'),                                          # an escaped quote inside the value
        ('"{\\"api_key\\": \\"live qrx words\\"}"', "live qrx words"),                       # quotes escaped inside a string
        ("authToken: `Bearer ${tok} two words`", "two words"),                                 # back quotes with interpolation
        ('PASSWORD = """three secret words"""', "three secret words"),                         # triple quotes
        ("secret = r'raw secret words'", "raw secret words"),                                  # a string prefix
        ('<Input apiKey={"jsx qrk words"} />', "jsx qrk words"),                               # a JSX expression
        ("<Input apiKey={'jsx qrk words'} />", "jsx qrk words"),
        ("Authorization: Bearer abc.def ghi", "abc.def ghi"),                                  # a header: scheme and credential
        ('headers: { Authorization: "Basic dXNlcjpwYXNz more" }', "dXNlcjpwYXNz more"),
        ('const h = "Bearer abcdef123456";', "abcdef123456"),                                  # a scheme without a named field
        ("client_secret: very secret words", "very secret words"),                             # YAML, unquoted
        ("API_TOKEN=env secret words", "env secret words"),                                    # .env, unquoted
        ("api.key = some secret value", "some secret value"),                                  # .properties
        ('<string name="api_key">xml secret words</string>', "xml secret words"),              # an Android string
        ("<clientSecret>xml secret words</clientSecret>", "xml secret words"),                 # an XML element
        ('<input name="password" value="open sesame">', "open sesame"),                       # a value attribute
        ('--password "flag secret words" --verbose', "flag secret words"),                     # a command-line flag
        ("--token abc123secret --verbose", "abc123secret"),
    )

    def test_every_form_loses_its_whole_value(self):
        for text, value in self.FORMS:
            got = redact.redact(text)
            self.assertIn("[redacted]", got, text)
            rest = text
            for word in value.split():
                rest = rest.replace(word, "", 1)
            for word in value.split():
                if word not in rest:                                  # a word that is also the field's name may stay
                    self.assertNotIn(word, got, text)

    def test_text_without_a_credential_is_unchanged(self):
        for text in ('<button title="Save changes">Save</button>', 'label: "Your password must be long"', "const total = sum(items);"):
            self.assertEqual(redact.redact(text), text)

    def test_a_multiword_password_and_a_scheme_are_masked_in_both_formats(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "canary"))
            with open(os.path.join(d, "canary", "Login.jsx"), "w") as fh:
                fh.write('export const L = () => <button data-password="correct horse battery">Sign in now</button>;\n')
                fh.write('export const M = () => <a data-authorization="Bearer abc.def ghi">Download the report</a>;\n')
            for fmt in (["--format", "json"], ["--format", "text", "--details"]):
                out = scan(["canary"] + fmt, cwd=d)[1]
                self.assertTrue("[redacted]" in out or "[snippet hidden" in out)
                for word in ("correct", "horse", "battery", "abc.def", "ghi"):
                    self.assertNotIn(word, out, fmt)


class CredentialLines(unittest.TestCase):
    """No value of a credential field reaches either output format, in any form the scanner reads (dummy values, each with
    a word that occurs nowhere else). Every line also carries a finding, so the line is reported and its value is not."""
    JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxIn0" + ".c2lnbmF0dXJl"
    HEX = "0123456789abcdef" * 2
    FILES = {
        "canary/Login.jsx": [
            'export const A = () => <input value="qzAa pass words" name="password" placeholder="Enter your password" />;',
            'export const B = () => <input type="password" defaultValue="qzBb secret words" placeholder="Type it here" />;',
            'export const C = () => <Field apiKey={"qzCc key words"} label="Your key" />;',
            'export const D = () => <a href="/reset?token=qzDd&x=1">Reset your password now</a>;',
            'export const E = () => <input data-auth-token="qzEe token words" title="Paste the code here" />;',
            "export const F = () => <input name=\"pwd\" value='qzFf single words' placeholder=\"Your pin\" />;"],
        "canary/api.ts": [
            "showToast('Settings were saved', { token: \"qzGg tok words\" });",
            "fetch(u, { headers: { Authorization: 'Bearer qzHhBearerValue123' } }); showToast('Upload finished');",
            "const t = \"%s\"; showToast('Sign in again');" % JWT,
            "const h = \"%s\"; showToast('Copied the code');" % HEX,
            "document.cookie = \"session_id=qzIi cookie\"; showToast('Signed out now');",
            "const config = { password: 'qzJj obj words', label: 'Account settings' };",
            "const raw = \"{\\\"token\\\": \\\"qzKk nested words\\\"}\"; showToast('Token copied');"],
        "canary/locales/en.json": ['{', '  "login": {', '    "password_hint": "Use the qzLl of the ",', '    "title": "Sign in"', '  }', '}'],
        "canary/locales/en.yml": ['api_secret: "Click the qzMm of the "', 'title: "Sign in"'],
        "canary/locales/messages.properties": ['db.password=Open the qzNn of the ', 'title=Sign in'],
    }
    SECRETS = ("qzAa", "qzBb", "qzCc", "qzDd", "qzEe", "qzFf", "qzGg", "qzHh", "qzIi", "qzJj", "qzKk", "qzLl", "qzMm", "qzNn",
               "words", "c2lnbmF0dXJl")

    def test_no_credential_value_reaches_either_format(self):
        with tempfile.TemporaryDirectory() as d:
            for rel, lines in self.FILES.items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                with open(os.path.join(d, rel), "w") as fh:
                    fh.write("\n".join(lines) + "\n")
            data = json.loads(scan(["canary", "--format", "json"], cwd=d)[1])
            reported = {(f["file"], f["line"]) for f in data["findings"]}
            for rel, lines in self.FILES.items():
                for n, line in enumerate(lines, 1):
                    if "qz" in line or self.JWT in line or self.HEX in line:
                        self.assertIn((rel, n), reported, line)        # the line is reported ...
            outputs = [json.dumps(data), scan(["canary", "--format", "text", "--details"], cwd=d)[1]]
            for out in outputs:                                       # ... and none of its values is printed
                for secret in self.SECRETS + (self.JWT, self.HEX):
                    self.assertNotIn(secret, out)
                self.assertIn("[snippet hidden: this line holds a credential field]", out)
            self.assertIn('attribute placeholder=\\"Enter your password\\" is user-visible', outputs[0])   # visible text stays

    def test_values_that_cannot_be_isolated_never_reach_the_message(self):
        # the review's helper probes: a doubled quote in a C# verbatim string, adjacent literals, an escaped space in a flag,
        # an escaped quote inside serialized JSON; the snippet is hidden and the message loses every literal of the line
        cases = (('password = @"qzOo""verbatim words";', ('qzOo""verbatim words', 'qzOo"verbatim words', "verbatim words")),
                 ('secret = "qzPp " + "adjacent words";', ("qzPp ", "adjacent words")),
                 ("run --password qzQq\\ escaped\\ words --verbose", ("qzQq\\ escaped\\ words",)),
                 ('"{\\"token\\": \\"qzRr \\\\\\"nested\\\\\\" words\\"}"', ('qzRr \\\\\\"nested\\\\\\" words', "nested")))
        for line, shown in cases:
            for quoted in shown:
                message, snippet = redact.redact_finding('literal user message "%s" is not translated' % quoted, line)
                self.assertEqual(snippet, redact.HIDDEN, line)
                for word in ("qzOo", "qzPp", "qzQq", "qzRr", "verbatim", "adjacent", "escaped", "nested", "words"):
                    if word in quoted:
                        self.assertNotIn(word, message, (line, quoted))

    def test_a_line_without_a_credential_is_still_quoted(self):
        message, snippet = redact.redact_finding('attribute title="Save changes" is user-visible', '<button title="Save changes">Save</button>')
        self.assertEqual(snippet, '<button title="Save changes">Save</button>')
        self.assertIn("Save changes", message)


class Instructions(unittest.TestCase):
    def test_the_complete_text_listing_and_no_index_change(self):
        with open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("--format text --details --include-unmanaged", fh.read())
        with open(os.path.join(SKILL, "references", "rules.md"), encoding="utf-8") as fh:
            rules_md = fh.read()
        self.assertNotIn("add -N", rules_md)                             # the scanner reads untracked files itself
        self.assertNotIn("intent-to-add", rules_md)

    def test_the_rule_reference_has_a_contents_list(self):
        with open(os.path.join(SKILL, "references", "rules.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("## Contents", "\n".join(text.splitlines()[:30]))
        for head in re.findall(r"^## (.+)$", text, re.M):
            if head != "Contents":
                self.assertIn("- " + head, text.split("## Contents", 1)[1].split("\n## ", 1)[0])

    def test_the_scanner_names_both_flags_for_the_complete_list(self):
        help_text = subprocess.run([sys.executable, "-I", SCAN, "--help"], capture_output=True, text=True).stdout
        self.assertIn("with --include-unmanaged, every finding", " ".join(help_text.split()))
        out = scan(["positive", "--format", "text"], text=False)[1]                  # a big run: the summary and its footer
        self.assertIn("(summary; `--details --include-unmanaged` prints every finding with its fix", out)

    def test_the_dynamic_key_inventory_says_it_is_whole_scan_context(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.ts"), "w") as fh:
                fh.write("const a = t(`items.${kind}`);\n")
            code, out, _e = scan([".", "--rules", "R-MAILTO"], cwd=d, text=False)
            data = json.loads(out)
            self.assertEqual((code, data["findings"]), (0, []))
            self.assertEqual(data["summary"]["dynamic_keys"]["sites"], 1)          # counted for the whole scan ...
            self.assertIn("whole-scan context", data["summary"]["dynamic_keys"]["context"])   # ... and labelled so
            text = scan([".", "--rules", "R-MAILTO", "--format", "text"], cwd=d, text=False)[1]
            self.assertIn("dynamic keys (whole-scan context, not filtered by --rules", text)
        help_text = " ".join(subprocess.run([sys.executable, "-I", SCAN, "--help"], capture_output=True, text=True).stdout.split())
        self.assertIn("dynamic_keys inventory is whole-scan context", help_text)

    def test_the_visible_paths_are_said(self):
        with open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("File, scope and skipped-file paths stay visible, so a file or folder name can itself carry text.", fh.read())


class SkipReport(unittest.TestCase):
    def test_every_unreadable_file_of_a_scanned_kind_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("broken.css", "broken.scss", "broken.less", "broken.ts"):
                with open(os.path.join(d, name), "wb") as fh:
                    fh.write(b".x { width: 80px; } \xff\xfe\n")
            skipped = {os.path.basename(s["file"]) for s in json.loads(scan(["."], cwd=d, text=False)[1])["summary"]["files_skipped"]}
            self.assertEqual(skipped, {"broken.css", "broken.scss", "broken.less", "broken.ts"})


class DiffFailures(unittest.TestCase):
    """A failed or odd `--diff` keeps the default guarantee: Git's own message, which may quote a file, stays out unless
    --show-text, and output that is not UTF-8 cannot break the scan."""
    MARKER = "QzMarker" + "FromGitStderr"

    def repo(self, d):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", d] + args, env=env, check=True, capture_output=True)
        return env

    def run_scan(self, d, env, *args):
        p = subprocess.run([sys.executable, "-I", SCAN, ".", "--diff", "HEAD"] + list(args), cwd=d, env=env, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def test_a_failed_diff_prints_a_fixed_error_unless_show_text(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            fake = os.path.join(d, "bin")
            os.makedirs(fake)
            with open(os.path.join(fake, "git"), "w") as fh:          # a Git whose diff fails with a message that quotes a file
                fh.write('#!/bin/sh\nfor a in "$@"; do if [ "$a" = diff ]; then echo "%s line of a file" >&2; exit 128; fi; done\n'
                         'exec "%s" "$@"\n' % (self.MARKER, shutil.which("git")))
            os.chmod(os.path.join(fake, "git"), 0o755)
            env["PATH"] = fake + os.pathsep + env["PATH"]
            for fmt in (["--format", "json"], ["--format", "text"], ["--format", "text", "--details"]):
                code, out, err = self.run_scan(d, env, *fmt)
                self.assertEqual(code, 2, fmt)
                self.assertNotIn(self.MARKER, out + err, fmt)
                self.assertIn("git diff failed (exit 128); rerun with --show-text for Git's message", err)
                self.assertNotIn("Traceback", err)
                code, out, err = self.run_scan(d, env, *(fmt + ["--show-text"]))
                self.assertEqual(code, 2, fmt)
                self.assertIn(self.MARKER, err)

    def test_non_ascii_paths_are_scanned_tracked_and_untracked(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            tracked = os.path.join(d, "\u00e9cran.js")
            with open(tracked, "w", encoding="utf-8") as fh:
                fh.write("const a = 1;\n")
            subprocess.run(["git", "-C", d, "add", "."], env=env, check=True)
            subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "y"], env=env, check=True)
            with open(tracked, "a", encoding="utf-8") as fh:              # tracked and modified
                fh.write("alert('Saved the settings');\n")
            os.makedirs(os.path.join(d, "\u00fcbersicht"))
            with open(os.path.join(d, "\u00fcbersicht", "\u00e9cran.js"), "w", encoding="utf-8") as fh:   # untracked
                fh.write("alert('Opened the editor');\n")
            code, out, err = self.run_scan(d, env, "--format", "json")
            self.assertEqual(code, 1, err)
            files = sorted(f["file"] for f in json.loads(out)["findings"])
            self.assertEqual([os.path.basename(f) for f in files], ["\u00e9cran.js", "\u00e9cran.js"], files)

    def test_a_failed_untracked_listing_ends_the_scan(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            with open(os.path.join(d, "new.js"), "w") as fh:
                fh.write("alert('Opened the editor');\n")
            fake = os.path.join(d, "bin")
            os.makedirs(fake)
            with open(os.path.join(fake, "git"), "w") as fh:          # only the untracked listing fails
                fh.write('#!/bin/sh\nfor a in "$@"; do if [ "$a" = ls-files ]; then echo "%s new.js" >&2; exit 128; fi; done\n'
                         'exec "%s" "$@"\n' % (self.MARKER, shutil.which("git")))
            os.chmod(os.path.join(fake, "git"), 0o755)
            env["PATH"] = fake + os.pathsep + env["PATH"]
            for fmt in (["--format", "json"], ["--format", "text"], ["--format", "text", "--details"]):
                code, out, err = self.run_scan(d, env, *fmt)
                self.assertEqual(code, 2, (fmt, out, err))
                self.assertNotIn(self.MARKER, out + err, fmt)
                self.assertIn("git ls-files failed (exit 128); rerun with --show-text for Git's message", err)

    def commit_all(self, d, env, msg):
        subprocess.run(["git", "-C", d, "add", "-A"], env=env, check=True)
        subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", msg], env=env, check=True)

    def test_added_lines_that_look_like_diff_headers_are_content(self):
        # P70: a changed file whose new lines look like a patch (a quoted name with a bad escape, a file header, a hunk header)
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            path = os.path.join(d, "sample.js")
            with open(path, "w") as fh:
                fh.write("const a = 1;\n")
            self.commit_all(d, env, "y")
            with open(path, "a") as fh:
                fh.write('++ "b/\\9xQzHeader"\n++ "b/\\1xQzHeader"\ndiff --git a/x b/y\n@@ -1 +1 @@\nalert(\'Saved the settings\');\n')
            for fmt in (["--format", "json"], ["--format", "text"], ["--format", "text", "--details"]):
                code, out, err = self.run_scan(d, env, *fmt)
                self.assertEqual(code, 1, (fmt, err))
                self.assertNotIn("Traceback", err)
                self.assertNotIn("QzHeader", out + err, fmt)
                self.assertIn("sample.js", out)                         # its real finding is still reported
            findings = json.loads(self.run_scan(d, env, "--format", "json")[1])["findings"]
            self.assertIn(("sample.js", 6), {(f["file"], f["line"]) for f in findings})

    def test_a_name_with_a_space_and_an_edited_rename_are_scanned(self):
        # P71: a tracked `my file.js` changed in place, and a staged rename with a new line
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            for name in ("my file.js", "old.js"):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write("const a = 1;\nconst b = 2;\nconst c = 3;\nconst e = 4;\n")
            self.commit_all(d, env, "y")
            with open(os.path.join(d, "my file.js"), "a") as fh:
                fh.write("alert('Opened the editor');\n")
            subprocess.run(["git", "-C", d, "mv", "old.js", "renamed.js"], env=env, check=True)
            with open(os.path.join(d, "renamed.js"), "a") as fh:
                fh.write("alert('Saved the settings');\n")
            subprocess.run(["git", "-C", d, "add", "renamed.js"], env=env, check=True)
            code, out, err = self.run_scan(d, env, "--format", "json")
            self.assertEqual(code, 1, err)
            got = {(os.path.basename(f["file"]), f["line"]) for f in json.loads(out)["findings"]}
            self.assertEqual(got, {("my file.js", 5), ("renamed.js", 5)})

    def test_a_diff_that_is_not_utf8_does_not_break_the_scan(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.repo(d)
            path = os.path.join(d, "app.js")
            with open(path, "w") as fh:
                fh.write("const a = 1;\n")
            subprocess.run(["git", "-C", d, "add", "app.js"], env=env, check=True)
            subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "y"], env=env, check=True)
            with open(path, "ab") as fh:
                fh.write(b"const b = '\xff\xfe broken';\nalert('Saved the settings');\n")
            for fmt in (["--format", "json"], ["--format", "text"]):
                code, out, err = self.run_scan(d, env, *fmt)
                self.assertNotIn("Traceback", err, fmt)
                self.assertIn(code, (0, 1), err)
                self.assertIn("app.js", out)                            # skipped as not UTF-8 text, and said so


class DefaultOutputIsTheSameForAnyText(unittest.TestCase):
    """The guarantee of the default output: it does not depend on the text of the scanned files. Two trees hold the same files
    at the same paths, the same structure, and different source text of the same length: ordinary words that the scanner's
    own wording also uses, punctuation, numbers, mixed case, identifiers, member expressions and key paths. The complete
    default output (JSON, text, detailed text) of the two trees must be byte for byte the same, and the files trigger every
    rule the scanner has."""
    # each «n» becomes PAIRS[n][0] in tree A and PAIRS[n][1] in tree B
    PAIRS = {
        1: ("Open File 42! Now, sign in", "Save Text 17? Then, log in"),
        2: ('Use "Open File 42!" to sign in', 'Add "Save Text 17?" to sign up'),
        3: ("messages.AcCoUnT.ToKeN", "messages.PrOfIlE.NaMeS"),
        4: ("alerts.description", "orders.descriptive"),
        5: ("[Account removed]", "[Profile deleted]"),
        6: ("items.${type}", "goods.${kind}"),
        7: (".shop-button", ".cart-label_"),
        8: ('"plan_label": "${tier} plan"', '"tier_title": "${plan} tier"'),
        9: ("order.refundCents", "order.creditCents"),
        10: ("button.archive_item_suffix", "button.restore_docs_suffix"),
        11: ("content", "article"),
        12: ("Help%20with%20bookings", "Info%20about%20invoice"),
        13: ('"sent": "%s sent %s"', '"paid": "%s paid %s"'),
        14: ("{count} file(s) selected", "{total} card(s) selected"),
        15: ("Uploaded %d files", "Exported %d items"),
        16: ("common.reviewed_x", "orders.shipped_xy"),
        17: ("currentCount.value", "visitorTotal.price"),
        18: ("Hello ", "Howdy "),
        19: ("user.name", "item.code"),
        20: ("Use the CopperWren of the ", "Pay the SilverHawk at the "),
        21: ("Item%d", "Card%d"),
    }
    FILES = {
        "app/a.jsx": "export const A = () => <h2>«1»</h2>;\nexport const B = () => <button title=\"«1»\">x</button>;\n",
        "app/b.js": ("alert('«2»');\nconst a = t(\"«18»\" + «19» + \", welcome\");\nconst d = t(`«6»`);\n"
                     "const label = t('«16»', [«17», initialCount.value]);\n"),
        "app/c.vue": ("<template>\n  <div>\n    <field :name=\"$t('«4»').toLowerCase()\" />\n    <div v-html=\"«11»\" />\n"
                      "    <div v-html=\"$t(«3»)\" />\n    <span class=\"wide\">{{ $t('«10»') }}</span>\n"
                      "    <a href=\"mailto:team@example.com?subject=«12»&body=Hello%20team\">{{ label }}</a>\n"
                      "    <p>{{ $t('«4»') }}</p>\n  </div>\n</template>\n"),
        "app/d.ts": "export const deleted = { id: '0', name: '«5»' };\nexport const refund = {\n  amount: («9» / 100).toFixed(2),\n};\n",
        "app/e.tsx": "export const E = ({ count }) => <p>«14»</p>;\n",
        "app/f.py": "def upload(files, n):\n    flash(_(\"«15»\") % n)\n",
        "app/g.css": "«7» {\n  width: 80px;\n}\n",
        "app/table.ts": "export const ROWS = [\n" + "".join("  { id: 'r%d', name: '«21» row of the list number %d', kind: 'x' },\n" % (i, i) for i in range(64)) + "];\n",
        "locales/en.json": "{\n  «8»,\n  «13»,\n  \"x_suffix\": \"«20»\",\n  \"positional\": \"{0} of {1} done\"\n}\n",
    }

    def tree(self, root, side):
        for rel, text in self.FILES.items():
            for n, pair in self.PAIRS.items():
                text = text.replace("«%d»" % n, pair[side])
            path = os.path.join(root, "t", rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        return os.path.join(root, "t")

    def test_the_default_output_does_not_depend_on_the_source_text(self):
        for a, b in self.PAIRS.values():
            self.assertEqual(len(a), len(b), (a, b))
            self.assertNotEqual(a, b)
        with tempfile.TemporaryDirectory() as d:
            trees = [self.tree(os.path.join(d, "A"), 0), self.tree(os.path.join(d, "B"), 1)]
            for args in (["--format", "json"], ["--format", "text"], ["--format", "text", "--details"]):
                outs = [scan(["."] + args, cwd=t, text=False)[1] for t in trees]
                self.assertEqual(outs[0], outs[1], args)
            data = json.loads(scan([".", "--format", "json"], cwd=trees[0], text=False)[1])
            self.assertEqual({f["rule"] for f in data["findings"]}, set(redact_rules()))      # every rule is covered
            titles = {r["id"]: r["title"] for r in json.load(open(os.path.join(SKILL, "scripts", "rules.json")))["rules"]}
            for f in data["findings"]:                                    # each message is its rule's template
                self.assertTrue(f["message"].startswith(titles[f["rule"]]), f)
                self.assertEqual(f["snippet"], "")
            for side, t in enumerate(trees):                              # --show-text does show the text
                shown = scan([".", "--format", "json"], cwd=t)[1]
                self.assertIn(self.PAIRS[1][side], shown)


def redact_rules():
    with open(os.path.join(SKILL, "scripts", "rules.json"), encoding="utf-8") as fh:
        return [r["id"] for r in json.load(fh)["rules"]]


class Scopes(unittest.TestCase):
    def make(self, tmp):
        for rel, text in (("pnpm-workspace.yaml", "packages:\n  - apps/*\n  - packages/*\n"),
                          ("apps/shop/localazy.json", "{}\n"),
                          ("apps/shop/src/A.vue", "<template>\n  <button label=\"Export data\" />\n</template>\n"),
                          ("packages/ui/localazy.json", "{}\n"),
                          ("packages/ui/src/B.vue", "<template>\n  <button title=\"Close dialog\" />\n</template>\n"),
                          ("apps/other/src/C.vue", "<template>\n  <p>No project here</p>\n</template>\n")):
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

    def test_sibling_scope_is_named_then_scanned_with_all_scopes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            spa = os.path.join(tmp, "apps", "shop")
            data = json.loads(scan(["src/A.vue"], cwd=spa)[1])           # one file: no sibling scopes by default, but they are named
            self.assertEqual({f["scope"] for f in data["findings"]}, {"apps/shop"})
            self.assertTrue(any("packages/ui" in n for n in data["summary"]["notes"]), data["summary"]["notes"])
            data = json.loads(scan(["src"], cwd=spa)[1])                 # a package's top folder in a monorepo: every scope is the default
            self.assertEqual({f["scope"] for f in data["findings"]}, {"apps/shop", "packages/ui"})
            self.assertEqual(data["summary"]["scopes_scanned"], ["apps/shop", "packages/ui"])
            out = scan(["src", "--format", "text"], cwd=spa)[1]
            self.assertTrue(out.startswith("scopes scanned: apps/shop (") and "packages/ui (" in out.splitlines()[0], out[:200])
            data = json.loads(scan(["src", "--no-all-scopes"], cwd=spa)[1])
            self.assertEqual({f["scope"] for f in data["findings"]}, {"apps/shop"})
            data = json.loads(scan(["src", "--all-scopes"], cwd=spa)[1])
            self.assertEqual({f["scope"] for f in data["findings"]}, {"apps/shop", "packages/ui"})
            self.assertEqual(sorted(data["summary"]["by_scope"]), ["apps/shop", "packages/ui"])
            self.assertEqual(len(data["summary"]["scopes_added"]), 1)

    def test_monorepo_root_groups_by_scope_without_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            code, out, _ = scan([".", "--format", "text"], cwd=tmp)
            self.assertEqual(code, 1)
            self.assertIn("== scope apps/shop", out)
            self.assertIn("== scope packages/ui", out)
            self.assertNotIn("== scope (no localazy.json)", out)             # outside Localazy: collapsed to its table row
            self.assertIn("[collapsed]", out)
            self.assertIn("--include-unmanaged", out)
            code, out, _ = scan([".", "--format", "text", "--include-unmanaged"], cwd=tmp)
            self.assertIn("== scope (no localazy.json)", out)
            data = json.loads(scan(["."], cwd=tmp)[1])
            self.assertEqual(set(data["summary"]["by_scope"]), {"apps/shop", "packages/ui", "(no localazy.json)"})

    def test_developer_english_sibling_is_the_source_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "locale"))
            for name, text in (("xxa.json", '{\n  "a": "Sort by",\n  "b": "You have {count} files"\n}\n'),
                               ("en.json", '{\n  "a": "Sort by",\n  "b": "You have {count} files"\n}\n'),
                               ("de.json", '{\n  "a": "Sortieren nach"\n}\n')):
                with open(os.path.join(tmp, "locale", name), "w", encoding="utf-8") as fh:
                    fh.write(text)
            files = {f["file"] for f in json.loads(scan(["locale"], cwd=tmp)[1])["findings"]}
            self.assertEqual(files, {"locale/xxa.json"})         # en.json is a translation of xxa, not a second source
            files = {f["file"] for f in json.loads(scan(["locale", "--source-lang", "en"], cwd=tmp)[1])["findings"]}
            self.assertEqual(files, {"locale/en.json", "locale/xxa.json"})

    def test_x_id_leak_is_pointed_at_lint(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "locales"))
            with open(os.path.join(tmp, "locales", "en.json"), "w", encoding="utf-8") as fh:
                fh.write('{\n  "a": "Select all 1 store"\n}\n')
            with open(os.path.join(tmp, "locales", "cs.json"), "w", encoding="utf-8") as fh:
                fh.write('{\n  "a": "Vybrat <x id=\\"1\\"/> jazyk"\n}\n')
            data = json.loads(scan(["locales"], cwd=tmp)[1])
            ptr = data["summary"]["pointers"]
            self.assertEqual([(p["id"], p["values"]) for p in ptr], [("xliff-tag-leak", 1)])
            self.assertIn("i18n-lint-catalogs", ptr[0]["hint"])


class ScopeTableAndFormatSplit(unittest.TestCase):
    """R-FORMAT split, named helpers, per-scope table first, unmanaged packages collapsed."""

    def make(self, tmp, n_hard=30):
        def w(rel, text):
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)
        w("package.json", '{"workspaces": ["apps/*", "packages/*"]}\n')
        w("apps/shop/localazy.json", "{}\n")
        w("apps/shop/package.json", "{}\n")
        w("apps/shop/src/format-number.ts", "export function formatAmount(n: number) {\n  return new Intl.NumberFormat('de-CH').format(n);\n}\n"
                                          "export const money = (n: number, locale = 'en-US') => new Intl.NumberFormat(locale).format(n);\n")
        w("apps/shop/src/use.ts", "import { formatAmount } from './format-number';\nconst a = formatAmount(1);\nconst b = formatAmount(2);\nconst c = formatAmount(3);\n")
        w("apps/shop/src/locale-list.ts", "// Intl plural rules\nexport const rules = {\n  cs: csRule,\n  de: deRule,\n  en: enRule,\n  es: esRule,\n};\n")
        w("apps/shop/locales/xxa.json", '{\n  "price": "Costs $15.00 per seat"\n}\n')
        w("packages/ui/localazy.json", "{}\n")
        w("packages/ui/package.json", "{}\n")
        w("packages/ui/src/Z.vue", "<template>\n  <button label=\"Close dialog\" />\n</template>\n<script setup>\nconst n = formatAmount(5);\n</script>\n")
        w("apps/web/package.json", "{}\n")
        for i in range(n_hard):
            w("apps/web/app/C%d.vue" % i, "<template>\n  <button label=\"Action number %d here\" />\n</template>\n" % i)
        w("packages/quiet/package.json", "{}\n")
        w("packages/quiet/src/a.ts", "export const a = 1;\n")

    def test_format_is_split_into_code_and_catalog_halves(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            d = json.loads(scan(["."], cwd=tmp)[1])
            rules = {f["rule"] for f in d["findings"]}
            self.assertTrue({"R-FORMAT-CODE", "R-FORMAT-CATALOG"} <= rules)
            self.assertNotIn("R-FORMAT", rules)
            code = [f for f in d["findings"] if f["rule"] == "R-FORMAT-CODE"]
            cat = [f for f in d["findings"] if f["rule"] == "R-FORMAT-CATALOG"]
            self.assertTrue(all(f["kind"] == "code" for f in code) and all(f["kind"] == "catalog" for f in cat))
            fmt = d["summary"]["format"]
            by = {h["helper"]: h for h in fmt["helpers_by_name"]}
            self.assertEqual(sorted(by), ["formatAmount", "money"])
            self.assertEqual(by["formatAmount"]["call_sites"], 4)         # 3 in apps/shop + 1 in packages/ui: by name across the configured packages
            self.assertEqual(by["money"]["call_sites"], 0)
            self.assertEqual(fmt["helper_call_sites"], 4)
            self.assertEqual((fmt["helper_call_sites_all_scopes"], fmt["helper_call_sites_counted_in"]), (4, "packages with a localazy.json"))
            self.assertEqual([x["file"] for x in fmt["locale_lists"]], ["apps/shop/src/locale-list.ts"])
            self.assertEqual(fmt["catalog_findings"], len(cat))

    def test_the_helper_total_of_all_scopes_keeps_packages_without_a_config(self):
        # without the two configs every package is outside a localazy.json: the managed total is 0, the all-scopes total is not
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            for rel in ("apps/shop/localazy.json", "packages/ui/localazy.json"):
                os.remove(os.path.join(tmp, rel))
            fmt = json.loads(scan(["."], cwd=tmp)[1])["summary"]["format"]
            row = {h["helper"]: h for h in fmt["helpers"]}["formatAmount"]
            self.assertEqual((fmt["helper_call_sites"], fmt["helper_call_sites_all_scopes"]), (0, row["call_sites"]))
            self.assertGreater(row["call_sites"], 0)

    def test_text_leads_with_the_scope_table_and_names_the_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            out = scan([".", "--format", "text"], cwd=tmp)[1].splitlines()
            self.assertTrue(out[0].startswith("scopes scanned:"))
            self.assertTrue(out[1].split()[:3] == ["scope", "files", "findings"], out[1])
            text = "\n".join(out)
            self.assertIn("NAME THESE (R-FORMAT-CODE", text)
            self.assertIn("helper formatAmount: 4 call site(s)", text)
            self.assertIn("hard-coded locale list", text)

    def test_unmanaged_packages_are_collapsed_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp)
            out = scan([".", "--format", "text"], cwd=tmp)[1]
            self.assertIn("apps/web (not in Localazy)", out)             # named by path, one row
            self.assertIn("[collapsed]", out)
            self.assertNotIn("apps/web/app/C1.vue:", out)
            self.assertIn("(others)", out)                               # packages/quiet: nothing to say, one line for all of them
            self.assertFalse([l for l in out.splitlines() if l.startswith("packages/quiet")])
            self.assertLess(len(out.splitlines()), 80)
            full = scan([".", "--format", "text", "--include-unmanaged"], cwd=tmp)[1]
            self.assertIn("apps/web/app/C1.vue", full)
            d = json.loads(scan(["."], cwd=tmp)[1])                       # JSON stays complete
            self.assertEqual(sum(1 for f in d["findings"] if f["scope"] == "apps/web (not in Localazy)"), 30)
            self.assertFalse(d["summary"]["by_scope"]["apps/web (not in Localazy)"]["managed"])
            self.assertTrue(d["summary"]["by_scope"]["apps/shop"]["managed"])

    def test_details_lists_everything_and_summary_is_short(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make(tmp, n_hard=60)
            summary = scan([".", "--format", "text", "--include-unmanaged"], cwd=tmp)[1].splitlines()
            details = scan([".", "--format", "text", "--include-unmanaged", "--details"], cwd=tmp)[1].splitlines()
            self.assertLess(len(summary), len(details))
            self.assertGreater(len(details), 200)
            self.assertTrue(any("... " in l and "more" in l for l in summary))
            self.assertTrue(any("fix:" in l for l in details))

    def test_without_any_localazy_json_nothing_is_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "src"))
            with open(os.path.join(tmp, "src", "A.vue"), "w") as fh:
                fh.write('<template>\n  <button label="Export data" />\n</template>\n')
            out = scan(["src", "--format", "text"], cwd=tmp)[1]
            self.assertIn("A.vue:2", out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
