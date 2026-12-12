#!/usr/bin/env python3
"""Tests for scripts/collect_evidence.py and scripts/render_style_guide.py. Run with: python3 tests/run.py i18n-write-style-guide
(stdlib only, offline, temp folders only). UPDATE_GOLDEN=1 rewrites tests/expected/ from the current output (only when a
change is intended)."""
import sys
sys.dont_write_bytecode = True
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
SCRIPTS = os.path.join(SKILL, "scripts")
EXPECTED = os.path.join(HERE, "expected")
FILLED = os.path.join("fixtures", "worksheet-filled.json")


def run(script, *args, **kw):
    return testkit.run_script(os.path.join(SCRIPTS, script), *args, cwd=HERE, stdin=kw.get("stdin"))


def load_script(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name[:-3], os.path.join(SCRIPTS, name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def golden_text(name, out):
    # the JSON goldens are compared parsed, as the tests compare them; the Markdown golden as text
    return testkit.golden(os.path.join(EXPECTED, name), out, parse=json.loads if name.endswith(".json") else None)


def load(rel):
    with open(os.path.join(HERE, rel), encoding="utf-8") as fh:
        return json.load(fh)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="styleguide-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, doc):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False))
        return path


class Evidence(Base):
    def test_golden_evidence_of_the_app_with_docs(self):
        code, out, err = run("collect_evidence.py", "fixtures/app", "--source-lang", "en", "--docs", "fixtures/docs")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads(golden_text("evidence-app.json", out)))

    def test_golden_evidence_of_a_folder_per_language(self):
        code, out, err = run("collect_evidence.py", "fixtures/app-folders", "--source-lang", "en")
        self.assertEqual((code, err), (0, ""))
        ev = json.loads(out)
        self.assertEqual(ev, json.loads(golden_text("evidence-folders.json", out)))
        self.assertEqual(ev["catalogs"]["layout"], "folder-per-language")

    def test_each_signal_in_the_app_fixture(self):
        ev = load("expected/evidence-app.json")
        a = ev["address"]
        self.assertEqual((a["de"]["status"], a["de"]["informal"], a["de"]["formal"]), ("measured", 20, 2))
        self.assertEqual((a["fr"]["status"], a["fr"]["formal"]), ("measured", 23))
        self.assertEqual(a["cs"]["status"], "too few to tell")
        self.assertEqual(a["es"]["status"], "not measured")
        self.assertGreater(ev["capitalization"]["sentence"], ev["capitalization"]["title"])
        self.assertEqual(ev["tone"]["contractions"], 3)
        self.assertEqual(ev["tone"]["emoji"], 1)
        self.assertEqual([c["token"] for c in ev["do_not_translate"]["candidates"]], ["Quillo", "API", "GitHub"])
        self.assertEqual(ev["punctuation"]["fr"]["quotes"], {"«": 1, "»": 1})
        self.assertEqual((ev["punctuation"]["en"]["ellipsis_three_dots"], ev["punctuation"]["en"]["ellipsis_character"]), (1, 1))
        self.assertEqual(ev["docs"]["files"], ["fixtures/docs/README.md"])
        self.assertNotIn("quillo sync", json.dumps(ev["docs"]))           # code fences are not read

    def catalogs(self, de_texts):
        en = {"k%d" % i: "Text %d" % i for i in range(len(de_texts))}
        de = {"k%d" % i: t for i, t in enumerate(de_texts)}
        self.write("cat/en.json", en)
        self.write("cat/de.json", de)
        code, out, err = run("collect_evidence.py", os.path.join(self.tmp, "cat"), "--source-lang", "en")
        self.assertEqual(code, 0, err)
        return json.loads(out)["address"]["de"]

    def test_fewer_than_20_hits_is_too_few_to_tell(self):
        self.assertEqual(self.catalogs(["Hast du Zeit?"] * 19)["status"], "too few to tell")
        a = self.catalogs(["Hast du Zeit?"] * 20)
        self.assertEqual((a["status"], a["informal"]), ("measured", 20))

    def test_german_formal_at_a_sentence_start_is_not_counted(self):
        a = self.catalogs(["Sie können starten.", "Danke. Sie sind dran.", "Wenn Sie wollen", "Ihr Konto", "Ihr Konto und Ihre Daten"])
        self.assertEqual(a["formal"], 2)        # "Wenn Sie", "Ihre"; never a word at the start of a sentence

    def test_language_without_a_word_list_is_not_measured(self):
        self.write("cat2/en.json", {"a": "Your cart"})
        self.write("cat2/it.json", {"a": "Il tuo carrello"})
        code, out, err = run("collect_evidence.py", os.path.join(self.tmp, "cat2"), "--source-lang", "en")
        self.assertEqual(json.loads(out)["address"]["it"]["status"], "not measured")

    def test_unsupported_input_is_exit_3(self):
        code, out, err = run("collect_evidence.py", "fixtures/po/messages.po", "--source-lang", "en")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("JSON catalogs", err)
        self.assertEqual(run("collect_evidence.py", "fixtures/po", "--source-lang", "en")[0], 3)
        self.assertEqual(run("collect_evidence.py", "fixtures/app", "--source-lang", "pt")[0], 3)     # no source catalog
        self.write("bad/en.json", "{not json")
        self.assertEqual(run("collect_evidence.py", os.path.join(self.tmp, "bad"), "--source-lang", "en")[0], 3)

    def test_help(self):
        for script in ("collect_evidence.py", "render_style_guide.py"):
            code, out, err = run(script, "--help")
            self.assertEqual((code, err), (0, ""), script)
            self.assertIn("usage", out.lower())


class Worksheet(Base):
    def test_golden_worksheet_and_its_format(self):
        path = os.path.join(self.tmp, "worksheet.json")
        code, out, err = run("collect_evidence.py", "fixtures/app", "--source-lang", "en", "--worksheet", path)
        self.assertEqual(code, 0)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        ws = json.loads(text)
        self.assertEqual(ws, json.loads(golden_text("worksheet-app.json", text)))
        self.assertEqual((ws["source_language"], ws["languages"]), ("en", ["cs", "de", "es", "fr"]))
        ids = [r["id"] for r in ws["rows"]]
        self.assertEqual(len(ids), len(set(ids)))
        for r in ws["rows"]:
            self.assertEqual(list(r), ["id", "rule", "language", "evidence", "decision", "value", "text", "basis"])
            self.assertEqual(r["decision"], "TODO")
            self.assertIn("examples", r["evidence"])
        for lang in ws["languages"]:
            for rule in ("formality", "address", "verb-form"):
                self.assertIn("%s.%s" % (rule, lang), ids)
            self.assertEqual(next(r for r in ws["rows"] if r["id"] == "verb-form." + lang)["evidence"]["examples"], [])
        self.assertEqual({r["rule"] for r in ws["rows"]}, {"tone", "formality", "address", "verb-form", "gender", "capitalization",
                                                          "punctuation", "do-not-translate", "product", "audience", "links"})

    def test_worksheet_on_stdout_writes_no_file(self):
        before = sorted(os.listdir(self.tmp))
        code, out, err = run("collect_evidence.py", "fixtures/app", "--source-lang", "en", "--worksheet", "-")
        self.assertEqual(code, 0)
        ws = json.loads(out)
        self.assertEqual(sorted(ws), ["languages", "rows", "source_language"])
        self.assertTrue(all(r["decision"] == "TODO" for r in ws["rows"]))
        self.assertEqual(sorted(os.listdir(self.tmp)), before)
        self.assertFalse(os.path.lexists(os.path.join(HERE, "-")))

    def test_existing_worksheet_path_is_refused(self):
        path = self.write("worksheet.json", "keep me")
        code, out, err = run("collect_evidence.py", "fixtures/app", "--source-lang", "en", "--worksheet", path)
        self.assertEqual((code, out), (2, ""))
        with open(path) as fh:
            self.assertEqual(fh.read(), "keep me")


class Render(Base):
    def filled(self):
        return load(FILLED)

    def render(self, ws, *extra):
        return run("render_style_guide.py", self.write("ws.json", ws), *extra)

    def row(self, ws, rid):
        return next(r for r in ws["rows"] if r["id"] == rid)

    def test_golden_markdown(self):
        code, out, err = run("render_style_guide.py", FILLED)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, golden_text("guide.md", out))

    def test_todo_rows_are_refused(self):
        code, out, err = run("render_style_guide.py", "expected/worksheet-app.json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("decision TODO", err)

    def test_rule_row_without_basis_is_refused(self):
        ws = self.filled()
        self.row(ws, "tone")["basis"] = None
        code, out, err = self.render(ws)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("needs `basis`", err)
        ws = self.filled()
        self.row(ws, "tone")["evidence"]["examples"] = []
        self.assertEqual(self.render(ws)[0], 1)                 # evidence without an example key
        ws = self.filled()
        del self.row(ws, "address.de")["quote"]
        self.assertIn("quoted", self.render(ws)[2])             # the user's words are missing

    def test_unknown_field_and_value_are_refused(self):
        ws = self.filled()
        self.row(ws, "tone")["rule"] = "voice"
        code, _o, err = self.render(ws)
        self.assertEqual(code, 1)
        self.assertIn("unknown rule", err)
        ws = self.filled()
        self.row(ws, "formality.de")["value"] = "chummy"
        code, _o, err = self.render(ws)
        self.assertEqual(code, 1)
        self.assertIn("veryFormal", err)

    def test_bad_urls_are_refused(self):
        for value in ({"web": "ftp://quillo.example"}, {"x" * 65: "https://quillo.example"}, {"web": "quillo.example"}, {}):
            ws = self.filled()
            self.row(ws, "links")["value"] = value
            code, _o, err = self.render(ws)
            self.assertEqual(code, 1, value)
            self.assertIn("projectUrls", err)

    def test_address_needs_a_language_and_a_known_language(self):
        ws = self.filled()
        self.row(ws, "address.de")["language"] = None
        self.assertIn("per language only", self.render(ws)[2])
        ws = self.filled()
        self.row(ws, "address.de")["language"] = "it"
        self.assertIn("not a language of the worksheet", self.render(ws)[2])

    def test_worksheet_from_stdin(self):
        with open(os.path.join(HERE, FILLED), encoding="utf-8") as fh:
            text = fh.read()
        code, out, err = run("render_style_guide.py", "-", stdin=text)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, load_text("expected/guide.md"))

    def test_row_without_language_key_is_a_base_row(self):
        ws = self.filled()
        del self.row(ws, "product")["language"]
        code, out, err = self.render(ws)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("## About the product", out)

    def test_malformed_languages_are_refused_not_a_crash(self):
        ws = self.filled()
        self.row(ws, "tone")["language"] = 7
        code, out, err = self.render(ws)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("language code or null", err)
        ws = self.filled()
        ws["languages"] = ["de", 3]
        code, out, err = self.render(ws)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("list of language codes", err)

    def test_limits_match_the_server(self):
        ws = self.filled()
        self.row(ws, "capitalization")["text"] = "Sentence case.\x00"
        self.assertIn("NUL", self.render(ws)[2])
        for url in ("http://[::1", "https://exa mple.com", "https://", "http://example.com:port/", "mailto:a@example.com"):
            ws = self.filled()
            self.row(ws, "links")["value"] = {"web": url}
            code, out, err = self.render(ws)
            self.assertEqual(code, 1, url)
            self.assertIn("projectUrls", err)
            self.assertNotIn("Traceback", err)

    def test_new_file_that_appears_before_the_write_is_kept(self):
        mod = load_script("render_style_guide.py")
        path = os.path.join(self.tmp, "guide.md")

        def hook(target):
            with open(target, "w") as fh:
                fh.write("the team's guide\n")

        mod._before_publish = hook
        self.assertFalse(mod.write_md(path, "new\n", overwrite=False))
        with open(path) as fh:
            self.assertEqual(fh.read(), "the team's guide\n")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["guide.md"])

    @unittest.skipIf(not hasattr(os, "symlink"), "no symlinks")
    def test_overwrite_replaces_a_symlink_not_its_target(self):
        target = self.write("shared.md", "shared file\n")
        link = os.path.join(self.tmp, "guide.md")
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not permitted")
        code, out, err = run("render_style_guide.py", FILLED, "--out-md", link, "--overwrite")
        self.assertEqual(code, 0, err)
        with open(target) as fh:
            self.assertEqual(fh.read(), "shared file\n")
        self.assertFalse(os.path.islink(link))
        self.assertEqual(load_text_abs(link), load_text("expected/guide.md"))

    def test_out_md_refuses_an_existing_file_without_overwrite(self):
        path = self.write("guide.md", "old guide\n")
        code, out, err = run("render_style_guide.py", FILLED, "--out-md", path)
        self.assertEqual(code, 2)
        with open(path) as fh:
            self.assertEqual(fh.read(), "old guide\n")
        code, out, err = run("render_style_guide.py", FILLED, "--out-md", path, "--overwrite")
        self.assertEqual((code, out), (0, ""))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), load_text("expected/guide.md"))
        new = os.path.join(self.tmp, "new.md")
        self.assertEqual(run("render_style_guide.py", FILLED, "--out-md", new)[0], 0)
        self.assertEqual(run("render_style_guide.py", FILLED, "--overwrite")[0], 2)


