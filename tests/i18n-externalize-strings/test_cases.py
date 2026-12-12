#!/usr/bin/env python3
"""Run with: python3 tests/run.py i18n-externalize-strings  (stdlib only). Commands run with fixtures/ as cwd so paths are relative."""
import json
import os
import re
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest
import warnings

warnings.simplefilter("ignore", ResourceWarning)  # fixtures are read with short open() calls

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
FX = os.path.join(HERE, "fixtures")
FIND = os.path.join(SKILL, "scripts", "find_candidates.py")
KEYS = os.path.join(SKILL, "scripts", "key_suggest.py")


def run(script, *args, stdin=None):
    return testkit.run_script(script, *args, cwd=FX, stdin=stdin)


def load(rel):
    with open(os.path.join(FX, rel), encoding="utf-8") as fh:
        return json.load(fh)


def flat(obj, prefix=""):
    out = {}
    for k, v in obj.items():
        key = f"{prefix}.{k}" if prefix else k
        out.update(flat(v, key) if isinstance(v, dict) else {key: v})
    return out


class Find(unittest.TestCase):
    def test_golden_per_app(self):
        for app in ("react-app", "vue-app"):
            rc, out, err = run(FIND, f"{app}/before", "--catalog", f"{app}/en.json")
            self.assertEqual(rc, 1, err)
            self.assertEqual(json.loads(out), load(f"{app}/expected-candidates.json"), app)
        rc, out, _ = run(FIND, "plain-app/before")
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out), load("plain-app/expected-candidates.json"))

    def test_expected_texts(self):
        got = {(c["kind"], c["text"]) for c in load("react-app/expected-candidates.json")["candidates"]}
        for want in [("text", "Sign in to your account"), ("text", "Hello, {firstName}! Welcome back."),
                     ("attribute", "Email address"), ("js-call", "Password updated"), ("js-prop", "Changes saved successfully")]:
            self.assertIn(want, got)

    def test_true_negatives_zero_findings(self):
        rc, out, _ = run(FIND, "tricky")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["candidates"], [])

    def test_externalized_end_state_is_clean(self):
        rc, out, _ = run(FIND, "react-app/after", "vue-app/after", "plain-app/after")
        self.assertEqual(rc, 0, out)

    def test_catalog_reuse_marks_existing_key(self):
        c = {(x["text"], x["existing_key"]) for x in load("react-app/expected-candidates.json")["candidates"]}
        self.assertIn(("Cancel", "common.cancel"), c)

    def test_style_block_and_comments_ignored(self):
        texts = " ".join(c["text"] for c in load("vue-app/expected-candidates.json")["candidates"])
        self.assertNotIn("Not a user string", texts)
        plain = " ".join(c["text"] for c in load("plain-app/expected-candidates.json")["candidates"])
        for bad in ("Marketing hero", "decor", "npm install", "/signup"):
            self.assertNotIn(bad, plain)

    def test_exit_codes(self):
        self.assertEqual(run(FIND, "README.bin")[0], 3)
        self.assertEqual(run(FIND)[0], 2)
        self.assertEqual(run(FIND, "--help")[0], 0)

    def test_diff_free_line_numbers(self):
        c = load("react-app/expected-candidates.json")["candidates"]
        src = open(os.path.join(FX, "react-app/before/LoginForm.jsx")).read().splitlines()
        for x in c:
            if x["kind"] != "attribute":
                self.assertIn(x["text"].split("{")[0].strip()[:8], src[x["line"] - 1], x)


