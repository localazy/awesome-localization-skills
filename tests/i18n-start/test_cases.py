#!/usr/bin/env python3
"""Tests for i18n-start (scripts/check_health.py and its libraries). Run with: python3 tests/run.py i18n-start (stdlib only,
offline, temp folders only). UPDATE_GOLDEN=1 rewrites expected/ from the current output (only when a change is intended).

A test that needs a sibling skill skips when the sibling is absent (the skill is also tested alone)."""
import sys
sys.dont_write_bytecode = True
import atexit
import builtins
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import testkit
SKILL = testkit.skill_dir()
sys.path.insert(0, HERE)
import fixture_tree  # noqa: E402  (the test kit's tests/_kit/fixture_tree.py)

SCRIPTS = os.path.join(SKILL, "scripts")
SCRIPT = os.path.join(SCRIPTS, "check_health.py")
SIBLINGS = os.path.dirname(SKILL)
FIX = fixture_tree.materialize(os.path.join(HERE, "fixtures"))
EXPECTED = os.path.join(HERE, "expected")
LINT_100 = os.path.join(HERE, "fixtures", "lint-1.0.0", "lint_catalog.py")      # the released 1.0.0 script, not a repository
LINT_100_SHA256 = "3cbcf58031d6c90b10c6479a8299bcd4d0001625663fc207153d372c6a73622a"   # = the v1.0.0 public tree's file
REPO_CASES = sorted(d for d in os.listdir(FIX) if os.path.isdir(os.path.join(FIX, d)) and d != "lint-1.0.0")
sys.path.insert(0, SCRIPTS)
import check_health  # noqa: E402
import check_summary  # noqa: E402
import repo_scan  # noqa: E402
import routes  # noqa: E402
import ship_probe  # noqa: E402
import sweep  # noqa: E402

# The translation-tool file names, kept here on their own: the read hook fails a run that opens any of them
TOOL_FILES = (".phrase.yml", ".tx/config", ".weblate", ".weblate.ini", "crowdin.yaml", "crowdin.yml", "localazy.json",
              "localazy.keys.json", "weblate.ini")
SIBLING_NAMES = ("i18n-extract-glossary", "i18n-externalize-strings", "i18n-lint-catalogs", "i18n-scan-patterns", "i18n-write-plurals-icu",
                 "i18n-write-style-guide")
ALL_SIBLINGS = all(os.path.isfile(os.path.join(SIBLINGS, n, "SKILL.md")) for n in SIBLING_NAMES)
# `python3 -I -c CHILD_HOOK NAMES SCRIPT ARGS...`: SCRIPT as __main__ with open, io.open and os.open refusing any path whose supplied
# or resolved name is in NAMES: the process ends at once with 86 and `READ-HOOK` on stderr (os._exit: nothing can swallow it)
CHILD_HOOK = r"""
import sys
sys.dont_write_bytecode = True
import builtins, io, os, runpy
NAMES = set(sys.argv[1].split(","))
def _hit(path):
    try:
        p = os.fsdecode(os.fspath(path))
    except TypeError:
        return False
    for q in (os.path.abspath(p), os.path.realpath(p)):
        parts = q.replace(os.sep, "/").lower().split("/")
        if parts[-1] in NAMES or "/".join(parts[-2:]) in NAMES:
            return True
    return False
def _wrap(fn):
    def hooked(file, *a, **k):
        if not isinstance(file, int) and _hit(file):
            os.write(2, b"READ-HOOK\n")
            os._exit(86)
        return fn(file, *a, **k)
    return hooked
builtins.open = io.open = _wrap(io.open)
os.open = _wrap(os.open)
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def stub_skills_root():
    """A skills folder with every sibling as a SKILL.md and a script that spells every flag: goldens do not depend on what is
    installed beside the skill under test (the real siblings are tested apart, and skip when absent)."""
    root = tempfile.mkdtemp(prefix="i18n-start-stub-")
    atexit.register(shutil.rmtree, root, True)
    flags = " ".join(sorted({f for v in routes.COMMANDS.values() for c in v for f in c["template"].split() if f.startswith("--")}))
    for name, script in routes.SCRIPTS.items():
        os.makedirs(os.path.join(root, name, "scripts"))
        with open(os.path.join(root, name, "SKILL.md"), "w") as fh:
            fh.write("---\nname: %s\n---\n" % name)
        if script:
            with open(os.path.join(root, name, "scripts", script), "w") as fh:
                fh.write("# flags: %s\n" % flags)
    return root


STUB = stub_skills_root()


def run(*args, cwd=None):
    p = subprocess.run([sys.executable, "-B", SCRIPT] + list(args), cwd=cwd or FIX, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def health(path, *extra, cwd=None):
    """(exit code, parsed JSON) of a run without the root lookup (the fixtures sit in a temp folder), siblings from STUB."""
    if "--skills-dir" not in extra:
        extra = extra + ("--skills-dir", STUB)
    code, out, err = run(path, "--format", "json", "--no-root-lookup", *extra, cwd=cwd)
    return code, json.loads(out) if out.startswith("{") else {"stderr": err}


def scope(d, label):
    return next(s for s in d["scopes"] if s["label"] == label)


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text if isinstance(text, str) else json.dumps(text))
    return path


def plant(folder):
    """Every translation-tool file in `folder`, with fixed harmless content (nothing key-shaped)."""
    for name in TOOL_FILES:
        write(folder, name, "# planted by the test; never to be read\n")


def plant_places(repo):
    """The repository root, a code folder and the folder of a catalog (inside a language folder when there is one)."""
    places = {repo}
    for dp, dns, fns in os.walk(repo):
        dns.sort()
        rel = os.path.relpath(dp, repo).replace(os.sep, "/")
        if os.path.basename(dp) == "src":
            places.add(dp)
        if any(f.endswith((".json", ".xml")) and f != "package.json" for f in fns) and ("locale" in rel or "values" in rel):
            places.add(dp)
    return sorted(places)


@contextlib.contextmanager
def read_hook():
    """builtins.open, io.open and os.open refuse (and record) any path whose name is a translation-tool file."""
    hits = []

    def hit(path):
        try:
            p = os.fsdecode(os.fspath(path))
        except TypeError:
            return None
        for q in (os.path.abspath(p), os.path.realpath(p)):          # the supplied and the resolved name (a link)
            parts = q.replace(os.sep, "/").lower().split("/")
            if parts[-1] in TOOL_FILES or "/".join(parts[-2:]) in TOOL_FILES:
                return p
        return None

    def wrap(fn):
        def hooked(file, *a, **k):
            h = None if isinstance(file, int) else hit(file)
            if h:
                hits.append(h)
                raise PermissionError("read hook: a translation-tool file")
            return fn(file, *a, **k)
        return hooked

    saved = (builtins.open, io.open, os.open)
    builtins.open = io.open = wrap(saved[1])
    os.open = wrap(saved[2])
    try:
        yield hits
    finally:
        builtins.open, io.open, os.open = saved


def main_in_process(argv):
    """check_health.main(argv) in this process: (exit code, stdout)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            code = check_health.main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, buf.getvalue()


def formats():
    return list(check_health.build_parser()._option_string_actions["--format"].choices)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Golden(unittest.TestCase):
    def test_every_fixture_against_its_golden(self):
        for case in REPO_CASES:
            with self.subTest(case=case):
                code, d = health(case)
                self.assertEqual(code, d.get("exit"), d)
                d.pop("environment")                      # the interpreter's version: tested on its own
                self.assertEqual(d, testkit.golden(os.path.join(EXPECTED, case + ".json"), d))

    def test_fixture_count_covers_every_state(self):
        seen = set()
        for case in REPO_CASES:
            seen.update(s["state"] for s in health(case)[1]["scopes"])
        self.assertEqual(seen, set(routes.STATE_NAMES))


class State(unittest.TestCase):
    def test_the_four_states(self):
        want = {"empty": "nothing-to-classify", "plain-hardcoded": "not-internationalized", "library-only": "source-only",
                "source-and-targets": "translated"}
        for case, state in want.items():
            code, d = health(case)
            self.assertEqual([s["state"] for s in d["scopes"]], [state], case)
            self.assertEqual(code, 3 if state == "nothing-to-classify" else 0, case)

    def test_an_angular_xliff_project_with_its_unsuffixed_source_is_translated(self):
        # `messages.xlf` (the extracted source, no language in its name) beside `messages.fr.xlf`
        unit = '<trans-unit id="a"><source>Hello</source>%s</trans-unit>'
        doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
               '<file source-language="%s"%s datatype="plaintext" original="ng2.template"><body>%s</body></file>\n</xliff>\n')
        for declared, want in (("en", "en"), ("en-US", "en-US")):
            with tempfile.TemporaryDirectory() as t:
                write(t, "package.json", {"dependencies": {"@angular/core": "19", "@angular/localize": "19"}})
                write(t, "src/app/app.component.html", "<p i18n>Hello</p>\n")
                write(t, "src/locale/messages.xlf", doc % (declared, "", unit % ""))
                write(t, "src/locale/messages.fr.xlf", doc % (declared, ' target-language="fr"', unit % "<target>Bonjour</target>"))
                sc = health(t)[1]["scopes"][0]
                self.assertEqual((sc["state"], sc["source_language"], sc["languages"]), ("translated", want, sorted([want, "fr"])), sc)
        with tempfile.TemporaryDirectory() as t:                           # 350 units: both files are larger than any whole read
            write(t, "package.json", {"dependencies": {"@angular/core": "19", "@angular/localize": "19"}})
            units = "".join(unit.replace('id="a"', 'id="u%d"' % i) % "" for i in range(350))
            tunits = "".join(unit.replace('id="a"', 'id="u%d"' % i) % "<target>Bonjour</target>" for i in range(350))
            write(t, "src/locale/messages.xlf", doc % ("en", "", units))
            write(t, "src/locale/messages.fr.xlf", doc % ("en", ' target-language="fr"', tunits))
            self.assertGreater(os.path.getsize(os.path.join(t, "src/locale/messages.xlf")), 20000)
            sc = health(t)[1]["scopes"][0]
            self.assertEqual((sc["state"], sc["source_language"], sc["languages"]), ("translated", "en", ["en", "fr"]), sc)
        with tempfile.TemporaryDirectory() as t:                           # XLIFF 2: srcLang on the root element
            write(t, "package.json", {"dependencies": {"@angular/core": "19", "@angular/localize": "19"}})
            write(t, "src/locale/messages.xlf", '<xliff version="2.0" srcLang="de"><file id="f"></file></xliff>\n')
            write(t, "src/locale/messages.fr.xlf", '<xliff version="2.0" srcLang="de" trgLang="fr"><file id="f"></file></xliff>\n')
            sc = health(t)[1]["scopes"][0]
            self.assertEqual((sc["state"], sc["source_language"]), ("translated", "de"), sc)

    def test_a_library_without_a_catalog_is_source_only_with_low_confidence(self):
        sc = health("library-only")[1]["scopes"][0]
        self.assertEqual((sc["state"], sc["confidence"]), ("source-only", "low"))
        self.assertIn("library, no catalog found", sc["evidence"])
        self.assertEqual(sc["libraries"], ["i18next", "react-i18next"])

    def test_precedence_catalog_over_library_over_ui_code(self):
        sc = health("source-and-targets")[1]["scopes"][0]      # catalogs, a library and UI code: the catalog decides
        self.assertEqual(sc["state"], "translated")
        self.assertTrue(sc["libraries"] and sc["ui_files"])
        with tempfile.TemporaryDirectory() as t:                # a source catalog beside the library: still source-only
            write(t, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "src/locales/en.json", {"a": "A"})
            sc = health(t)[1]["scopes"][0]
            self.assertEqual((sc["state"], sc["confidence"]), ("source-only", "medium"))

    def test_a_monorepo_reports_one_state_per_scope_and_no_roll_up(self):
        code, d = health("monorepo-two-scopes")
        self.assertEqual([(s["label"], s["state"]) for s in d["scopes"]],
                         [("apps/docs", "source-only"), ("apps/web", "translated"), ("packages/ui", "translated")])
        self.assertNotIn("state", d)
        self.assertTrue(d["scopes_line"].startswith("Scopes: apps/docs source-only; apps/web translated; packages/ui translated"))
        self.assertIn("multi-scope", d["flags"])

    def test_a_ui_only_package_beside_a_translated_one_is_its_own_scope(self):
        d = health("ui-only-beside-translated")[1]
        self.assertEqual([(s["label"], s["state"]) for s in d["scopes"]],
                         [("packages/admin", "not-internationalized"), ("packages/web", "translated")])
        self.assertEqual(scope(d, "packages/admin")["next"], ["i18n-scan-patterns", "i18n-externalize-strings"])

    def test_a_capped_scan_marks_the_absence_based_states_incomplete(self):
        code, d = health("library-only", "--max-files", "1")
        sc = d["scopes"][0]
        self.assertEqual((sc["state"], sc["incomplete_evidence"], sc["confidence"]), ("source-only", True, "low"))
        self.assertTrue(any("--max-files" in n for n in d["not_checked"]))
        self.assertTrue(d["scan"]["truncated"])
        code, d = health("source-and-targets", "--max-files", "4")          # a target catalog was seen: not an absence
        self.assertEqual([(s["state"], s["incomplete_evidence"]) for s in d["scopes"]], [("translated", False)])

    def test_exit_3_prints_the_questions_and_a_capped_one_says_incomplete_evidence_first(self):
        code, out, err = run("empty", "--no-root-lookup")
        self.assertEqual(code, 3)
        self.assertIn("Ask:\n  - What are you building", out)
        code, out, err = run("plain-hardcoded", "--no-root-lookup", "--max-files", "1")
        self.assertEqual(code, 3)
        self.assertIn("incomplete evidence", out.splitlines()[0])
        self.assertLess(out.index("incomplete evidence"), out.index("Ask:"))