def load_text(rel):
    with open(os.path.join(HERE, rel), encoding="utf-8") as fh:
        return fh.read()


def load_text_abs(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class Skill(unittest.TestCase):
    def test_fields_file_is_generated_from_the_server_list(self):
        with open(os.path.join(SCRIPTS, "style_guide_fields.json"), encoding="utf-8") as fh:
            fields = {f["name"]: f for f in json.load(fh)["style_guide_fields"]}
        self.assertEqual(fields["formality"]["values"], ["veryFormal", "formal", "neutral", "casual", "veryCasual"])
        self.assertTrue(fields["languageInstructions"]["per_language_only"])
        self.assertEqual(fields["verbForm"]["values"], ["imperative", "infinitive", "nominal"])

    def test_no_python_fallback_and_shared_references(self):
        with open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        ref = "references/no-python-fallback.md"
        self.assertIn(ref, text)
        self.assertTrue(os.path.isfile(os.path.join(SKILL, ref)), ref)
        for gone in ("references/mcp-usage.md", "references/mcp-scenarios.md", "references/mcp-path.md"):      # no write path ships
            self.assertNotIn(gone, text)
            self.assertFalse(os.path.exists(os.path.join(SKILL, gone)), gone)


if __name__ == "__main__":
    unittest.main(verbosity=1)