class It1Regressions(unittest.TestCase):
    """Defects found by running the skill on a fresh Login.jsx."""
    def cands(self):
        rc, out, _ = run(FIND, "it1/Login.jsx")
        self.assertEqual(rc, 1)
        return json.loads(out)["candidates"]

    def test_sentence_split_by_markup_is_flagged(self):
        flagged = {c["text"] for c in self.cands() if c.get("split_by_markup")}
        self.assertEqual(flagged, {"By continuing you agree to the", "Terms", "Trusted by", "teams"})

    def test_computed_expression_is_flagged(self):
        c = {x["text"]: x for x in self.cands()}
        self.assertEqual(c["Invalid credentials. You have {attempts} attempts left."]["complex_expressions"],
                         ["3 - attempts"])
        self.assertNotIn("complex_expressions", c["Welcome back, {name}! You have {count} new notifications."])

    def test_keys_use_first_sentence_and_no_trailing_stopword(self):
        with tempfile.TemporaryDirectory() as scratch:      # never inside the skill: the tree may be copied meanwhile
            cands = os.path.join(scratch, "c.json")
            with open(cands, "w") as fh:
                fh.write(json.dumps({"candidates": self.cands()}))
            rc, out, err = run(KEYS, cands)
        self.assertEqual(rc, 0, err)
        keys = {s["text"]: s["key"] for s in json.loads(out)["suggestions"]}
        self.assertEqual(keys["Invalid credentials. You have {attempts} attempts left."], "login.text.invalid_credentials")
        self.assertEqual(keys["Welcome back, {name}! You have {count} new notifications."], "login.text.welcome_back")
        s = [x for x in json.loads(out)["suggestions"] if x["text"] == "Terms"][0]
        self.assertTrue(s["split_by_markup"])  # flag survives into the key proposal


class Keys(unittest.TestCase):
    def test_golden_per_app(self):
        for app in ("react-app", "vue-app"):
            rc, out, err = run(KEYS, f"{app}/expected-candidates.json", "--catalog", f"{app}/en.json")
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out), load(f"{app}/expected-keys.json"), app)

    def test_reuse_and_after_state_keys_exist(self):
        for app, ext, rx in (("react-app", "jsx", r"t\('([^']+)'"), ("vue-app", "vue", r"\$t\('([^']+)'")):
            out = json.loads(run(KEYS, f"{app}/expected-candidates.json", "--catalog", f"{app}/en.json")[1])
            catalog = {**flat(load(f"{app}/en.json")), **flat(out["catalog_additions"])}
            after = open(os.path.join(FX, f"{app}/after/LoginForm.{ext}")).read()
            used = set(re.findall(rx, after)) | set(re.findall(r"v-t=\"'([^']+)'\"", after))
            self.assertEqual(used - set(catalog), set(), app)  # every key the externalized code uses exists
            if app == "react-app":
                self.assertIn("common.cancel", [s["key"] for s in out["suggestions"] if s["reused"]])

    def test_collision_suffix_and_dedupe(self):
        cands = {"candidates": [
            {"file": "src/Card.vue", "line": 1, "kind": "text", "hint": "button", "text": "Save", "placeholders": []},
            {"file": "src/Card.vue", "line": 2, "kind": "text", "hint": "button", "text": "Save!", "placeholders": []},
            {"file": "src/Card.vue", "line": 3, "kind": "text", "hint": "button", "text": "Save", "placeholders": []},
            {"file": "src/Card.vue", "line": 4, "kind": "text", "hint": "h2", "text": "Naïve café {n} résumé extra words here", "placeholders": ["n"]},
        ]}
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "en.json")
            json.dump({"card": {"button": {"save": "Store"}}}, open(cat, "w"))
            rc, out, _ = run(KEYS, "-", "--catalog", cat, stdin=json.dumps(cands))
            self.assertEqual(rc, 0)
            s = json.loads(out)["suggestions"]
            self.assertEqual([x["key"] for x in s][:3], ["card.button.save_2", "card.button.save_3", "card.button.save_2"])
            self.assertTrue(s[2]["reused"])
            self.assertEqual(s[3]["key"], "card.title.naive_cafe_resume_extra")  # ASCII-folded, placeholder name dropped
            self.assertEqual(s[3]["placeholders"], ["n"])

    def test_prefix_conflict_and_flat_sep(self):
        c = {"candidates": [{"file": "A.vue", "line": 1, "kind": "text", "hint": "", "text": "Hi there", "placeholders": []}]}
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "en.json")
            json.dump({"a.text.hi_there.deeper": "x"}, open(cat, "w"))
            k = json.loads(run(KEYS, "-", "--catalog", cat, stdin=json.dumps(c))[1])["suggestions"][0]["key"]
            self.assertEqual(k, "a.text.hi_there_2")
            k = json.loads(run(KEYS, "-", "--sep", "_", stdin=json.dumps(c))[1])["suggestions"][0]["key"]
            self.assertEqual(k, "a_text_hi_there")

    def test_placeholder_style_and_non_latin(self):
        c = {"candidates": [{"file": "A.vue", "line": 1, "kind": "text", "hint": "p", "text": "Hi {name}", "placeholders": ["name"]},
                            {"file": "A.vue", "line": 2, "kind": "text", "hint": "p", "text": "こんにちは", "placeholders": []}]}
        out = json.loads(run(KEYS, "-", "--placeholder-style", "double", stdin=json.dumps(c))[1])
        self.assertEqual(out["suggestions"][0]["value"], "Hi {{name}}")
        self.assertRegex(out["suggestions"][1]["key"], r"^a\.text\.text_[0-9a-f]{6}$")
        # deterministic
        self.assertEqual(out, json.loads(run(KEYS, "-", "--placeholder-style", "double", stdin=json.dumps(c))[1]))

    def test_exit_codes(self):
        self.assertEqual(run(KEYS, "missing.json")[0], 2)
        self.assertEqual(run(KEYS, "--help")[0], 0)