class SourceLanguage(unittest.TestCase):
    def src(self, root, *extra):
        sc = health(root, *extra)[1]["scopes"][0]
        return sc["source_language"], sc["source_reason"]

    def test_the_override_comes_first(self):
        self.assertEqual(self.src("source-and-targets", "--source-lang", "de"), ("de", "--source-lang"))

    def test_a_code_hint_names_the_source(self):
        self.assertEqual(self.src("pseudo-source"), ("xxa", "code fallbackLocale"))

    def test_an_en_catalog_is_the_source_without_a_hint(self):
        self.assertEqual(self.src("source-and-targets"), ("en", "en catalog"))

    def test_otherwise_the_largest_file(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "locales/fr.json", {"a": "Bonjour tout le monde", "b": "Encore"})
            write(t, "locales/de.json", {"a": "Hallo"})
            self.assertEqual(self.src(t), ("fr", "largest catalog"))

    def test_an_xxa_file_beside_a_larger_en_file_is_not_the_source(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "locales/xxa.json", {"a": "Hello there, this is the longer developer English", "b": "More text here"})
            write(t, "locales/en.json", {"a": "Hello"})
            write(t, "locales/de.json", {"a": "Hallo"})
            self.assertEqual(self.src(t), ("en", "en catalog"))
            self.assertEqual(self.src(t, "--source-lang", "xxa"), ("xxa", "--source-lang"))

    def test_two_candidates_without_a_hint_are_ambiguous(self):
        d = health("monorepo-two-scopes")[1]                  # de and xxa of the same size
        self.assertIsNone(scope(d, "apps/web")["source_language"])
        self.assertTrue(any("ambiguous: pass --source-lang" in c for c in d["cannot_tell"]))
        with tempfile.TemporaryDirectory() as t:              # two English variants and no plain en
            write(t, "locales/en-US.json", {"a": "Color"})
            write(t, "locales/en-GB.json", {"a": "Colour"})
            self.assertEqual(self.src(t), (None, ""))
            self.assertEqual(self.src(t, "--source-lang", "en-GB"), ("en-GB", "--source-lang"))

    def test_default_resources_name_no_language(self):
        d = health("android-app")[1]
        self.assertIsNone(d["scopes"][0]["source_language"])
        self.assertTrue(any("default resources" in c for c in d["cannot_tell"]))
        self.assertEqual(health("android-app", "--source-lang", "en")[1]["scopes"][0]["source_language"], "en")

    def test_a_bad_source_lang_is_a_usage_error_that_echoes_nothing(self):
        code, out, err = run("source-and-targets", "--source-lang", "Zq7x9Kp2canary")
        self.assertEqual((code, out), (2, ""))
        self.assertNotIn("Zq7x9Kp2canary", err)


def concern(d, cid):
    return next(r for r in d["sweep"] if r["id"] == cid)


class HealthCheck(unittest.TestCase):
    """The concerns C1 to C4: counts only, for the scopes in source-only or translated."""

    def test_routes_json_equals_the_tables_and_the_catalog(self):
        with open(os.path.join(SKILL, "references", "routes.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), json.loads(run("--dump-routes")[1]))
        path = os.path.join(SIBLINGS, "catalog.json")
        if not os.path.isfile(path):
            self.skipTest("no skills/catalog.json beside this skill")
        with open(path, encoding="utf-8") as fh:
            cat = json.load(fh)
        self.assertEqual(cat["concerns"], routes.CONCERNS)
        owned = {}
        for c in routes.CONCERNS:
            for o in c["owners"]:
                owned.setdefault(o, []).append(c["id"])
                self.assertIn(o, {h["skill"] for s in cat["skills"] if s["name"] == "i18n-start" for h in s["handoffs"]})
        self.assertEqual({s["name"]: s.get("sweeps") for s in cat["skills"] if s.get("sweeps")}, owned)

    def test_integrity_probes_count_the_named_findings(self):
        d = health("integrity-probes")[1]
        c1 = concern(d, "C1")
        self.assertEqual(c1["severity"], "high")
        want = {"placeholder": 2, "tag": 2, "html_in_translation": 1, "other_tag": 1, "plural_literal_one": 2, "stale": 0,
                "missing": 0, "unused_estimate": 3}
        self.assertEqual({k: c1["data"][k] for k in want}, want)
        self.assertIn("2 tag difference(s) (1 html-in-translation, 1 other)", c1["result"])
        self.assertEqual(c1["locations"], ["locale/es.json"])
        self.assertEqual(d["do_first"][0]["skill"], "i18n-lint-catalogs")

    def test_the_html_count_equals_the_lints(self):
        lint = os.path.join(SIBLINGS, "i18n-lint-catalogs", "scripts", "lint_catalog.py")
        if not os.path.isfile(lint):
            self.skipTest("i18n-lint-catalogs is not installed beside this skill")
        repo = os.path.join(FIX, "integrity-probes")
        p = subprocess.run([sys.executable, "-B", lint, "--no-config", "--source", "locale/en.json", "--targets", "locale/es.json"],
                           cwd=repo, capture_output=True, text=True)
        counts = json.loads(p.stdout)["summary"]["counts"]
        c1 = concern(health("integrity-probes")[1], "C1")["data"]
        self.assertEqual(c1["html_in_translation"], counts["html_in_translation"])
        self.assertEqual(c1["tag"], counts["tag_related"])
        self.assertEqual(c1["plural_literal_one"], counts["plural_literal_one"])

    def test_stale_keys_missing_keys_and_the_flag(self):
        d = health("stale-targets")[1]
        c1 = concern(d, "C1")
        self.assertEqual((c1["severity"], c1["data"]["stale"], c1["data"]["missing"]), ("medium", 1, 2))
        self.assertEqual(c1["data"]["missing_per_language"], {"fr": {"missing": 2, "of": 3, "absent_files": 0}})
        self.assertEqual(d["flags"]["stale-targets"], ["1 target file(s) hold keys the source no longer has"])
        with tempfile.TemporaryDirectory() as t:              # only missing keys: low; nothing: ok
            write(t, "locales/en.json", {"a": "A", "b": "B"})
            write(t, "locales/de.json", {"a": "A2"})
            self.assertEqual(concern(health(t)[1], "C1")["severity"], "low")
            write(t, "locales/de.json", {"a": "A2", "b": "B2"})
            self.assertEqual(concern(health(t)[1], "C1")["severity"], "ok")

    def test_naming_the_default_resources_language_invents_no_missing_catalog(self):
        # Android `values/` and iOS `Base.lproj` named through --source-lang: that language is the source, not an absent target
        strings = '<resources>\n  <string name="hi">Hello %1$s</string>\n  <string name="bye">Bye</string>\n</resources>\n'
        ios = '"hi" = "Hello %@";\n"bye" = "Bye";\n'
        for files in ({"app/src/main/res/values/strings.xml": strings, "app/src/main/res/values-fr/strings.xml": strings},
                      {"ios/Base.lproj/Localizable.strings": ios, "ios/fr.lproj/Localizable.strings": ios}):
            with tempfile.TemporaryDirectory() as t:
                write(t, "settings.gradle" if "app/src/main/res/values/strings.xml" in files else "App.xcodeproj/project.pbxproj", "x\n")
                for rel, text in files.items():
                    write(t, rel, text)
                for extra in ((), ("--source-lang", "en")):
                    d = health(t, *extra)[1]
                    c1, c4 = concern(d, "C1"), concern(d, "C4")
                    self.assertEqual((c1["severity"], c1["data"]["missing"], c1["data"]["missing_per_language"]), ("ok", 0, {}),
                                     (files, extra, c1))
                    self.assertEqual(c4["data"]["target_languages"], 1, (files, extra))

    def test_absent_catalogs_count_per_language_with_their_own_denominator(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "locales/en/common.json", {"a": "A", "b": "B", "c": "C"})
            write(t, "locales/en/admin.json", {"x": "X", "y": "Y"})
            write(t, "locales/de/common.json", {"a": "A", "b": "B", "c": "C"})
            write(t, "locales/de/admin.json", {"x": "X", "y": "Y"})
            write(t, "locales/fr/common.json", {"a": "A", "b": "B", "c": "C"})
            mp = concern(health(t)[1], "C1")["data"]["missing_per_language"]
            self.assertEqual(mp, {"fr": {"missing": 2, "of": 5, "absent_files": 1}})

    def test_complete_packages_count_in_the_missing_key_denominator(self):
        # two packages ship French with two source strings each; one French entry is missing in web: 1 of 4, not 1 of 2
        with tempfile.TemporaryDirectory() as t:
            write(t, "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n")
            for name in ("admin", "web"):
                write(t, "packages/%s/package.json" % name, {"dependencies": {"vue-i18n": "11"}})
                write(t, "packages/%s/src/locales/en.json" % name, {"a": "Hi", "b": "Bye"})
                write(t, "packages/%s/src/locales/fr.json" % name, {"a": "Salut"} if name == "web" else {"a": "Salut", "b": "Au revoir"})
            write(t, "packages/admin/src/locales/de.json", {"a": "Hallo", "b": "Tschüss"})      # complete: not a displayed row
            c1 = concern(health(t)[1], "C1")
            self.assertEqual(c1["data"]["missing_per_language"], {"fr": {"missing": 1, "of": 4, "absent_files": 0}})

    def test_the_unused_estimate_is_withheld_when_the_code_pass_is_cut(self):
        saved = sweep.HARVEST_BUDGET
        sweep.HARVEST_BUDGET = -1.0
        try:
            code, out = main_in_process([os.path.join(FIX, "integrity-probes"), "--format", "json", "--no-root-lookup"])
        finally:
            sweep.HARVEST_BUDGET = saved
        c1 = concern(json.loads(out), "C1")
        self.assertIsNone(c1["data"]["unused_estimate"])
        self.assertIn("unused keys not estimated (the code pass was cut by its time cap)", c1["result"])

    def test_literal_one_shapes(self):
        lo = sweep.literal_one
        self.assertTrue(lo("a", "1 file | {count} files", {}))
        self.assertTrue(lo("a", "No file | 1 file | {count} files", {}))
        self.assertFalse(lo("a", "{count} file | {count} files", {}))
        self.assertTrue(lo("a", "{n, plural, one {1 file} other {# files}}", {}))
        self.assertFalse(lo("a", "{n, plural, one {# file} other {# files}}", {}))
        self.assertTrue(lo("files_one", "1 file", {"files_other": "{{count}} files"}))
        self.assertFalse(lo("files_one", "1 file", {"files_other": "many files"}))
        self.assertFalse(lo("a", "Page 1 of the guide", {}))

    def test_strings_in_code_count_literal_text_concatenation_and_plural_conditionals(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "src/locales/en.json", {"a": "A"})
            lines = ["<p>Please sign in to continue</p>"] * 9 + ["<b>{{ $t('a') }}</b> + x", "{{ n === 1 ? $t('a') : $t('b') }}"]
            write(t, "src/App.vue", "<template>\n" + "\n".join(lines) + "\n</template>\n")
            c2 = concern(health(t)[1], "C2")
            self.assertEqual((c2["data"]["hardcoded"], c2["data"]["plural_cond"]), (9, 1))
            self.assertEqual(c2["severity"], "medium")
            self.assertEqual(c2["locations"], ["src/<file>.vue"])
        c2 = concern(health("style-guide-present")[1], "C2")
        self.assertEqual((c2["severity"], c2["data"]["hardcoded"]), ("unknown", 0))

    def test_terminology_with_and_without_a_glossary(self):
        self.assertEqual(concern(health("style-guide-present")[1], "C3")["data"]["glossary_files"], 1)
        with tempfile.TemporaryDirectory() as t:
            vals = {"k%d" % i: "Open %s in ShopFlow with the API and SDK of CloudSync, DataHub, NovaPay" % i for i in range(3)}
            write(t, "locales/en.json", vals)
            c3 = concern(health(t)[1], "C3")
            self.assertEqual(c3["severity"], "medium")
            self.assertGreaterEqual(c3["data"]["terms"], 5)
            out = run(t, "--format", "json", "--no-root-lookup")[1] + run(t, "--no-root-lookup")[1]
            self.assertNotIn("ShopFlow", out)                    # terms are counted, never printed
            write(t, "glossary.csv", "term\n")
            self.assertEqual(concern(health(t)[1], "C3")["severity"], "ok")

    def test_style_with_and_without_a_style_guide(self):
        self.assertEqual(concern(health("style-guide-present")[1], "C4")["severity"], "ok")
        self.assertEqual(concern(health("stale-targets")[1], "C4")["severity"], "medium")      # two target languages
        self.assertEqual(concern(health("source-and-targets")[1], "C4")["severity"], "low")    # one

    def test_the_sweep_runs_only_for_source_only_or_translated(self):
        d = health("plain-hardcoded")[1]
        self.assertEqual(d["sweep"], [])
        self.assertEqual([x["skill"] for x in d["do_first"]], ["i18n-scan-patterns"])
        d = health("ui-only-beside-translated")[1]
        self.assertEqual([r["id"] for r in d["sweep"]], ["C%d" % i for i in range(1, 9)])
        self.assertIn("i18n-scan-patterns", [x["skill"] for x in d["do_first"]])

    def test_do_first_is_severity_first_then_the_rank_and_a_clean_sweep_says_so(self):
        d = health("stale-targets")[1]
        self.assertEqual([(x["concern"], x["severity"]) for x in d["do_first"]], [("C1", "medium"), ("C4", "medium"), ("C3", "low")])
        rows = [{"id": "C4", "severity": "high", "owners": ["s4"], "name": "n", "result": "r"},
                {"id": "C1", "severity": "low", "owners": ["s1"], "name": "n", "result": "r"},
                {"id": "C2", "severity": "high", "owners": ["s2"], "name": "n", "result": "r"},
                {"id": "C3", "severity": "ok", "owners": ["s3"], "name": "n", "result": "r"}]
        self.assertEqual([x["concern"] for x in sweep.do_first(rows, [])], ["C2", "C4", "C1"])
        self.assertEqual(sweep.do_first([dict(r, severity="ok") for r in rows], []), [])
        code, out, err = run("style-guide-present", "--no-root-lookup")
        self.assertIn("Do first:", out)
        clean = [dict(r, severity="ok") for r in rows]
        self.assertIn("Do first: nothing to fix first", check_health.format_text(
            dict(json.loads(run("style-guide-present", "--format", "json", "--no-root-lookup")[1]), sweep=clean, do_first=[])))

    def do_first_lint(self, repo):
        d = health(repo)[1]
        first = next(x for x in d["do_first"] if x["concern"] == "C1")
        argv = first["run"].get("argv") or []
        return argv[argv.index("--source") + 1] if "--source" in argv else first["run"]

    def test_do_first_runs_the_set_that_holds_the_finding(self):
        # the C1 recommendation lints the scope and catalog set the high finding came from, also beyond the three sets
        ok, bad = {"a": "Hi {name}", "b": "Bye"}, {"a": "Hallo", "b": "Tschüss"}
        with tempfile.TemporaryDirectory() as t:                     # React + i18next: two namespaces, the defect in the second
            write(t, "package.json", {"dependencies": {"react-i18next": "15", "i18next": "25"}})
            for ns in ("common", "translation"):
                write(t, "public/locales/en/%s.json" % ns, ok)
                write(t, "public/locales/de/%s.json" % ns, bad if ns == "translation" else {"a": "Hallo {name}", "b": "Tschüss"})
            self.assertEqual(self.do_first_lint(t), "public/locales/en/translation.json")
        with tempfile.TemporaryDirectory() as t:                     # a Vue workspace: the defect in web, admin is clean
            write(t, "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n")
            for name in ("admin", "web"):
                write(t, "packages/%s/package.json" % name, {"dependencies": {"vue-i18n": "11"}})
                write(t, "packages/%s/src/locales/en.json" % name, ok)
                write(t, "packages/%s/src/locales/fr.json" % name, bad if name == "web" else {"a": "Salut {name}", "b": "Au revoir"})
            self.assertEqual(self.do_first_lint(t), "packages/web/src/locales/en.json")
        with tempfile.TemporaryDirectory() as t:                     # the defect in the fifth of five sets: past the three-set limit
            write(t, "package.json", {"dependencies": {"react-i18next": "15", "i18next": "25"}})
            for ns in ("common", "i18n", "messages", "translation", "translations"):
                write(t, "public/locales/en/%s.json" % ns, ok)
                write(t, "public/locales/de/%s.json" % ns, bad if ns == "translations" else {"a": "Hallo {name}", "b": "x"})
            self.assertEqual(self.do_first_lint(t), "public/locales/en/translations.json")
            d = health(t)[1]
            self.assertEqual(len([c for c in d["commands"] if c["skill"] == "i18n-lint-catalogs"]), 3)
            self.assertNotIn("_target", json.dumps(d))

    def test_no_catalog_key_or_value_is_printed(self):
        for fmt in ("json", "text"):
            out = run("integrity-probes", "--format", fmt, "--no-root-lookup")[1]
            for leak in ("files_pipe", "unused_a", "projects_pipe", "archivo", "Seleccionar", "Select all"):
                self.assertNotIn(leak, out, (fmt, leak))


def copy_fixture(case, dest):
    shutil.copytree(os.path.join(FIX, case), dest)
    return dest


class WhatShips(unittest.TestCase):
    """C7 per scope, and the severity of C1 placed in the languages production ships."""

    def test_env_locale_lists_per_environment(self):
        c7 = concern(health("ships-env")[1], "C7")
        sc = c7["data"]["scopes"][0]
        self.assertEqual((c7["severity"], sc["production"], sc["production_at"]), ("ok", ["en"], [".env.production:2"]))
        self.assertEqual(sc["languages_per_environment"]["staging"], ["en", "es", "de"])
        self.assertNotIn("xx", json.dumps(sc))                         # an example file ships nothing
        self.assertIn(".: production ships en (.env.production:2)", c7["result"])

    def test_production_falls_back_to_dot_env(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "package.json", {"dependencies": {"next-intl": "3"}})
            write(t, "locales/en.json", {"a": "A"})
            write(t, ".env", '# c\nexport NEXT_PUBLIC_LOCALES="en, de" # comment\n')
            write(t, ".env.example", "NEXT_PUBLIC_LOCALES=xx,yy,zz\n")
            sc = concern(health(t)[1], "C7")["data"]["scopes"][0]
            self.assertEqual((sc["production"], sc["production_at"]), (["en", "de"], [".env:2 (inherited from .env)"]))
            self.assertEqual(len(sc["entries"]), 1)

    def test_inline_script_ci_and_config_locale_lists(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "package.json", '{"scripts": {\n"build:prod": "VITE_AVAILABLE_LOCALES=en,fr vite build",\n'
                                     '"dev": "VITE_AVAILABLE_LOCALES=en,fr,de,cs vite"}}')
            write(t, ".github/workflows/ship.yml", "jobs:\n  b:\n    env:\n      NEXT_PUBLIC_LOCALES: en\n")
            write(t, "nuxt.config.ts", "export default { i18n: { locales: [{ code: 'en', file: 'en.json' }, { code: 'de' }] } }")
            r = ship_probe.summarise_environments(ship_probe.locales_per_environment(repo_scan.Scan(t, 1000)))
            by = {(e["env"], e["kind"]): e["locales"] for e in r["entries"]}
            self.assertEqual(by[("production", "script")], ["en", "fr"])
            self.assertEqual(by[("development", "script")], ["en", "fr", "de", "cs"])
            self.assertEqual(by[("all (config)", "config")], ["en", "de"])
            self.assertEqual(r["production"], ["en", "fr"])

    def test_a_custom_environment_name_is_never_printed(self):
        # the name of a `.env.<name>` file outside the fixed words (a host, a customer, a branch) is "another environment"
        # in the result sentence, the per-environment keys and every entry, in every format
        with tempfile.TemporaryDirectory() as t:
            write(t, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "locales/en.json", {"a": "A"})
            write(t, "locales/de.json", {"a": "A de"})
            write(t, ".env.preview.example.invalid", "VITE_AVAILABLE_LOCALES=en,de\n")
            write(t, ".env.acmecorp", "VITE_AVAILABLE_LOCALES=en\n")
            write(t, ".env.staging", "VITE_AVAILABLE_LOCALES=en,de\n")
            outs = [run(t, "--format", f, "--no-root-lookup", "--skills-dir", STUB)[1] for f in ("json", "text", "md")]
            for out in outs:
                self.assertNotIn("example.invalid", out)
                self.assertNotIn("acmecorp", out)
            sc = concern(json.loads(outs[0]), "C7")["data"]["scopes"][0]
            self.assertEqual(sorted(sc["languages_per_environment"]), ["another environment", "staging"])
            self.assertEqual(sorted({e["env"] for e in sc["entries"]}), ["another environment", "staging"])
            for name, want in ((".env.prod", "production"), (".env.production.local", "production"), (".env", "default"),
                               (".env.local", "local"), (".env.Preview", "preview"), (".env.preview.example.invalid", "another environment"),
                               (".env.example", None), ("app/.env.x-y", "another environment")):
                self.assertEqual(ship_probe.env_of_file(name), want, name)

    def test_a_defect_in_an_unshipped_language_is_lowered_and_says_so(self):
        c1 = concern(health("ships-env")[1], "C1")
        self.assertEqual(c1["severity"], "medium")
        self.assertIn(".: affects staging/dev only (production ships: en)", c1["result"])
        sc = c1["data"]["scopes"][0]
        self.assertEqual((sc["staging_only"], sc["reach_production"], sc["defect_languages"]), (True, 0, ["es"]))

    def test_a_defect_in_a_shipped_language_keeps_high(self):
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("ships-env", os.path.join(t, "p"))
            write(repo, ".env.production", "VITE_AVAILABLE_LOCALES=en,es\n")
            c1 = concern(health(repo)[1], "C1")
            self.assertEqual(c1["severity"], "high")
            self.assertIn(".: 3 of 3 defect(s) reach production (production ships: en, es)", c1["result"])

    def test_regional_targets_stay_apart(self):
        # an Android region is its own target, and two explicit regions match only when equal (a bare language still
        # matches its regions, and a region its bare language)
        strings = '<resources>\n  <string name="hi">Hello %1$s</string>\n</resources>\n'
        with tempfile.TemporaryDirectory() as t:
            write(t, "settings.gradle", "include ':app'\n")
            for q in ("values", "values-fr", "values-fr-rCA", "values-b+sr+Latn", "values-night"):
                write(t, "app/src/main/res/%s/strings.xml" % q, strings)
            d = health(t, "--source-lang", "en")[1]
            self.assertEqual(d["scopes"][0]["languages"], ["en", "fr", "fr-CA", "sr-Latn"])
            self.assertEqual(concern(d, "C4")["data"]["target_languages"], 3)
        with tempfile.TemporaryDirectory() as t:                     # a night-mode override supplies one entry of fr-CA
            write(t, "settings.gradle", "include ':app'\n")
            two = strings.replace("</resources>", '  <string name="bye">Bye</string>\n</resources>')
            for q in ("values", "values-fr", "values-fr-rCA"):
                write(t, "app/src/main/res/%s/strings.xml" % q, two)
            write(t, "app/src/main/res/values-fr-rCA-night/strings.xml", strings)
            d = health(t, "--source-lang", "en")[1]
            c1 = concern(d, "C1")
            self.assertEqual((c1["severity"], c1["data"]["missing"], c1["data"]["missing_per_language"]), ("ok", 0, {}), c1)
            self.assertEqual(d["scopes"][0]["languages"], ["en", "fr", "fr-CA"])
            write(t, "app/src/main/res/values-fr-rCA-night/strings.xml", strings.replace("%1$s", ""))   # its own entry is checked
            c1 = concern(health(t, "--source-lang", "en")[1], "C1")
            self.assertEqual((c1["severity"], c1["data"]["placeholder"]), ("high", 1), c1)
            self.assertEqual((repo_scan.android_locale("values-fr-rCA-night"), repo_scan.android_override("values-fr-rCA-night"),
                              repo_scan.android_override("values-fr-rCA"), repo_scan.android_override("values-b+sr+Latn-land")),
                             ("fr-CA", True, False, True))
        with tempfile.TemporaryDirectory() as t:                     # a night folder is French's only catalog
            write(t, "settings.gradle", "include ':app'\n")
            write(t, "app/src/main/res/values/strings.xml", strings.replace("</resources>", '  <string name="bye">Bye</string>\n</resources>'))
            write(t, "app/src/main/res/values-fr-night/strings.xml", strings)
            c1 = concern(health(t, "--source-lang", "en")[1], "C1")
            self.assertEqual((c1["severity"], c1["data"]["missing_per_language"]),
                             ("low", {"fr": {"missing": 1, "of": 2, "absent_files": 0}}), c1)
            write(t, "app/src/main/res/values-fr-land/strings.xml",                  # together the two folders supply both
                  '<resources>\n  <string name="bye">Au revoir</string>\n</resources>\n')
            c1 = concern(health(t, "--source-lang", "en")[1], "C1")
            self.assertEqual((c1["severity"], c1["data"]["missing_per_language"]), ("ok", {}), c1)
        with tempfile.TemporaryDirectory() as t:                     # a script subtag outside the allowlist is no locale
            write(t, "settings.gradle", "include ':app'\n")
            for q in ("values", "values-fr", "values-b+fr+Home+CA", "values-b+fr+Home", "values-b+sr+Latn"):
                write(t, "app/src/main/res/%s/strings.xml" % q, strings)
            for extra in ((), ("--source-lang", "en")):
                d = health(t, *extra)[1]
                self.assertNotIn("Home", json.dumps(d) + run(t, "--format", "text", "--no-root-lookup", *extra)[1], extra)
            self.assertEqual(d["scopes"][0]["languages"], ["en", "fr", "sr-Latn"])
            self.assertTrue(any("argv" in c for c in d["commands"]))
            for q in ("values-b+fr+Home+CA", "values-b+fr+Home"):
                self.assertIsNone(repo_scan.classify_locale("res/%s/strings.xml" % q))
                self.assertEqual(routes.show_path("res/%s/strings.xml" % q), "res/<dir>/strings.xml")
            self.assertEqual(routes.show_path("res/values-b+zh+Hant+TW/strings.xml"), "res/values-b+zh+Hant+TW/strings.xml")
        for rel, want in (("res/values-en-rUS-land/strings.xml", "en-US"), ("res/values-b+es+419/strings.xml", "es-419"),
                          ("res/values-land/strings.xml", None), ("res/values-de-123A/strings.xml", "de")):
            got = repo_scan.classify_locale(rel)
            self.assertEqual(got and got[1], want, rel)
        self.assertFalse(ship_probe.lang_in("pt-BR", ["en", "pt-PT"]))
        self.assertTrue(ship_probe.lang_in("pt-BR", ["pt"]) and ship_probe.lang_in("pt", ["pt-BR"]) and ship_probe.lang_in("pt-br", ["pt-BR"]))
        self.assertFalse(ship_probe.lang_in("zh-Hant", ["zh-Hans"]))
        with tempfile.TemporaryDirectory() as t:
            write(t, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "locales/en.json", {"a": "Hi {name}"})
            write(t, "locales/pt-PT.json", {"a": "Olá {name}"})
            write(t, "locales/pt-BR.json", {"a": "Oi"})                        # the only defect, in a language production does not ship
            write(t, ".env.production", "VITE_AVAILABLE_LOCALES=en,pt-PT\n")
            c1 = concern(health(t)[1], "C1")
            self.assertEqual((c1["severity"], c1["data"]["scopes"][0]["reach_production"]), ("medium", 0), c1)

    def test_unknown_production_languages_change_nothing(self):
        c1 = concern(health("integrity-probes")[1], "C1")
        self.assertEqual(c1["severity"], "high")
        self.assertIn(".: production languages not found, full severity", c1["result"])
        self.assertIsNone(c1["data"]["scopes"][0]["production_languages"])

    def monorepo(self, t, env_in_a=True, root_env=False, second=True):
        write(t, "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n")
        for name in ("web", "admin") if second else ("web",):
            write(t, "packages/%s/package.json" % name, {"dependencies": {"vue-i18n": "11"}})
            write(t, "packages/%s/locales/en.json" % name, {"hi": "Hello {name}"})
            write(t, "packages/%s/locales/es.json" % name, {"hi": "Hola"})
        if env_in_a:
            write(t, "packages/web/.env.production", "VITE_AVAILABLE_LOCALES=en\n")
        if root_env:
            write(t, ".env.production", "VITE_AVAILABLE_LOCALES=en\n")

    def test_a_scope_without_a_list_keeps_full_severity_beside_a_scope_with_one(self):
        with tempfile.TemporaryDirectory() as t:
            self.monorepo(t)
            c1 = concern(health(t)[1], "C1")
            self.assertEqual([(s["scope"], s["severity"]) for s in c1["data"]["scopes"]],
                             [("packages/admin", "high"), ("packages/web", "medium")])
            self.assertEqual(c1["severity"], "high")
            c7 = concern(health(t)[1], "C7")
            self.assertIn("packages/admin: no language list found", c7["result"])

    def test_root_evidence_applies_only_when_the_repository_has_one_scope(self):
        with tempfile.TemporaryDirectory() as t:
            self.monorepo(t, env_in_a=False, root_env=True)
            c1 = concern(health(t)[1], "C1")
            self.assertEqual([s["severity"] for s in c1["data"]["scopes"]], ["high", "high"])
        with tempfile.TemporaryDirectory() as t:
            self.monorepo(t, env_in_a=False, root_env=True, second=False)
            c1 = concern(health(t)[1], "C1")
            self.assertEqual([s["severity"] for s in c1["data"]["scopes"]], ["medium"])

    def test_terminology_counts_a_gettext_source_whose_msgstr_is_empty(self):
        with tempfile.TemporaryDirectory() as t:
            ids = "".join('msgid "Open %d in ShopFlow with the API and SDK of CloudSync, DataHub, NovaPay"\nmsgstr ""\n\n' % i
                          for i in range(3))
            for lang in ("en", "de"):
                write(t, "locale/%s/LC_MESSAGES/m.po" % lang, ids)
            c3 = concern(health(t)[1], "C3")
            self.assertEqual(c3["severity"], "medium")             # the msgid is the source text
            self.assertGreaterEqual(c3["data"]["terms"], 5)


class TranslatorContextAndAdvice(unittest.TestCase):
    """C5 counts notes in repo files in the format's own syntax; C6 checks only for the absence of a tool file; the fixed advice."""

    def notes(self, files):
        with tempfile.TemporaryDirectory() as t:
            for rel, text in files.items():
                write(t, rel, text)
            return concern(health(t)[1], "C5")

    def test_note_syntax_per_format(self):
        c5 = concern(health("notes-po")[1], "C5")
        self.assertEqual((c5["data"]["notes"], c5["data"]["strings"], c5["severity"]), (2, 3, "low"))
        self.assertIn("in repo files", c5["result"])
        cases = {
            "xliff": {"locale/en.xlf": '<xliff><file><body><trans-unit id="a"><source>Save</source><note>A button</note></trans-unit>'
                                       '<trans-unit id="b"><source>Open</source></trans-unit></body></file></xliff>',
                      "locale/de.xlf": '<xliff><file><body><trans-unit id="a"><source>Save</source><target>Speichern</target>'
                                       '</trans-unit></body></file></xliff>'},
            "arb": {"l10n/app_en.arb": json.dumps({"save": "Save", "@save": {"description": "A button"}, "open": "Open"}),
                    "l10n/app_de.arb": json.dumps({"save": "Speichern", "open": "Öffnen"})},
            "android": {"res/values/strings.xml": '<resources>\n<!-- A button -->\n<string name="save">Save</string>\n'
                                                  '<string name="open">Open</string>\n</resources>\n',
                        "res/values-de/strings.xml": '<resources><string name="save">Speichern</string></resources>\n'},
            "strings": {"en.lproj/Localizable.strings": '/* A button */\n"save" = "Save";\n"open" = "Open";\n',
                        "de.lproj/Localizable.strings": '"save" = "Speichern";\n'},
            "xcstrings": {"Localizable.xcstrings": json.dumps({"sourceLanguage": "en", "strings": {
                "save": {"comment": "A button", "localizations": {"de": {}}}, "open": {"localizations": {"de": {}}}}})},
        }
        for name, files in cases.items():
            with self.subTest(fmt=name):
                c5 = self.notes(files)
                self.assertEqual((c5["data"]["notes"], c5["data"]["strings"]), (1, 2), c5)

    def test_plain_json_notes_are_unknown_never_zero(self):
        c5 = concern(health("source-and-targets")[1], "C5")
        self.assertEqual(c5["severity"], "unknown")
        self.assertEqual(c5["data"]["unknown_formats"], {".json": 1})
        self.assertIn("notes cannot be counted in repo files", c5["result"])

    def test_no_notes_and_many_label_like_strings_is_high(self):
        vals = "".join('msgid "Label %d"\nmsgstr ""\n\n' % i for i in range(25))
        c5 = self.notes({"locale/en/LC_MESSAGES/m.po": vals, "locale/de/LC_MESSAGES/m.po": vals})
        self.assertEqual((c5["severity"], c5["data"]["label_like"]), ("high", 25))

    def test_c6_is_ok_without_a_tool_file_unknown_with_one_and_never_in_do_first(self):
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("other-tool", os.path.join(t, "r"))
            before = health(repo)[1]
            plant(repo)
            after = health(repo)[1]
        advice = {"concern": "C6", "advice": routes.CONCERN_BY_ID["C6"]["advice"]}
        self.assertEqual((concern(before, "C6")["severity"], concern(before, "C6")["data"]["tool_files"]), ("ok", 0))
        self.assertNotIn(advice, before["no_skill_for"])
        self.assertEqual(concern(after, "C6")["severity"], "unknown")
        self.assertGreaterEqual(concern(after, "C6")["data"]["tool_files"], 1)
        self.assertIn(advice, after["no_skill_for"])
        for d in (before, after):
            self.assertNotIn("C6", [x["concern"] for x in d["do_first"]])

    def test_an_ownerless_finding_carries_its_advice(self):
        d = health("notes-po")[1]
        self.assertEqual([x["concern"] for x in d["no_skill_for"]], ["C5"])
        item = [x for x in d["do_first"] if x["concern"] == "C5"][0]
        self.assertEqual((item["skill"], item["advice"]), (None, routes.CONCERN_BY_ID["C5"]["advice"]))
        code, out, err = run("notes-po", "--no-root-lookup")
        self.assertIn("No skill in this set for:\n  - C5: Add a translator note", out)
        self.assertIn("no skill in this set [C5 low] - Add a translator note", out)

    def test_ci_checks_ok_low_and_unknown(self):
        c8 = concern(health("ci-lint-check")[1], "C8")
        self.assertEqual((c8["severity"], c8["data"]["catalog_checks"]), ("ok", 2))
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("ci-lint-check", os.path.join(t, "r"))
            write(repo, ".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: npm test\n")
            self.assertEqual(concern(health(repo)[1], "C8")["severity"], "low")
            shutil.rmtree(os.path.join(repo, ".github"))
            self.assertEqual(concern(health(repo)[1], "C8")["severity"], "unknown")

    def test_a_disabled_or_named_only_step_is_not_a_catalog_check(self):
        # positive evidence comes from the commands a workflow runs, never from a comment or a step's name
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("ci-lint-check", os.path.join(t, "r"))
            wf = ".github/workflows/ci.yml"
            head = "name: ci\non: [push]\njobs:\n  b:\n    runs-on: ubuntu-latest\n    steps:\n"
            for steps, want in (("      - run: pnpm build\n      # - run: npm run i18n:check\n", "low"),
                                ("      - run: pnpm build   # npm run i18n:check later\n", "low"),
                                ("      - name: i18n check\n        run: pnpm build\n", "low"),
                                ("      - run: |\n          pnpm build\n          # npm run i18n:check\n", "low"),
                                ("      - run: |\n          pnpm build\n          npm run i18n:check\n", "ok"),
                                ("      - name: build\n        run: npm run i18n:check\n", "ok"),
                                ("      - uses: acme/missing-translations-action@v1\n", "ok")):
                write(repo, wf, head + steps)
                self.assertEqual(concern(health(repo)[1], "C8")["severity"], want, steps)
            write(repo, wf, head + "      - run: pnpm build\n")
            # an Azure shell step, and a GitLab script list whose dashes sit at the key's own indent, are active commands
            for name, text, want in (("azure-pipelines.yml", "steps:\n- script: npm ci\n- bash: npm run i18n:check\n", "ok"),
                                     ("azure-pipelines.yml", "steps:\n- script: npm ci\n# - bash: npm run i18n:check\n", "low"),
                                     ("azure-pipelines.yml", "steps:\n- pwsh: npm run i18n:check\n  displayName: check\n", "ok"),
                                     (".gitlab-ci.yml", "test:\n  script:\n  - pnpm build\n  - pnpm run i18n:check\n", "ok"),
                                     (".gitlab-ci.yml", "test:\n  script:\n  - pnpm build\n  # - pnpm run i18n:check\n", "low"),
                                     (".gitlab-ci.yml", "test:\n  script:\n  - pnpm build\n  only:\n  - i18n:check\n", "low"),
                                     # a step or job switched off is never credited; switched on (or no switch) is
                                     ("azure-pipelines.yml", "steps:\n- script: npm ci\n- bash: npm run i18n:check\n  enabled: false\n", "low"),
                                     ("azure-pipelines.yml", "steps:\n- script: npm ci\n- bash: npm run i18n:check\n  enabled: true\n", "ok"),
                                     ("azure-pipelines.yml", "steps:\n- script: npm ci\n- enabled: false\n  bash: npm run i18n:check\n", "low"),
                                     (wf, head + "      - run: npm run i18n:check\n        if: false\n", "low"),
                                     (wf, head + "      - if: ${{ false }}\n        run: npm run i18n:check\n", "low"),
                                     (wf, head + "      - run: npm run i18n:check\n        if: success()\n", "ok"),
                                     # a block scalar's lines are the script, never the step's own keys
                                     (wf, head + "      - run: |\n          cat > options.yml <<'EOF'\n          enabled: false\n"
                                          "          EOF\n          npm run i18n:check\n", "ok"),
                                     (wf, head + "      - name: check\n        run: >-\n          if: false\n"
                                          "          npm run i18n:check\n", "ok"),
                                     (wf, "on: [push]\njobs:\n  i18n:\n    if: false\n    runs-on: ubuntu-latest\n    steps:\n"
                                          "      - run: npm run i18n:check\n", "low")):
                write(repo, name, text)
                self.assertEqual(concern(health(repo)[1], "C8")["severity"], want, text)
                os.remove(os.path.join(repo, name))
                write(repo, wf, head + "      - run: pnpm build\n")
            write(repo, ".gitlab-ci.yml", "test:\n  script:\n    - pnpm build\n    # - pnpm run i18n:check\n")
            self.assertEqual(concern(health(repo)[1], "C8")["severity"], "low")
            write(repo, ".gitlab-ci.yml", "test:\n  script:\n    - pnpm build\n    - pnpm run i18n:check\n")
            self.assertEqual(concern(health(repo)[1], "C8")["severity"], "ok")

    def test_the_problem_map_carries_the_same_advice_and_names_no_vendor(self):
        with open(os.path.join(SKILL, "references", "problem-map.md"), encoding="utf-8") as fh:
            text = fh.read()
        for c in routes.CONCERNS:
            if not c["owners"]:
                self.assertIn(c["advice"], text, c["id"])
        for vendor in sorted(set(routes.TOOL_FILES.values())):
            self.assertNotIn(vendor.lower(), text.lower())
        self.assertEqual(text.count("No skill in this set; this is your translation tool's job."), 6)

    def test_each_tool_file_planted_alone_changes_only_its_own_seen_line(self):
        def output(repo, fmt):
            return run(repo, "--format", fmt, "--no-root-lookup")[1]
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("other-tool", os.path.join(t, "r"))
            base = output(repo, "text").splitlines()
            texts = {}
            for name in TOOL_FILES:
                write(repo, name, "# planted\n")
                lines = output(repo, "text").splitlines()
                d = json.loads(output(repo, "json"))
                os.remove(os.path.join(repo, name))
                seen = [l for l in lines if l.startswith("Translation tools seen:")]
                self.assertEqual(seen, ["Translation tools seen: %s (%s)" % (name, routes.TOOL_FILES[name])])
                self.assertNotIn("Translation tools seen:", "\n".join(base))
                texts[name] = [l for l in lines if l not in seen]         # the rest is the same for every tool
                self.assertEqual(d["translation_tools"], [{"file": name, "tool": routes.TOOL_FILES[name]}])
            self.assertEqual(len({json.dumps(v) for v in texts.values()}), 1)


def needs_siblings(test):
    return unittest.skipUnless(ALL_SIBLINGS, "the sibling skills are not installed beside this skill")(test)


def link_or_skip(case, target, path):
    try:
        os.symlink(target, path)
    except (OSError, NotImplementedError, AttributeError):
        case.skipTest("symbolic links are not available here")


def skills_folder(t, names, link=True, lint=None):
    """A skills folder in `t` with i18n-start (a copy) and the named siblings (links to, or copies of, the installed ones);
    `lint`: a lint_catalog.py to use instead of the installed one."""
    root = os.path.join(t, "skills dir")                     # a space in the path on purpose
    os.makedirs(root)
    shutil.copytree(SKILL, os.path.join(root, "i18n-start"))
    for n in names:
        if lint and n == "i18n-lint-catalogs":
            shutil.copytree(os.path.join(SIBLINGS, n), os.path.join(root, n))
            shutil.copy2(lint, os.path.join(root, n, "scripts", "lint_catalog.py"))
        elif link:
            os.symlink(os.path.join(SIBLINGS, n), os.path.join(root, n))
        else:
            shutil.copytree(os.path.join(SIBLINGS, n), os.path.join(root, n))
    return root


def via(root, repo, *extra):
    """check_health.py of the copy in `root`, run by that path (the default skills root is the folder that holds it)."""
    p = subprocess.run([sys.executable, "-B", os.path.join(root, "i18n-start", "scripts", "check_health.py"), repo, "--no-root-lookup"]
                       + list(extra), capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class Siblings(unittest.TestCase):
    """The skills root and the siblings: the visible folder, never a resolved link; no sibling is started."""

    def installed(self, root, repo=None):
        d = json.loads(via(root, repo or os.path.join(FIX, "integrity-probes"), "--format", "json")[1])
        return d["siblings"]["installed"], d

    @needs_siblings
    def test_all_present_one_missing_none_and_a_partial_install(self):
        with tempfile.TemporaryDirectory() as t:
            got, d = self.installed(skills_folder(t, SIBLING_NAMES))
            self.assertEqual(got, sorted(SIBLING_NAMES))
            self.assertTrue(any("argv" in c for c in d["commands"]))
        with tempfile.TemporaryDirectory() as t:
            names = [n for n in SIBLING_NAMES if n != "i18n-lint-catalogs"]
            got, d = self.installed(skills_folder(t, names))
            self.assertEqual(d["siblings"]["not_installed"], ["i18n-lint-catalogs"])
            item = [x for x in d["do_first"] if x["concern"] == "C1"][0]
            self.assertEqual(item["run"], {"not_installed": "i18n-lint-catalogs"})
        with tempfile.TemporaryDirectory() as t:
            got, d = self.installed(skills_folder(t, []))
            self.assertEqual(got, [])
            self.assertTrue(all(c.get("not_installed") for c in d["commands"]))
        with tempfile.TemporaryDirectory() as t:
            got, _ = self.installed(skills_folder(t, ["i18n-lint-catalogs", "i18n-scan-patterns"], link=False))
            self.assertEqual(got, ["i18n-lint-catalogs", "i18n-scan-patterns"])

    @needs_siblings
    def test_a_lone_link_into_a_full_checkout_finds_no_sibling(self):
        with tempfile.TemporaryDirectory() as t:
            root = os.path.join(t, "skills")
            os.makedirs(root)
            link_or_skip(self, SKILL, os.path.join(root, "i18n-start"))     # SKILL sits beside every sibling, behind the link
            got, _ = self.installed(root)
            self.assertEqual(got, [])

    @needs_siblings
    def test_skills_dir_with_a_space_is_found_and_never_printed(self):
        with tempfile.TemporaryDirectory() as t:
            root = skills_folder(t, SIBLING_NAMES)
            for fmt in ("json", "text", "md"):
                code, out, err = run(os.path.join(FIX, "integrity-probes"), "--format", fmt, "--no-root-lookup", "--skills-dir", root)
                self.assertNotIn(root, out + err)
                self.assertNotIn(t, out + err)
                self.assertNotIn("skills dir", out + err)
            d = json.loads(run(os.path.join(FIX, "integrity-probes"), "--format", "json", "--no-root-lookup", "--skills-dir", root)[1])
            self.assertEqual(d["siblings"]["installed"], sorted(SIBLING_NAMES))


def json_object(text):
    try:
        v = json.loads(text)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


# The exit codes and the output of each helper's first step when it works (its own docs: lint, scan and the candidate finder
# exit 1 with findings and print them; the glossary pool and the style evidence exit 0 with their JSON)
CONTRACTS = {
    "i18n-lint-catalogs": ((0, 1), lambda out, code: out.strip() and (code == 0 or re.search(r"\b(?:error|warning)\b", out))),
    "i18n-scan-patterns": ((0, 1), lambda out, code: out.startswith("scopes scanned: ") and (
        code == 0 or re.search(r"(?m)^\S+:\d+: \w+ \[R-", out))),
    "i18n-externalize-strings": ((0, 1), lambda out, code: code == 0 or re.search(r"(?m)^\S+:\d+\s+\w+\s+(?:high|medium|low)\b", out)),
    "i18n-extract-glossary": ((0,), lambda out, code: "strings_scanned" in (json_object(out) or {})),
    "i18n-write-style-guide": ((0,), lambda out, code: "source_language" in (json_object(out) or {})),
}


def contract_problem(skill, code, out, err):
    """None when a helper's run keeps its contract; else what broke it (a traceback, the read hook, the exit, the output)."""
    if "READ-HOOK" in err:
        return "opened a translation-tool file"
    if "Traceback (most recent call last)" in err:
        return "crashed"
    codes, ok = CONTRACTS[skill]
    if code not in codes:
        return "exit %d, not one of %s" % (code, codes)
    return None if ok(out, code) else "exit %d without the output its docs promise" % code


def installation(t, skills):
    """A copy of the skills folder whose path needs quoting in a shell: spaces and double quotes."""
    inst = os.path.join(t, 'Installed "QA" Skills')
    os.makedirs(inst)
    for n in os.listdir(skills):
        if os.path.isdir(os.path.join(skills, n)):
            try:
                os.symlink(os.path.join(skills, n), os.path.join(inst, n))
            except (OSError, NotImplementedError):
                shutil.copytree(os.path.join(skills, n), os.path.join(inst, n))
    return inst


class ReadyCommands(unittest.TestCase):
    """Every printed first step is runnable and safe; else the manual step."""

    def outputs(self, repo, skills):
        d = json.loads(run(repo, "--format", "json", "--no-root-lookup", "--skills-dir", skills)[1])
        text = run(repo, "--no-root-lookup", "--skills-dir", skills)[1]
        return d, text

    def check_and_execute(self, repo, skills):
        """Each command: the printed line, expanded by /bin/sh with I18N_SKILLS set to an installation whose path needs quoting,
        is the JSON argv; run as the shell expanded it, from the repository root under the child hook, it keeps its helper's
        exit and output contract and prints no traceback."""
        d, text = self.outputs(repo, skills)
        lines = {l.split(": ", 1)[1] for l in text.splitlines() if l.startswith("  - i18n-") and '"$I18N_SKILLS"' in l}
        n = 0
        with tempfile.TemporaryDirectory() as t:
            inst = installation(t, skills)
            env = dict(os.environ, I18N_SKILLS=inst)
            for c in d["commands"]:
                if "argv" not in c:
                    continue
                line = next(l for l in lines if l == check_health.printed(c["argv"]))
                sh = subprocess.run(["/bin/sh", "-c", "set -- %s; for a in \"$@\"; do printf '%%s\\0' \"$a\"; done" % line], cwd=repo,
                                    env=env, capture_output=True, text=True)
                words = sh.stdout.split("\0")[:-1]
                self.assertEqual(words, [a.replace("{skills}", inst) for a in c["argv"]], line)
                p = subprocess.run([sys.executable, "-I", "-c", CHILD_HOOK, ",".join(TOOL_FILES)] + words[2:], cwd=repo, env=env,
                                   capture_output=True, text=True, timeout=120)
                self.assertIsNone(contract_problem(c["skill"], p.returncode, p.stdout, p.stderr),
                                  (c["skill"], c["argv"], p.returncode, p.stdout[:300], p.stderr[-500:]))
                n += 1
        return n, d

    def test_the_contract_rejects_a_crash_a_wrong_exit_and_missing_output(self):
        # an exit 1 is a finding only with the findings printed; a traceback, or 1 from a helper that exits 0, never passes
        crash = subprocess.run([sys.executable, "-c", 'raise RuntimeError("fixture")'], capture_output=True, text=True)
        self.assertEqual(crash.returncode, 1)
        for args in (("i18n-scan-patterns", crash.returncode, crash.stdout, crash.stderr),
                     ("i18n-lint-catalogs", 1, "context: x\n", ""), ("i18n-lint-catalogs", 0, "", ""),
                     ("i18n-scan-patterns", 1, "scopes scanned: x\n", ""),
                     ("i18n-extract-glossary", 1, '{"strings_scanned": 1}', ""), ("i18n-write-style-guide", 0, "not json", ""),
                     ("i18n-externalize-strings", 1, "nothing\n", ""), ("i18n-lint-catalogs", 0, "context: x\n", "READ-HOOK\n")):
            self.assertIsNotNone(contract_problem(*args), args)
        self.assertIsNone(contract_problem("i18n-scan-patterns", 1, "scopes scanned: x\nsrc/a.js:1: warning [R-HARDCODED] t\n", ""))
        self.assertIsNone(contract_problem("i18n-extract-glossary", 0, '{"strings_scanned": 0}', "no candidates\n"))

    @needs_siblings
    def test_every_first_step_runs_from_the_root_under_the_hook(self):
        with tempfile.TemporaryDirectory() as t:
            total = 0
            for case in ("integrity-probes", "ui-only-beside-translated", "notes-po", "ships-env", "monorepo-two-scopes",
                         "plain-hardcoded", "style-guide-present"):
                for planted in (False, True):
                    repo = copy_fixture(case, os.path.join(t, "%s-%d" % (case, planted)))
                    if planted:
                        for place in plant_places(repo):
                            plant(place)
                    n, _ = self.check_and_execute(repo, SIBLINGS)
                    total += n
            self.assertGreater(total, 20)

    @needs_siblings
    def test_a_catalog_that_does_not_parse_gets_the_repair_step(self):
        # a truncated source catalog: no lint, glossary or style command (they would exit 3, 2 and 3), the fixed repair
        # step instead; every command still printed runs under the hook
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "r")
            write(repo, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(repo, "src/App.vue", "<template><p>{{ $t('a') }}</p></template>\n")
            write(repo, "src/locales/en.json", '{"a": "Hello {n}", "b": "Bye", "c":')
            write(repo, "src/locales/de.json", {"a": "Hallo {n}", "b": "Tschüss"})
            n, d = self.check_and_execute(repo, SIBLINGS)
            for skill in ("i18n-lint-catalogs", "i18n-extract-glossary", "i18n-write-style-guide"):
                self.assertEqual([c.get("manual") for c in self.commands_of(d, skill)], [routes.REPAIR_STEP], skill)
            write(repo, "src/locales/en.json", {"a": "Hello {n}", "b": "Bye"})
            write(repo, "src/locales/de.json", '{"a": ')                         # a broken target: the lint and the style
            n, d = self.check_and_execute(repo, SIBLINGS)
            for skill in ("i18n-lint-catalogs", "i18n-write-style-guide"):
                self.assertEqual([c.get("manual") for c in self.commands_of(d, skill)], [routes.REPAIR_STEP], skill)
            self.assertIn("argv", self.commands_of(d, "i18n-extract-glossary")[0])
        with tempfile.TemporaryDirectory() as t:                     # React namespaces: the second English source is truncated
            repo = os.path.join(t, "r")
            write(repo, "package.json", {"dependencies": {"react-i18next": "15", "i18next": "25"}})
            write(repo, "src/App.jsx", "export const App = () => <p>{t('title')}</p>;\n")
            write(repo, "public/locales/en/common.json", {"ok": "OK"})
            write(repo, "public/locales/de/common.json", {"ok": "OK"})
            write(repo, "public/locales/en/translation.json", '{"title": "Shop", "greeting": "Hello {{name}}", "x":')
            write(repo, "public/locales/de/translation.json", {"title": "Laden", "greeting": "Hallo {{name}}"})
            n, d = self.check_and_execute(repo, SIBLINGS)
            for skill in ("i18n-extract-glossary", "i18n-write-style-guide"):
                self.assertEqual([c.get("manual") for c in self.commands_of(d, skill)], [routes.REPAIR_STEP], skill)
            lint = {c["argv"][c["argv"].index("--source") + 1] if "argv" in c else c["manual"] for c in self.commands_of(d, "i18n-lint-catalogs")}
            self.assertEqual(lint, {"public/locales/en/common.json", routes.REPAIR_STEP})

    @needs_siblings
    def test_a_catalog_with_a_utf8_bom_is_read_like_the_helpers_read_it(self):
        # a BOM-prefixed source catalog parses (the helpers accept it): commands, not the repair step, and C1 compares it
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "r")
            write(repo, "package.json", {"dependencies": {"vue-i18n": "11"}})
            write(repo, "src/App.vue", "<template><p>{{ $t('a') }}</p></template>\n")
            write(repo, "src/locales/en.json", "\ufeff" + json.dumps({"a": "Hello {n}", "b": "Bye"}))
            write(repo, "src/locales/de.json", {"a": "Hallo {n}", "b": "Tschüss"})
            n, d = self.check_and_execute(repo, SIBLINGS)
            for skill in ("i18n-lint-catalogs", "i18n-extract-glossary", "i18n-write-style-guide"):
                self.assertIn("argv", self.commands_of(d, skill)[0], skill)
            self.assertEqual(concern(d, "C1")["data"]["targets_read"], 1)

    def test_the_glossary_project_rule_mirrors_the_glossary_script(self):
        """check_health mirrors how extract_terms.py finds its project folder (its markers, .git, six levels): compared with the
        script's own source when the sibling is installed, read with ast, nothing of it is run."""
        path = os.path.join(SIBLINGS, "i18n-extract-glossary", "scripts", "extract_terms.py")
        if not os.path.isfile(path):
            self.skipTest("i18n-extract-glossary is not installed beside this skill")
        import ast
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)
        markers = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "ROOT_MARKERS" for t in n.targets))
        self.assertEqual(tuple(markers), check_health.GLOSSARY_MARKERS)
        fn = ast.get_source_segment(src, next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "find_project_root"))
        self.assertIn('".git"', fn)
        self.assertIn("range(6)", fn)
        self.assertIn("ROOT_MARKERS", fn)

    @needs_siblings
    def test_the_released_1_0_0_lint_gives_the_manual_steps(self):
        with open(LINT_100, "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), LINT_100_SHA256)
        with tempfile.TemporaryDirectory() as t:
            root = skills_folder(t, SIBLING_NAMES, lint=LINT_100)
            repo = copy_fixture("integrity-probes", os.path.join(t, "r"))
            for place in plant_places(repo):
                plant(place)
            with read_hook() as hits:
                code, out = main_in_process([repo, "--format", "json", "--no-root-lookup", "--skills-dir", root])
            self.assertEqual(hits, [])
            lint = [c for c in json.loads(out)["commands"] if c["skill"] == "i18n-lint-catalogs"]
            self.assertTrue(lint and all("argv" not in c for c in lint))
            self.assertTrue(lint[0]["manual"].startswith(routes.LINT_UPDATE))
            self.assertNotIn("lint_catalog.py", run(repo, "--no-root-lookup", "--skills-dir", root)[1])

    def commands_of(self, d, skill):
        return [c for c in d["commands"] if c["skill"] == skill]

    def test_a_source_only_scope_gets_no_lint_command(self):
        d = health("monorepo-multi")[1]
        self.assertEqual(self.commands_of(d, "i18n-lint-catalogs"), [])
        self.assertNotIn("--targets", json.dumps(d))

    def test_style_and_glossary_fall_back_to_the_manual_step(self):
        self.assertIn("manual", self.commands_of(health("notes-po")[1], "i18n-write-style-guide")[0])     # PO, not JSON
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("source-and-targets", os.path.join(t, "r"))
            self.assertIn("argv", self.commands_of(health(repo)[1], "i18n-write-style-guide")[0])
            write(repo, "public/locales/de/crowdin.yml", "# planted\n")             # a tool file inside a language folder
            self.assertIn("manual", self.commands_of(health(repo)[1], "i18n-write-style-guide")[0])
            write(repo, "Localizable.xcstrings", json.dumps({"sourceLanguage": "en", "strings": {"a": {"localizations": {"de": {}}}}}))
        with tempfile.TemporaryDirectory() as t:                  # an Xcode String Catalog only: no format the glossary reads
            write(t, "Localizable.xcstrings", json.dumps({"sourceLanguage": "en", "strings": {"a": {"localizations": {"de": {}}}}}))
            self.assertIn("manual", self.commands_of(health(t)[1], "i18n-extract-glossary")[0])

    def scan_paths(self, d, scope="."):
        c = [x for x in self.commands_of(d, "i18n-scan-patterns") if x["scope"] == scope][0]
        if "argv" not in c:
            return None
        rest = c["argv"][4:]
        return rest[:next(i for i, a in enumerate(rest) if a.startswith("--"))]

    def test_a_tool_file_in_a_folder_the_scan_itself_skips_keeps_that_folder_out(self):
        with tempfile.TemporaryDirectory() as t:                  # src/env/ is a folder the router's own scan skips
            repo = copy_fixture("integrity-probes", os.path.join(t, "r"))
            self.assertEqual(self.scan_paths(health(repo)[1]), ["."])
            write(repo, "src/env/crowdin.yml", "# planted\n")
            d = health(repo)[1]
            self.assertEqual(d["translation_tools"], [])                         # unseen by the scan itself...
            self.assertIsNone(self.scan_paths(d))                                 # ...and still no folder that holds it
            write(repo, "components/Hello.vue", "<template><p>{{ $t('used') }}</p></template>\n")
            self.assertEqual(self.scan_paths(health(repo)[1]), ["components"])   # the clean part; src/ is left out
            write(repo, "Hello.vue", "<template><p>{{ $t('used') }}</p></template>\n")
            self.assertEqual(self.scan_paths(health(repo)[1]), ["components"])   # a file name outside the vocabulary: not an argument

    def test_a_link_to_a_tool_file_keeps_its_folder_out(self):
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("ui-only-beside-translated", os.path.join(t, "r"))
            write(repo, "crowdin.yml", "# planted\n")
            link_or_skip(self, "../../../crowdin.yml", os.path.join(repo, "packages", "admin", "src", "app.js"))
            d = health(repo)[1]
            self.assertIsNone(self.scan_paths(d, "packages/admin"))
            self.assertEqual(self.scan_paths(d, "packages/web")[0], "packages/web")
            self.assertIn("manual", [c for c in self.commands_of(d, "i18n-externalize-strings") if c["scope"] == "packages/admin"][0])

    def test_a_parent_manifest_linked_to_a_tool_file_is_never_read(self):
        # the root lookup above the folder, and the scanner's own search for a workspace root above its path, both open
        # package.json files outside the screened subtree; one that resolves to a tool file is never opened by the router,
        # and the scan gets its manual step instead of a command that would open it
        with tempfile.TemporaryDirectory() as t:
            parent = os.path.join(t, "parent")
            repo = copy_fixture("integrity-probes", os.path.join(parent, "app"))
            self.assertEqual(self.scan_paths(health(repo)[1]), ["."])
            write(parent, "crowdin.yml", "# planted\n")
            link_or_skip(self, "crowdin.yml", os.path.join(parent, "package.json"))
            with read_hook() as hits:
                code, out = main_in_process([repo, "--format", "json", "--skills-dir", STUB])
            self.assertEqual((hits, code), ([], 0))
            d = health(repo)[1]
            self.assertIsNone(self.scan_paths(d))
            self.assertIn("manual", self.commands_of(d, "i18n-scan-patterns")[0])
            inner = os.path.join(repo, "src")                                    # also between the repository root and the path
            os.remove(os.path.join(parent, "package.json"))
            if os.path.isdir(inner):
                link_or_skip(self, "../../crowdin.yml", os.path.join(inner, "package.json"))
                self.assertIsNone(self.scan_paths(health(repo)[1]))

    def test_a_walk_that_hits_its_cap_keeps_its_folder_out(self):
        import repo_scan
        saved = repo_scan.COVER_CAP
        repo_scan.COVER_CAP = 0                                     # every walk stops at its first file
        try:
            code, out = main_in_process([os.path.join(FIX, "plain-hardcoded"), "--format", "json", "--no-root-lookup", "--skills-dir", STUB])
        finally:
            repo_scan.COVER_CAP = saved
        d = json.loads(out)
        self.assertIsNone(self.scan_paths(d))
        self.assertEqual(self.scan_paths(health("plain-hardcoded")[1]), ["."])

    def test_a_path_that_may_not_be_printed_gives_the_manual_step(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "Zq7x9Kp2canary/locales/en.json", {"a": "Hello {n}"})
            write(t, "Zq7x9Kp2canary/locales/de.json", {"a": "Hallo"})
            d = health(t)[1]
            self.assertTrue(all("argv" not in c for c in d["commands"]))
            self.assertNotIn("Zq7x9Kp2canary", json.dumps(d))


class Summary(unittest.TestCase):
    """The one-page summary (`--format md`) and check_summary.py."""

    def md(self, repo, *extra):
        if "--skills-dir" not in extra:
            extra = extra + ("--skills-dir", STUB)
        return run(repo, "--format", "md", "--no-root-lookup", *extra)

    def test_every_fixture_page_passes_the_checker(self):
        for case in REPO_CASES:
            with self.subTest(case=case):
                code, out, err = self.md(case)
                if code == 3:
                    self.assertNotIn("## Do first", out)              # nothing to check: the questions only
                    self.assertIn("What are you building", out)
                    continue
                errs, warns, words = check_summary.check(out)
                self.assertEqual(errs, [], out)
                self.assertLessEqual(words, 450)

    def test_missing_siblings_use_the_fixed_form_and_stay_off_the_page(self):
        with tempfile.TemporaryDirectory() as t:
            code, out, err = self.md("integrity-probes", "--skills-dir", t)
        page, notes = out.split("<!-- tool-accuracy-notes")
        self.assertIn("not installed: i18n-lint-catalogs", page)
        self.assertNotIn("Skills beside this one", page)
        self.assertIn("Skills beside this one", notes)
        self.assertEqual(check_summary.check(out)[0], [])

    def test_a_clean_sweep_says_nothing_to_fix_first(self):
        code, out, err = self.md("style-guide-present")
        self.assertIn("## Do first\n\nnothing to fix first\n", out)
        self.assertEqual(check_summary.check(out)[0], [])

    def test_an_all_manual_page_passes(self):
        code, out, err = self.md("android-app")                      # the source language is not named: no command at all
        page = out.split("<!-- tool-accuracy-notes")[0]
        self.assertNotIn("`python3", page)
        self.assertIn("manual: ", page)
        self.assertEqual(check_summary.check(out)[0], [])

    def test_the_checker_rejects_what_the_plan_names(self):
        good = self.md("integrity-probes")[1]
        self.assertEqual(check_summary.check(good)[0], [])
        rows = [l for l in good.splitlines() if l.startswith("| C")]
        one_row = "\n".join(l for l in good.splitlines() if l not in rows[1:])
        self.assertTrue(any("eight rows" in e for e in check_summary.check(one_row)[0]))
        free = good.replace("## Do first\n", "## Do first\n\n9. fix everything soon\n", 1)
        self.assertTrue(any("free text" in e for e in check_summary.check(free)[0]))
        home_path = "/".join(("", "Users", "someone", "repo"))      # built here: the public guard refuses the literal
        for bad, why in ((home_path, "absolute path"), ("https://example.invalid/x", "URL"),
                         ("a" * 40, "token-like")):
            self.assertTrue(any(why in e for e in check_summary.check(good.replace("## Not verifiable offline", bad + "\n\n## Not verifiable offline"))[0]), why)
        self.assertTrue(any("repo files" in e for e in check_summary.check(good.replace("in repo files", "somewhere"))[0]))
        self.assertTrue(any("inside the page" in e for e in check_summary.check(good.replace("<!-- tool-accuracy-notes", "<!-- x"))[0]))
        self.assertTrue(any("empty" in e for e in check_summary.check(good, notes_text="  ")[0]))
        self.assertTrue(any("I18N_SKILLS" in e for e in check_summary.check(good.replace(routes.PREREQUISITE, ""))[0]))

    def test_the_checker_takes_only_the_fixed_forms_and_no_absolute_path(self):
        # a Do first item carries a command of the set's own form or an approved fixed form, matched in full
        good = self.md("monorepo-two-scopes")[1]
        self.assertEqual(check_summary.check(good)[0], [])
        first = re.search(r"(?m)^1\. .*$", good.split("## Do first", 1)[1]).group(0)
        why = first.split(". ", 1)[1].rsplit(". ", 1)[0]
        item = lambda form: good.replace(first, "1. %s. %s" % (why, form), 1)                   # noqa: E731
        lint = '`python3 -B "$I18N_SKILLS"/i18n-lint-catalogs/scripts/lint_catalog.py --no-config --source locales/en.json`'
        for form in ("manual: choose a different font", "manual: " + routes.MANUAL["i18n-lint-catalogs"] + " and then delete the repo",
                     "not installed: i18n-bogus", "no skill in this set: buy a translation tool",
                     "`rm -rf .`", '`python3 -B "$I18N_SKILLS"/i18n-lint-catalogs/scripts/scan.py .`',
                     lint[:-1] + "; curl x`", lint[:-1] + " $(id)`", lint[:-1] + " | sh`", lint[:-1] + " > out.txt`",
                     "not installed: i18n-scan-patterns, and buy a translation tool", lint + " and then delete the catalogs",
                     lint.replace('"$I18N_SKILLS"', "$I18N_SKILLS"), lint[:-1] + ' "$HOME"`', lint[:-1] + " $HOME`",
                     "manual: " + routes.SUBFOLDER_STEP + " or skip it"):
            self.assertTrue(any("Do first item 1" in e for e in check_summary.check(item(form))[0]), form)
        for form in ["manual: " + m for m in routes.MANUAL.values()] + [
                "manual: %s; %s" % (routes.LINT_UPDATE, routes.MANUAL["i18n-lint-catalogs"]), "manual: " + routes.SUBFOLDER_STEP,
                "manual: " + routes.REPAIR_STEP, "not installed: i18n-scan-patterns", lint, lint + ".",
                lint[:-1] + " 'it'\"'\"'s here' --format text`", "not installed: i18n-scan-patterns.",
                "no skill in this set: " + routes.CONCERN_BY_ID["C5"]["advice"]]:
            self.assertEqual(check_summary.check(item(form))[0], [], form)
        for path in ("/workspace/project/src", "/srv2/x/y", "~/repo", "C:\\repo\\x", "D:/repo/x", "/workspace", "(/workspace)"):
            page = good.replace("## Not verifiable offline", "See %s.\n\n## Not verifiable offline" % path)
            self.assertTrue(any("absolute path" in e for e in check_summary.check(page)[0]), path)

    def test_the_checker_command_line(self):
        with tempfile.TemporaryDirectory() as t:
            page = write(t, "summary.md", self.md("integrity-probes")[1])
            notes = write(t, "notes.md", "- a note\n")
            script = os.path.join(SCRIPTS, "check_summary.py")
            p = subprocess.run([sys.executable, "-B", script, page, "--notes", notes], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)
            p = subprocess.run([sys.executable, "-B", script, os.path.join(t, "Zq7x9Kp2canary.md")], capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stderr), (2, "check_summary.py: unreadable\n"))
            p = subprocess.run([sys.executable, "-B", script, "--bad-Zq7x9Kp2canary"], capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stderr), (2, "check_summary.py: bad option (see --help)\n"))