class DocsCorrections(unittest.TestCase):
    """Regression: key identity, string-and-object keys, 4 kB strings, plural features."""

    def test_docs_state_the_corrections(self):
        txt = ""
        for f in (("SKILL.md",), ("references", "libraries.md"), ("references", "key-conventions.md")):
            txt += open(os.path.join(SKILL, *f)).read()
        for needle in ("path + file name + key", "`deprecate` file or project", "both text and a parent", "4 kB", "plural_postfix_us",
                       "plural_pipeline", "only ONE ICU plural", "parse_plurals_icu", "Custom plurals"):
            self.assertIn(needle, txt)
        self.assertNotIn("so its translations are lost [V]", txt)
        self.assertNotIn("in Localazy a rename\n  loses translations", txt)

    def test_key_never_both_leaf_and_parent_against_catalog(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "en.json")
            json.dump({"auth": {"button": "Go"}}, open(cat, "w"))
            cands = os.path.join(d, "c.json")
            json.dump([{"file": "src/Auth.jsx", "line": 1, "kind": "text", "hint": "button", "text": "Login now",
                        "confidence": "high"}], open(cands, "w"))
            rc, out, _ = run(KEYS, cands, "--catalog", cat)
            self.assertEqual(rc, 0)
            key = json.loads(out)["suggestions"][0]["key"]
            self.assertFalse(key.startswith("auth.button.") or key == "auth.button")  # not a child of the existing leaf

    def test_prefix_collision_between_new_keys(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cands = os.path.join(d, "c.json")
            c = lambda t: {"file": "src/Auth.jsx", "line": 1, "kind": "text", "hint": "button", "text": t, "confidence": "high"}
            json.dump([c("Login"), c("Login now"), c("Login now please")], open(cands, "w"))
            keys = [s["key"] for s in json.loads(run(KEYS, cands)[1])["suggestions"]]
            self.assertEqual(len(set(keys)), 3)
            for a in keys:
                for b in keys:
                    self.assertFalse(a != b and b.startswith(a + "."), (a, b))

    def test_over_4kb_text_is_flagged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cands = os.path.join(d, "c.json")
            json.dump([{"file": "src/A.jsx", "line": 1, "kind": "text", "hint": "p", "text": "word " * 900,
                        "confidence": "high"},
                       {"file": "src/A.jsx", "line": 2, "kind": "text", "hint": "p", "text": "Short text", "confidence": "high"}],
                      open(cands, "w"))
            sug = json.loads(run(KEYS, cands)[1])["suggestions"]
            self.assertTrue(sug[0].get("too_long"))
            self.assertNotIn("too_long", sug[1])
            self.assertIn("over 4 kB", run(KEYS, cands, "--format", "text")[1])



class PlaygroundFixes(unittest.TestCase):
    """Playground findings (2026-11-29): a Newsletter component per framework. The finder missed sentences with a
    ternary or a concatenation, inline Angular templates, HTML in template literals and `error = '...'` setters,
    mislabelled `<small>Beta</small>`, and reported catalogs-in-code and JS fragments as UI text."""
    NL = os.path.join(FX, "newsletter")

    def cands(self, name, *args):
        rc, out, err = run(FIND, os.path.join(self.NL, name), *args)
        self.assertIn(rc, (0, 1), err)
        return json.loads(out)["candidates"], err

    def test_react_sentences_in_expressions_are_found(self):
        cs, _ = self.cands("Newsletter.tsx")
        by = {c["text"]: c for c in cs}
        hello = next(c for c in cs if c["text"].startswith("Hello, {firstName}!"))
        self.assertEqual(hello["conditional_text"], [["message", "messages"]])
        self.assertIn("Showing {unread} of 50 destinations", by)
        self.assertTrue(by["Showing {unread} of 50 destinations"]["concatenated_sentence"])
        self.assertTrue(any(t.startswith("Last updated {") and t.endswith("by {firstName}") for t in by), list(by))
        self.assertIn("and", by)                       # `and{' '}` is the word, not `and{value}`
        self.assertNotIn("split_by_markup", by["Beta"])
        self.assertIn("Please enter a valid email address", by)   # setError(...)

    def test_vue_ternary_concat_and_ref_assignment(self):
        cs, _ = self.cands("Newsletter.vue")
        texts = [c["text"] for c in cs]
        self.assertTrue(any(c.get("conditional_text") for c in cs))
        self.assertIn("Showing {unread} of 50 destinations", texts)
        self.assertIn("Please enter a valid email address", texts)      # error.value = '...'
        self.assertNotIn("split_by_markup", next(c for c in cs if c["text"] == "Beta"))

    def test_angular_inline_template_and_this_error_assignment(self):
        cs, _ = self.cands("newsletter.component.ts")
        texts = [c["text"] for c in cs]
        for want in ("Stay in the loop", "Subscribe", "Beta", "Newsletter signup", "Please enter a valid email address", "Thanks for subscribing!"):
            self.assertIn(want, texts)
        self.assertTrue(any(c.get("conditional_text") for c in cs))

    def test_html_in_template_literal(self):
        cs, _ = self.cands("newsletter.ts")
        texts = [c["text"] for c in cs]
        self.assertIn("Stay in the loop", texts)
        self.assertIn("Subscribe", texts)
        self.assertIn("Newsletter signup", texts)

    def test_js_fragments_are_not_text(self):
        cs, _ = self.cands("leak.tsx")
        self.assertEqual(cs, [], cs)

    def test_message_catalog_modules_are_skipped_in_a_directory_scan_but_not_when_named(self):
        rc, out, err = run(FIND, self.NL)
        texts = [c["text"] for c in json.loads(out)["candidates"]]
        self.assertNotIn("Weekly Digest Preview", texts)
        self.assertIn("messages.ts", err)
        cs, _ = self.cands("messages.ts")
        self.assertIn("Weekly Digest Preview", [c["text"] for c in cs])

    def test_missing_path_is_a_usage_error_not_an_unsupported_type(self):
        rc, _, err = run(FIND, os.path.join(self.NL, "nope"), os.path.join(self.NL, "Newsletter.tsx"))
        self.assertEqual(rc, 2)
        self.assertIn("no such file or directory", err)

    def test_key_style_follows_the_catalog_and_passes_flags_through(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "en.json")
            json.dump({"buttons": {"viewDestination": "View", "backHome": "Back", "planTrip": "Plan"}, "labels": {"sortBy": "Sort"}}, open(cat, "w"))
            rc, out, err = run(FIND, os.path.join(self.NL, "Newsletter.tsx"))
            cand = os.path.join(d, "c.json")
            open(cand, "w").write(out)
            rc, out, err = run(KEYS, cand, "--catalog", cat)
            sug = json.loads(out)["suggestions"]
            keys = {s["text"]: s["key"] for s in sug}
            self.assertEqual(keys["Subscribe"], "newsletter.button.subscribe")
            self.assertEqual(keys["Stay in the loop"], "newsletter.title.stayInTheLoop")
            hello = next(s for s in sug if s["text"].startswith("Hello"))
            self.assertIn("conditional_text", hello)
            rc, out, err = run(KEYS, cand, "--case", "snake")
            self.assertIn("newsletter.title.stay_in_the_loop", [s["key"] for s in json.loads(out)["suggestions"]])
            ts = os.path.join(d, "messages.ts")
            open(ts, "w").write("export const m = {}")
            rc, out, err = run(KEYS, cand, "--catalog", ts)
            self.assertEqual(rc, 2)
            self.assertIn("JSON only", err)


class StateSetterAndBlurbCandidates(unittest.TestCase):
    def test_state_setter_messages_and_blurb_properties_are_candidates(self):
        """setErr('...') and `blurb: '...'` strings of a React app are candidates (they were missed once)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "A.jsx"), "w") as fh:
                fh.write("const PLANS = [{ id: 'a', blurb: 'For growing teams, billed monthly' }];\n"
                         "export const A = () => { setErr('Please enter a valid email address'); "
                         "setErrorMessage(\"We couldn't send it. Try again.\"); setStatus('loading'); setTab('billing'); return null; };\n")
            rc, out, _ = run(FIND, d, "--format", "json")
            data = json.loads(out)
            data = data.get("candidates", data) if isinstance(data, dict) else data
            texts = {c["text"] for c in data}
            self.assertIn("Please enter a valid email address", texts)
            self.assertIn("We couldn't send it. Try again.", texts)
            self.assertIn("For growing teams, billed monthly", texts)
            self.assertNotIn("billing", texts)


class CheckKeyAndTooLongRecords(unittest.TestCase):
    def test_check_key_flags_reserved_marker_and_parent_collision(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "en.json")
            json.dump({"auth": {"button": "Go"}}, open(cat, "w"))
            rc, out, _ = run(KEYS, "--check-key", "legal.__llsg_terms", "--check-key", "auth.button.login",
                             "--check-key", "legal.terms.body", "--catalog", cat)
            self.assertEqual(rc, 1)
            self.assertIn("legal.__llsg_terms: contains `__llsg_`", out)
            self.assertIn("auth.button.login: collides with catalog key 'auth.button'", out)
            self.assertIn("legal.terms.body: ok", out)
            rc, out, _ = run(KEYS, "--check-key", "legal.terms.body")
            self.assertEqual(rc, 0)

    def test_too_long_record_carries_the_length(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cands = os.path.join(d, "c.json")
            json.dump([{"file": "src/A.jsx", "line": 1, "kind": "text", "hint": "p", "text": "word " * 900,
                        "confidence": "high"}], open(cands, "w"))
            rec = json.loads(run(KEYS, cands)[1])["suggestions"][0]
            self.assertEqual(rec["length"], 4500)
            txt = run(KEYS, cands, "--format", "text")[1]
            self.assertIn("4500 characters", txt)
            self.assertLess(len(txt), 400)               # the long text is cut in the text report


if __name__ == "__main__":
    unittest.main(verbosity=2)