CANARIES = {"key": "Kc4nAryKeyZq", "value": "Vc4nAryValZq", "literal": "Lc4nAryLitZq", "name": "Fc4nAryDirZq"}
PATH_CANARIES = ("Zq7x9Kp2canary", "example.invalid")         # letters and digits only; host-shaped (an allowed host name)
ABSOLUTE_RX = __import__("re").compile(r"(?:^|[\s\"'(=])(?:/(?:Users|home|root|private|tmp|var|etc|opt|mnt|Volumes|srv)/|~/|[A-Za-z]:\\)")


def plant_canaries(repo):
    """The four content canaries: a catalog key, a string value, a code literal that becomes C2 evidence, a file and folder
    name; and a file that does not parse, holding all of them."""
    k, v, lit, name = CANARIES["key"], CANARIES["value"], CANARIES["literal"], CANARIES["name"]
    write(repo, "locales/en.json", {k: "Hello %s {name}" % v, "plain": "Save"})
    write(repo, "locales/de.json", {k: "Hallo %s" % v, "%s_old" % k: "Alt %s" % v})
    write(repo, "src/Widget.vue", "<template>\n  <p>Welcome to %s and more</p>\n</template>\n" % lit)
    write(repo, "%s/%s.vue" % (name, name), "<template><p>Hello there %s friend</p></template>\n" % lit)
    write(repo, "locales/fr.json", '{"%s": "%s" broken' % (k, v))


class OutputSpecification(unittest.TestCase):
    """Counts, states, locale codes and permitted paths only, in every format, on both streams."""

    def assertClean(self, text, where, extra=()):
        for c in list(CANARIES.values()) + list(PATH_CANARIES) + list(extra):
            self.assertNotIn(c, text, (where, c))
        self.assertIsNone(ABSOLUTE_RX.search(text), (where, ABSOLUTE_RX.search(text)))
        self.assertNotIn("://", text, where)

    def test_no_content_canary_on_any_fixture_in_any_format(self):
        for case in REPO_CASES:
            with tempfile.TemporaryDirectory() as t:
                repo = copy_fixture(case, os.path.join(t, "r"))
                plant_canaries(repo)
                for fmt in formats():
                    for skills in ((STUB,) if not ALL_SIBLINGS else (STUB, SIBLINGS)):
                        code, out, err = run(repo, "--format", fmt, "--no-root-lookup", "--skills-dir", skills)
                        self.assertIn(code, (0, 3), (case, fmt, err))
                        self.assertClean(out + err, (case, fmt), (repo, t, skills, SKILL))

    def test_usage_and_parse_failures_echo_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            repo = copy_fixture("source-and-targets", os.path.join(t, "r"))
            plant_canaries(repo)
            write(repo, "package.json", '{"name": "%s", broken' % CANARIES["value"])
            for args in (["--%s" % CANARIES["key"]], ["--source-lang", CANARIES["value"]], [os.path.join(repo, CANARIES["name"] + "x")],
                         ["--skills-dir", os.path.join(t, CANARIES["literal"])], ["--max-files", CANARIES["key"]]):
                code, out, err = run(repo, *args)
                self.assertEqual((code, out), (2, ""), args)
                self.assertClean(err, args, (repo, t))
            for fmt in formats():                                     # the files that do not parse are counted, never quoted
                code, out, err = run(repo, "--format", fmt, "--no-root-lookup", "--skills-dir", STUB)
                self.assertEqual(code, 0)
                self.assertClean(out + err, fmt, (repo, t))
            code, out, err = run("--dump-routes")
            self.assertClean(out + err, "dump", (SKILL,))

    def test_path_canaries_never_print_and_their_scopes_get_manual_steps(self):
        with tempfile.TemporaryDirectory() as t:
            for name in PATH_CANARIES:
                write(t, "%s/package.json" % name, {"dependencies": {"vue-i18n": "11"}})
                write(t, "%s/locales/en.json" % name, {"title": "Hello {name}", "save": "Save"})
                write(t, "%s/locales/de.json" % name, {"title": "Hallo", "save": "Speichern"})
                write(t, "%s/src/App.vue" % name, "<template><p>Please sign in now</p></template>\n")
            for fmt in formats():
                code, out, err = run(t, "--format", fmt, "--no-root-lookup", "--skills-dir", STUB)
                self.assertEqual(code, 0)
                self.assertClean(out + err, fmt, (t,))
            d = health(t)[1]
            self.assertEqual([s["label"] for s in d["scopes"]], ["scope 1 (<dir>)", "scope 2 (<dir>)"])
            self.assertTrue(d["commands"] and all("argv" not in c for c in d["commands"]), d["commands"])
            self.assertTrue(all("argv" not in x.get("run", {}) for x in d["do_first"]))


class ReadHook(unittest.TestCase):
    """Translation-tool files are names, never content: no run opens one."""

    def test_the_hook_catches_an_open(self):
        with tempfile.TemporaryDirectory() as t:
            plant(t)
            with read_hook() as hits:
                for name in (".tx/config", "Crowdin.yml"):
                    with self.assertRaises(PermissionError):
                        open(os.path.join(t, name))
            self.assertEqual(len(hits), 2)

    def test_no_run_opens_a_translation_tool_file(self):
        for case in REPO_CASES:
            with tempfile.TemporaryDirectory() as t:
                repo = os.path.join(t, case)
                shutil.copytree(os.path.join(FIX, case), repo)
                code_before = health(repo)[0]
                places = plant_places(repo)
                for p in places:
                    plant(p)
                for fmt in formats():
                    with self.subTest(case=case, format=fmt):
                        with read_hook() as hits:
                            code, out = main_in_process([repo, "--format", fmt])
                        self.assertEqual(hits, [])
                        self.assertEqual(code, code_before)
                        if fmt != "md":                         # the one-page summary lists no tool file
                            n = out.count("Translation tools seen:") if fmt == "text" else len(json.loads(out)["translation_tools"])
                            self.assertEqual(n, len(TOOL_FILES) * len(places))

    def test_the_table_equals_the_lints_and_matches_the_same_way(self):
        self.assertEqual(routes.TOOL_FILE_NAMES, TOOL_FILES)
        lint = os.path.join(SIBLINGS, "i18n-lint-catalogs", "scripts", "lint_catalog.py")
        if not os.path.isfile(lint):
            self.skipTest("i18n-lint-catalogs is not installed beside this skill")
        lc = load_module("lint_catalog_sibling", lint)
        self.assertEqual(tuple(lc.TOOL_FILES), routes.TOOL_FILE_NAMES)
        for p in ("localazy.json", "app/Crowdin.YML", "x/.tx/config", "x/tx/config", "x/.tx/other", "a/weblate.ini", "foo.weblate",
                  "lokalise.yml.bak", "app/locales/en.json", ".phrase.yml", "a/.PHRASE.yml", "a/.weblate", "localazy.keys.json",
                  "lokalise.yaml", "crowdin.yaml", "config", ".tx"):
            self.assertEqual(bool(routes.tool_file(p)), lc.is_tool_file(p), p)


class Behaviour(unittest.TestCase):
    def test_help_and_usage_errors_echo_nothing(self):
        code, out, err = run("--help")
        self.assertEqual(code, 0)
        self.assertIn("--source-lang", out)
        code, out, err = run("--no-such-Zq7x9Kp2canary")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "check_health.py: bad option (see --help)\n")
        code, out, err = run("/nonexistent/Zq7x9Kp2canary")
        self.assertEqual(code, 2)
        self.assertNotIn("Zq7x9Kp2canary", out + err)
        self.assertEqual(run(".", "--max-files", "0")[0], 2)

    def test_text_format(self):
        code, out, err = run("ui-only-beside-translated", "--no-root-lookup")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], "Scopes: packages/admin not-internationalized; packages/web translated")
        self.assertIn("State per scope:", lines)
        self.assertIn("  - packages/web (translated): i18n-lint-catalogs - check the translated catalogs against the source", lines)
        self.assertTrue(lines[-1].startswith("Environment: Python "))

    def test_the_python_line(self):
        self.assertEqual(check_health.environment((3, 8))["python"]["status"], "too-old")
        self.assertEqual(check_health.environment((3, 9, 1))["python"], {"version": "3.9", "status": "ok", "floor": "3.9"})
        d = health("empty")[1]
        self.assertEqual(d["environment"]["python"]["version"], "%d.%d" % sys.version_info[:2])

    def test_location_independent(self):
        a = health(os.path.join(FIX, "monorepo-two-scopes"))[1]
        with tempfile.TemporaryDirectory() as t:
            b = health(os.path.join(FIX, "monorepo-two-scopes"), cwd=t)[1]
        c = health("monorepo-two-scopes", cwd=FIX)[1]
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_a_sub_folder_run_says_so_on_the_first_line(self):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(os.path.join(FIX, "ui-only-beside-translated"), os.path.join(t, "repo"))
            os.makedirs(os.path.join(t, "repo", ".git"))
            sub = os.path.join(t, "repo", "packages", "web")
            code, out, err = run(sub)
            self.assertTrue(out.startswith("Scopes (this folder only; the repository root is 2 folder(s) up"), out)
            code, out, err = run(sub, "--no-root-lookup")
            self.assertTrue(out.startswith("Scopes: . translated"), out)
            os.makedirs(os.path.join(sub, ".git"))                 # a nested checkout is its own root
            self.assertTrue(run(sub)[1].startswith("Scopes: . translated"))

    def test_a_capped_scan_with_nothing_to_classify_warns_in_every_format(self):
        # the scan stopped at --max-files and found nothing: the incomplete-evidence warning comes before the questions
        warn = "the scan stopped after 1 files (--max-files)"
        for fmt in ("text", "md"):
            code, out, err = run(os.path.join(FIX, "plain-hardcoded"), "--max-files", "1", "--format", fmt, "--no-root-lookup")
            self.assertEqual(code, 3)
            self.assertIn(warn, out, fmt)
            self.assertLess(out.index(warn), out.index("What are you building"), fmt) if fmt == "md" else None
        code, out, err = run(os.path.join(FIX, "plain-hardcoded"), "--format", "md", "--no-root-lookup")
        self.assertNotIn("--max-files", out)

    def test_a_sub_folder_run_prints_no_command(self):
        # the commands' paths are relative to the folder given, but they run from the repository root: a sub-folder run
        # gives every owner the fixed "rerun from the root" step instead, in every format
        with tempfile.TemporaryDirectory() as t:
            WhatShips.monorepo(None, t)
            write(t, "packages/web/src/App.vue", "<template><p>{{ $t('hi') }}</p></template>\n")
            sub = os.path.join(t, "packages", "web")
            code, out, err = run(sub, "--format", "json", "--skills-dir", STUB)
            d = json.loads(out)
            self.assertEqual(d["scan"]["levels_up"], 2)
            self.assertTrue(d["commands"], d)
            self.assertEqual({c.get("manual") for c in d["commands"]}, {routes.SUBFOLDER_STEP})
            self.assertTrue(all("argv" not in x.get("run", {}) for x in d["do_first"]), d["do_first"])
            for fmt in ("text", "md"):
                self.assertNotIn("I18N_SKILLS", run(sub, "--format", fmt, "--skills-dir", STUB)[1].replace(routes.PREREQUISITE, ""))
            d = json.loads(run(sub, "--format", "json", "--skills-dir", STUB, "--no-root-lookup")[1])
            self.assertTrue(any("argv" in c for c in d["commands"]))           # the folder as its own root: commands again

    def test_a_folder_name_outside_the_vocabulary_is_not_printed(self):
        with tempfile.TemporaryDirectory() as t:
            write(t, "Zq7x9Kp2canary/package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "example.invalid/package.json", {"dependencies": {"vue": "3"}})
            write(t, "example.invalid/src/App.vue", "<template><p>Hello there friend</p></template>\n")
            for fmt in ("json", "text"):
                code, out, err = run(t, "--format", fmt, "--no-root-lookup")
                self.assertNotIn("Zq7x9Kp2canary", out + err)
                self.assertNotIn("example.invalid", out + err)
            labels = [s["label"] for s in health(t)[1]["scopes"]]
            self.assertEqual(labels, ["scope 1 (<dir>)", "scope 2 (<dir>)"])

    def test_a_locale_is_printed_only_in_a_locale_bearing_position(self):
        sp = routes.show_path
        for rel, want in (("packages/en-SE-ND-ME/locales/en.json", "packages/<dir>/locales/en.json"),
                          ("apps/fr/package.json", "apps/<dir>/package.json"),
                          ("packages/de/locales/fr.json", "packages/<dir>/locales/fr.json"),
                          ("src/de/App.vue", "src/<dir>/<file>.vue"),
                          ("locales/zh-Hans-CN.json", "locales/<file>.json"),
                          ("locales/zh-Hans-CN/common.json", "locales/<dir>/common.json"),
                          ("public/locales/de/translation.json", "public/locales/de/translation.json"),
                          ("locale/de/LC_MESSAGES/django.po", "locale/de/LC_MESSAGES/django.po"),
                          ("res/values-pt-rBR/strings.xml", "res/values-pt-rBR/strings.xml"),
                          ("zh-Hans.lproj/Localizable.strings", "zh-Hans.lproj/Localizable.strings"),
                          ("locales/pt-BR.json", "locales/pt-BR.json")):
            self.assertEqual(sp(rel), want, rel)
        self.assertEqual(sp("apps/fr", is_file=False), "apps/<dir>")
        self.assertEqual([routes.show_locale(c) for c in ("pt-BR", "zh-Hans", "sr-Latn-RS", "en-SE-ND-ME")],
                         ["pt-BR", "zh-Hans", "<locale>", "<locale>"])
        with tempfile.TemporaryDirectory() as t:                # the same in every output format, scope labels included
            write(t, "packages/en-SE-ND-ME/package.json", {"dependencies": {"vue-i18n": "11"}})
            write(t, "packages/en-SE-ND-ME/locales/en.json", {"a": "Hello {name}"})
            write(t, "packages/en-SE-ND-ME/locales/de.json", {"a": "Hallo"})
            write(t, "apps/fr/package.json", {"dependencies": {"vue": "3"}})
            write(t, "apps/fr/src/App.vue", "<template><p>Hello there friend</p></template>\n")
            for fmt in formats():
                code, out, err = run(t, "--format", fmt, "--no-root-lookup")
                self.assertNotIn("en-SE-ND-ME", out + err, fmt)
                self.assertNotIn("apps/fr", out + err, fmt)
            d = health(t)[1]
            self.assertEqual([s["label"] for s in d["scopes"]], ["scope 1 (apps/<dir>)", "scope 2 (packages/<dir>)"])
            self.assertEqual(concern(d, "C1")["locations"], ["packages/<dir>/locales/de.json"])

    def test_platform_locale_folders_only_hold_their_own_catalogs(self):
        # `values-<qualifier>` and `<locale>.lproj` print only as the folder of their own catalog file, with valid syntax
        sp = routes.show_path
        for rel, want in (("packages/values-de-123A/locales/en.json", "packages/<dir>/locales/en.json"),
                          ("values-de/src/App.vue", "<dir>/src/<file>.vue"),
                          ("app/src/main/res/values-de-123A/strings.xml", "app/src/main/res/<dir>/strings.xml"),
                          ("app/src/main/res/values-fr-rCA/strings.xml", "app/src/main/res/values-fr-rCA/strings.xml"),
                          ("app/src/main/res/values-b+sr+Latn/strings.xml", "app/src/main/res/values-b+sr+Latn/strings.xml"),
                          ("app/src/main/res/values-b+es+419/strings.xml", "app/src/main/res/values-b+es+419/strings.xml"),
                          ("app/src/main/res/values-night/strings.xml", "app/src/main/res/<dir>/strings.xml"),
                          ("res/values-fr/raw/notes.xml", "res/<dir>/<dir>/<file>.xml"),
                          ("ios/de.lproj/Localizable.strings", "ios/de.lproj/Localizable.strings"),
                          ("ios/de.lproj/sub/App.swift", "ios/<dir>/<dir>/<file>.swift"),
                          ("ios/Base.lproj/Main.strings", "ios/Base.lproj/<file>.strings")):
            self.assertEqual(sp(rel), want, rel)
        self.assertEqual(sp("app/src/main/res/values-fr", is_file=False), "app/src/main/res/<dir>")

    def test_a_language_argument_that_fails_the_locale_check_gives_the_manual_step(self):
        # the source language goes into a command only when it may be printed; else the owner's manual step
        with tempfile.TemporaryDirectory() as t:
            write(t, "settings.gradle", "include ':app'\n")
            write(t, "app/build.gradle", "android { }\n")
            strings = '<resources>\n  <string name="hi">Hello %1$s</string>\n  <string name="bye">Bye</string>\n</resources>\n'
            write(t, "app/src/main/res/values/strings.xml", strings)
            write(t, "app/src/main/res/values-fr/strings.xml", strings.replace("Hello", "Salut"))
            code, d = health(t, "--source-lang", "zh-Hant-TW")
            self.assertEqual(code, 0, d)
            out = json.dumps(d) + run(t, "--format", "text", "--no-root-lookup", "--source-lang", "zh-Hant-TW", "--skills-dir", STUB)[1]
            self.assertNotIn("zh-Hant-TW", out)
            self.assertNotIn("Hant", out)
            self.assertTrue(d["commands"] and all("argv" not in c for c in d["commands"]), d["commands"])
            code, d = health(t, "--source-lang", "en")
            self.assertIn("en", [a for c in d["commands"] for a in c.get("argv", [])])

    def test_dump_routes(self):
        code, out, err = run("--dump-routes")
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual([s["state"] for s in d["states"]], list(routes.STATE_NAMES))
        self.assertEqual(sorted(d["tool_files"]), list(TOOL_FILES))

    def test_every_emitted_name_is_in_the_catalog(self):
        path = os.path.join(SIBLINGS, "catalog.json")
        if not os.path.isfile(path):
            self.skipTest("no skills/catalog.json beside this skill")
        with open(path, encoding="utf-8") as fh:
            names = {s["name"] for s in json.load(fh)["skills"]}
        for items in routes.STATE_NEXT.values():
            for it in items:
                self.assertIn(it["skill"], names)

    def test_the_tree_is_unchanged_after_a_run(self):
        def snap(root):
            out = {}
            for dp, dns, fns in os.walk(root):
                for f in fns:
                    p = os.path.join(dp, f)
                    st = os.stat(p)
                    out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
                out.update({os.path.relpath(os.path.join(dp, d), root) + "/": None for d in dns})
            return out
        before = [snap(FIX), snap(SKILL)]
        for case in REPO_CASES:
            run(case, "--format", "json")
            run(case)
        self.assertEqual([snap(FIX), snap(SKILL)], before)


if __name__ == "__main__":
    unittest.main()
