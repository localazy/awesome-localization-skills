"""Tests for check_flags.py, validate_skills.py, sync_shared.py, the bundles of check_manifests.py and the test kit's
fixture_tree.py (stdlib only)."""
import sys
sys.dont_write_bytecode = True
import glob
import importlib.util
import json
import os
import re
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cf = load("check_flags")
vs = load("validate_skills")
ss = load("sync_shared")


class CheckFlagsTests(unittest.TestCase):
    def flags(self, text):
        return [v[2] for v in cf.check_text(text)]

    def test_verified_flags_pass(self):
        self.assertEqual(self.flags("Run `localazy upload -s --project abc`."), [])
        self.assertEqual(self.flags("```\nlocalazy upload --help\n```"), [])

    def test_documented_flags_pass(self):
        self.assertEqual(self.flags('localazy upload -w "$A" -r "$B" --failOnMissingGroups -v 1.2 -p a:b --branch x'), [])
        self.assertEqual(self.flags("localazy download -t v1 -s -k keys.json -c cfg.json"), [])
        self.assertEqual(self.flags("localazy branch analyze --no-fail-on-conflicts"), [])
        self.assertEqual(self.flags("localazy batch translate --lang de --engine deepl"), [])

    def test_invented_flags_still_fail(self):
        self.assertEqual(self.flags("localazy upload --project-id abc"), ["--project-id"])
        self.assertEqual(self.flags("localazy download --dry-run -s"), ["--dry-run"])
        self.assertEqual(self.flags("localazy upload --deprecate project"), ["--deprecate"])

    def test_unknown_flag_fails(self):
        self.assertEqual(self.flags("Run `localazy upload --dry-run`."), ["--dry-run"])
        self.assertEqual(self.flags("localazy download -x"), ["-x"])

    def test_unverified_option_spelling_fails_anywhere(self):
        self.assertEqual(self.flags("Use --force-current to import."), ["--force-current"])
        self.assertEqual(self.flags("Use `--importAsNew`."), ["--importAsNew"])
        self.assertEqual(self.flags("--no-source-changed-langs"), ["--no-source-changed-langs"])

    def test_batch_flags_verified_in_cli_source(self):
        for f in ("--approve", "--source-changed", "--waiting-for-review", "--hidden", "--source-lang", "--phrases"):
            self.assertEqual(self.flags("localazy batch translate --lang de --engine deepl %s" % f), [], f)
        self.assertEqual(self.flags("localazy batch approve --type all:latest --process-approved"), [])
        self.assertEqual(self.flags("localazy batch translate --bogus"), ["--bogus"])

    def test_allow_duplicate_keys_is_a_config_option_not_a_flag(self):
        self.assertEqual(set(self.flags("localazy upload --allow-duplicate-keys")), {"--allow-duplicate-keys"})
        self.assertEqual(self.flags("Set --allowDuplicateKeys to false"), ["--allowDuplicateKeys"])
        self.assertEqual(self.flags('Set `"allowDuplicateKeys": false` in the upload block.'), [])
        self.assertEqual(self.flags("python3 scripts/tool.py --allow-duplicate-keys true"), [])
        # a localazy command is still checked when a script is on the same line
        self.assertEqual(set(self.flags("python3 x.py && localazy upload --allow-duplicate-keys")), {"--allow-duplicate-keys"})

    def test_backend_option_names_without_dashes_are_fine(self):
        self.assertEqual(self.flags("The backend option forceCurrent defaults to false."), [])

    def test_script_flags_outside_cli_context_are_fine(self):
        self.assertEqual(self.flags("python3 scripts/scan.py repo --format json --history 5"), [])

    def test_segment_stops_at_pipe_and_continuation(self):
        self.assertEqual(self.flags("localazy upload -s | grep -v x"), [])
        self.assertEqual(self.flags("localazy upload \\\n  --bogus"), ["--bogus"])

    def test_ignore_marker(self):
        self.assertEqual(self.flags("localazy upload --bogus  <!-- check-flags: ignore -->"), [])

    def test_file_names_with_localazy_prefix_ignored(self):
        self.assertEqual(self.flags("see localazy.json -x and localazy-tools/foo -y"), [])

    def test_repo_is_clean_or_reports(self):
        # only skills/ is scanned; the tests live outside it, in tests/<skill>/
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "skills", "s"))
            os.makedirs(os.path.join(d, "tests", "s"))
            with open(os.path.join(d, "skills", "s", "SKILL.md"), "w") as fh:
                fh.write("localazy upload --nope\n")
            with open(os.path.join(d, "tests", "s", "x.md"), "w") as fh:
                fh.write("localazy upload --nope2\n")
            self.assertEqual(cf.main(["--root", d]), 1)
            os.remove(os.path.join(d, "skills", "s", "SKILL.md"))
            self.assertEqual(cf.main(["--root", d]), 0)


class ValidateTests(unittest.TestCase):
    def make(self, root, name, fm, body="", extra=None):
        d = os.path.join(root, "skills", name)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w") as fh:
            fh.write("---\n%s\n---\n%s\n" % (fm, body))
        for rel, content in (extra or {}).items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(content)
        return d

    def test_valid(self):
        with tempfile.TemporaryDirectory() as r:
            d = self.make(r, "demo-skill", 'name: demo-skill\ndescription: "Does a thing: use for x."',
                          "See `references/a.md` and [s](scripts/x.py).",
                          {"references/a.md": "hi", "scripts/x.py": ""})
            self.assertEqual(vs.validate_skill(d)[0], [])

    def test_name_mismatch(self):
        with tempfile.TemporaryDirectory() as r:
            d = self.make(r, "demo", "name: other\ndescription: ok")
            self.assertTrue(any("does not match" in e for e in vs.validate_skill(d)[0]))

    def test_description_rules(self):
        with tempfile.TemporaryDirectory() as r:
            d = self.make(r, "a", "name: a\ndescription: " + "x" * 1025)
            self.assertTrue(any("1025" in e for e in vs.validate_skill(d)[0]))
        with tempfile.TemporaryDirectory() as r:
            d = self.make(r, "a", "name: a")
            self.assertTrue(any("description" in e for e in vs.validate_skill(d)[0]))

    def test_missing_reference(self):
        with tempfile.TemporaryDirectory() as r:
            d = self.make(r, "a", "name: a\ndescription: ok", "Run scripts/missing.py and see references/gone.md",
                          {"references/b.md": "also see references/nothing.md"})
            errs = vs.validate_skill(d)[0]
            self.assertEqual(len(errs), 3, errs)

    def test_block_scalar_description(self):
        fm, err = vs.parse_frontmatter("---\nname: a\ndescription: >\n  line one\n  line two\n---\nbody")
        self.assertIsNone(err)
        self.assertEqual(fm["description"], "line one line two")

    def test_no_frontmatter(self):
        with tempfile.TemporaryDirectory() as r:
            d = os.path.join(r, "skills", "a")
            os.makedirs(d)
            with open(os.path.join(d, "SKILL.md"), "w") as fh:
                fh.write("# no frontmatter\n")
            self.assertEqual(vs.validate_skill(d)[0], ["no frontmatter"])


class BundleTests(unittest.TestCase):
    """check_manifests.check_bundles: the Claude Code marketplace lists the full plugin plus optional bundles."""
    SKILLS = {"i18n-a", "localazy-b", "localazy-c"}

    def run_check(self, plugins):
        cm = load("check_manifests")
        cm.check_bundles("m.json", plugins, self.SKILLS)
        return cm.errors

    def full(self):
        return {"name": load("check_manifests").NAME, "source": "./"}

    def bundle(self, name, skills, **kw):
        d = {"name": name, "source": "./", "strict": True, "skills": ["./skills/" + s for s in skills]}
        d.update(kw)
        return d

    def test_valid_bundles_cover_every_skill(self):
        self.assertEqual(self.run_check([self.full(), self.bundle("x", ["i18n-a"]), self.bundle("y", ["localazy-b", "localazy-c"])]), [])

    def test_skill_in_no_bundle_and_unknown_skill_are_errors(self):
        errs = " ".join(self.run_check([self.full(), self.bundle("x", ["i18n-a", "localazy-ghost"])]))
        self.assertIn("localazy-b is in no bundle", errs)
        self.assertIn("unknown skill 'localazy-ghost'", errs)

    def test_bundle_shape_rules(self):
        errs = " ".join(self.run_check([self.full(), self.bundle("x", self.SKILLS, strict=False), self.bundle("x", ["i18n-a"], source="./sub")]))
        self.assertIn('needs "strict": true', errs)
        self.assertIn("source must be './'", errs)
        self.assertIn("listed twice", errs)

    def test_full_plugin_must_come_first_and_not_restrict(self):
        self.assertIn("must be the full", " ".join(self.run_check([self.bundle("x", self.SKILLS)])))
        full = dict(self.full(), skills=["./skills/i18n-a"])
        self.assertIn("must not restrict", " ".join(self.run_check([full, self.bundle("x", self.SKILLS)])))

    def test_the_full_plugin_alone_needs_no_bundle(self):
        self.assertEqual(self.run_check([self.full()]), [])
        self.assertIn("must not restrict", " ".join(self.run_check([dict(self.full(), skills=["./skills/i18n-a"])])))

    def test_repo_marketplace_has_one_plugin_and_plugin_json_declares_no_skills(self):
        import json
        root = os.path.dirname(HERE)
        cm = load("check_manifests")
        with open(os.path.join(root, ".claude-plugin", "marketplace.json"), encoding="utf-8") as fh:
            names = [p["name"] for p in json.load(fh)["plugins"]]
        self.assertEqual(names, [cm.NAME])
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            self.assertNotIn("skills", json.load(fh))


class DisplayLimitTests(unittest.TestCase):
    """check_manifests.display_errors: Codex's display fields at most 30 characters, at most three starter prompts of 128."""

    def test_the_limits_and_the_real_manifests(self):
        cm = load("check_manifests")
        ok = {"displayName": "i18n skills by Localazy", "interface": {"displayName": "x" * 30, "shortDescription": "i18n skills for coding agents",
                                                                    "defaultPrompt": ["p" * 128, "q", "r"]}}
        self.assertEqual(cm.display_errors("m.json", ok), [])
        bad = {"displayName": "y" * 31, "interface": {"shortDescription": "z" * 31, "defaultPrompt": ["a", "b", "c", "d" * 129]}}
        errs = cm.display_errors("m.json", bad)
        for needle in ("m.json: displayName must be at most 30", "interface.shortDescription must be at most 30",
                       "interface.defaultPrompt must be a list of at most 3", "interface.defaultPrompt 4 must be at most 128"):
            self.assertTrue(any(needle in e for e in errs), (needle, errs))
        root = os.path.dirname(HERE)
        for rel in cm.VERSION_FILES:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                self.assertEqual(cm.display_errors(rel, json.load(fh)), [], rel)


class SkillDocsTests(unittest.TestCase):
    def test_no_shell_example_holds_a_bracketed_option(self):
        # `[--existing dump.json]` in a fenced command is passed literally or globbed by the shell: optional flags go in prose
        # or in a second runnable example
        root = os.path.dirname(HERE)
        found = []
        for path in sorted(glob.glob(os.path.join(root, "skills", "*", "*.md")) + glob.glob(os.path.join(root, "skills", "*", "references", "*.md"))):
            lang = None
            with open(path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    fence = line.strip().startswith("```")
                    if fence:
                        lang = line.strip()[3:].strip() if lang is None else None
                    elif lang in ("bash", "sh", "shell", "console") and re.search(r"\[--?[A-Za-z]", line):
                        found.append("%s:%d" % (os.path.relpath(path, root), n))
        self.assertEqual(found, [])


class LanguageClaimsTests(unittest.TestCase):
    def test_no_skill_says_korean_or_vietnamese_have_no_word_spaces(self):
        # Korean spaces its word groups and Vietnamese its syllables: a skill must not tell an agent otherwise
        root = os.path.dirname(HERE)
        found = []
        for path in sorted(glob.glob(os.path.join(root, "skills", "**", "*"), recursive=True) + glob.glob(os.path.join(root, "shared", "*"))):
            if not os.path.isfile(path) or not path.endswith((".md", ".py", ".json", ".txt")):
                continue
            with open(path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if re.search(r"(?i)no word spaces|(?:written )?without spaces[^.;:]*\b(?:korean|vietnamese)\b|\b(?:ko|vi)\b[^.;]*no (?:word )?spaces", line):
                        found.append("%s:%d" % (os.path.relpath(path, root), n))
        self.assertEqual(found, [])


class SyncSharedTests(unittest.TestCase):
    def tree(self, r, facts_copy="F1", tokens_copy="T1"):
        def w(rel, text):
            p = os.path.join(r, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(text)
        w("shared/no-python-fallback.md", "F1")
        w("shared/tokens.py", "T1")
        w("skills/a/SKILL.md", "---\nname: a\n---\nsee references/no-python-fallback.md")
        if facts_copy is not None:
            w("skills/a/references/no-python-fallback.md", facts_copy)
        w("skills/a/scripts/x.py", "import tokens\n")
        if tokens_copy is not None:
            w("skills/a/scripts/tokens.py", tokens_copy)
        w("skills/b/SKILL.md", "---\nname: b\n---\nnothing shared")

    def test_in_sync(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            self.assertEqual(ss.main(["--check", "--root", r]), 0)

    def test_drift_and_missing_detected(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, facts_copy="F2", tokens_copy=None)
            states = sorted(i[3] for i in ss.plan(r))
            self.assertEqual(states, ["drift", "missing"])
            self.assertEqual(ss.main(["--check", "--root", r]), 1)

    def test_write_fixes_docs_but_not_drifted_scripts(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, facts_copy="F2", tokens_copy="EDITED")
            self.assertEqual(ss.main(["--write", "--root", r]), 1)  # script skipped
            with open(os.path.join(r, "skills/a/references/no-python-fallback.md")) as fh:
                self.assertEqual(fh.read(), "F1")
            with open(os.path.join(r, "skills/a/scripts/tokens.py")) as fh:
                self.assertEqual(fh.read(), "EDITED")
            self.assertEqual(ss.main(["--write", "--force", "--root", r]), 0)
            self.assertEqual(ss.main(["--check", "--root", r]), 0)

    def test_only_restricts_and_plural_data_travels_with_cldr_plurals(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, facts_copy="F2", tokens_copy="EDITED")
            def w(rel, text):
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write(text)
            w("shared/cldr_plurals.py", "C1")
            w("shared/localazy_plural_forms.json", "{}")
            w("skills/a/scripts/y.py", "import cldr_plurals\n")
            states = {(i[1], i[3]) for i in ss.plan(r)}
            self.assertIn(("localazy_plural_forms.json", "missing"), states)   # required because y.py imports cldr_plurals
            # restricted write: only the named shared file is touched, the drifted facts copy stays as it is
            self.assertEqual(ss.main(["--write", "--force", "--only", "tokens.py", "--root", r]), 0)
            with open(os.path.join(r, "skills/a/scripts/tokens.py")) as fh:
                self.assertEqual(fh.read(), "T1")
            with open(os.path.join(r, "skills/a/references/no-python-fallback.md")) as fh:
                self.assertEqual(fh.read(), "F2")
            self.assertFalse(os.path.exists(os.path.join(r, "skills/a/scripts/cldr_plurals.py")))

    def mirror(self, src, dst):
        """Set MIRRORS to one pair for this test (the real tree has none today; the mechanism stays)."""
        saved = ss.MIRRORS
        ss.MIRRORS = ((src, dst),)
        self.addCleanup(setattr, ss, "MIRRORS", saved)
        return src, dst

    def test_a_data_mirror_is_checked_and_written(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            src, dst = self.mirror("skills/a/scripts/type_features.json", "skills/b/references/type-features.json")
            for rel, text in ((src, '{"a": 1}'), (dst, '{"a": 2}')):
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write(text)
            self.assertIn(("type-features.json", "drift"), {(i[1], i[3]) for i in ss.plan(r)})
            self.assertEqual(ss.main(["--check", "--root", r]), 1)
            self.assertEqual(ss.main(["--write", "--root", r]), 0)      # a data mirror is refreshed without --force
            self.assertEqual(ss.main(["--check", "--root", r]), 0)
            with open(os.path.join(r, dst)) as fh:
                self.assertEqual(fh.read(), '{"a": 1}')

    def test_the_real_tables_hold_the_four_shared_files_and_are_in_sync(self):
        self.assertEqual(sorted(ss.SHARED), ["cldr_plurals.py", "localazy_plural_forms.json", "no-python-fallback.md", "tokens.py"])
        self.assertEqual(ss.VENDORED, {})
        self.assertEqual(ss.MIRRORS, ())
        root = os.path.dirname(HERE)
        self.assertEqual(sorted(f for f in os.listdir(os.path.join(root, "shared")) if f != "PROVENANCE.json"), sorted(ss.SHARED))
        self.assertEqual(ss.main(["--check"]), 0)

    def test_the_shared_data_names_no_missing_tool_and_its_digests_hold(self):
        # the plural data shipped in two skills must not point at a generator or a repository the release does not hold, and
        # PROVENANCE.json must describe the bytes that ship
        import hashlib
        root = os.path.dirname(HERE)
        for name in sorted(ss.SHARED) + ["PROVENANCE.json"]:
            with open(os.path.join(root, "shared", name), encoding="utf-8") as fh:
                text = fh.read()
            for path in re.findall(r"\btools/[\w.-]+\.py\b", text):
                self.assertTrue(os.path.isfile(os.path.join(root, path)), "%s names %s, which is not in the repository" % (name, path))
            if name.endswith(".json") or name == "cldr_plurals.py":
                self.assertNotIn("recorded in the skills repository", text, name)   # a record the release does not hold
        with open(os.path.join(root, "shared", "PROVENANCE.json"), encoding="utf-8") as fh:
            entries = json.load(fh)["entries"]
        for entry in entries.values():
            for rel, want in entry.get("hashes", {}).items():
                with open(os.path.join(root, rel), "rb") as fh:
                    data = fh.read()
                self.assertEqual((hashlib.sha256(data).hexdigest(), len(data)), (want["sha256"], want["bytes"]), rel)
        with open(os.path.join(root, "shared", "localazy_plural_forms.json"), encoding="utf-8") as fh:
            self.assertIn("/plurals", json.load(fh)["provenance"]["verify"])

    def test_no_python_fallback_is_required_in_every_skill_with_scripts(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, facts_copy=None)
            def w(rel, text):
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write(text)
            w("shared/no-python-fallback.md", "NP1")
            states = {(i[0], i[1], i[3]) for i in ss.plan(r)}
            self.assertIn(("a", "no-python-fallback.md", "missing"), states)          # a has scripts/
            self.assertNotIn("b", {i[0] for i in ss.plan(r) if i[1] == "no-python-fallback.md"})   # b has none
            self.assertEqual(ss.main(["--check", "--root", r]), 1)
            self.assertEqual(ss.main(["--write", "--root", r]), 0)
            with open(os.path.join(r, "skills/a/references/no-python-fallback.md")) as fh:
                self.assertEqual(fh.read(), "NP1")
            w("shared/no-python-fallback.md", "NP2")                  # doc drift is refreshed without --force
            self.assertIn(("no-python-fallback.md", "drift"), {(i[1], i[3]) for i in ss.plan(r)})
            ss.main(["--write", "--root", r])
            with open(os.path.join(r, "skills/a/references/no-python-fallback.md")) as fh:
                self.assertEqual(fh.read(), "NP2")

    def test_every_real_scripted_skill_carries_the_fallback_copy(self):
        root = os.path.dirname(HERE)
        canon = open(os.path.join(root, "shared", "no-python-fallback.md"), "rb").read()
        n = 0
        for d in sorted(os.listdir(os.path.join(root, "skills"))):
            sd = os.path.join(root, "skills", d)
            if os.path.isdir(os.path.join(sd, "scripts")):
                n += 1
                self.assertEqual(open(os.path.join(sd, "references", "no-python-fallback.md"), "rb").read(), canon, d)
                self.assertIn(b"references/no-python-fallback.md", open(os.path.join(sd, "SKILL.md"), "rb").read(), d)
        with open(os.path.join(root, "skills", "catalog.json"), encoding="utf-8") as fh:
            names = [s["name"] for s in json.load(fh)["skills"]]
        scripted = sum(1 for s in names if os.path.isdir(os.path.join(root, "skills", s, "scripts")))
        self.assertEqual(n, scripted)        # every skill folder with scripts/ is a catalog skill, and each one was checked
        self.assertEqual(n, 7)

    def test_fixture_tree_is_one_kit_file_and_restores_encoded_names(self):
        root = os.path.dirname(HERE)
        # one copy in the test kit (tests/_kit), not vendored: no installer copies tests/
        self.assertNotIn("fixture_tree.py", ss.SHARED)
        self.assertNotIn("fixture_tree.py", ss.VENDORED)
        self.assertFalse(os.path.exists(os.path.join(root, "shared", "fixture_tree.py")))
        self.assertEqual([p for p in glob.glob(os.path.join(root, "skills", "*", "*", "fixture_tree.py"))], [])
        # and no contributor note sends anyone to the old place
        notes = [os.path.join(root, ".gitignore"), os.path.join(root, "CONTRIBUTING.md")] + glob.glob(os.path.join(root, "tests", "*", "*.py"))
        stale = []
        for p in notes:
            with open(p, encoding="utf-8") as fh:
                if "shared/fixture_tree.py" in fh.read():
                    stale.append(os.path.relpath(p, root))
        self.assertEqual(stale, [])
        spec = importlib.util.spec_from_file_location("fixture_tree_under_test", os.path.join(root, "tests", "_kit", "fixture_tree.py"))
        ft = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ft)
        with tempfile.TemporaryDirectory() as r:
            src = os.path.join(r, "fixtures")
            for rel in ("a/_fx_.env", "a/_fx_app.log.fx", "_fx_dir/b.txt"):
                p = os.path.join(src, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write("x\n")
            copy = ft.materialize(src)
            self.assertEqual(os.path.basename(copy), "fixtures")
            got = sorted(os.path.relpath(os.path.join(d, f), copy).replace(os.sep, "/") for d, _n, fs in os.walk(copy) for f in fs)
            self.assertEqual(got, ["a/.env", "a/app.log", "dir/b.txt"])
            self.assertFalse([x for d, ns, fs in os.walk(copy) for x in ns + fs if "_fx_" in x])
            self.assertTrue(os.path.isfile(os.path.join(src, "a", "_fx_.env")))      # the source tree is left as it is
            with open(os.path.join(src, "a", ".env"), "w") as fh:                    # both names present: refuse
                fh.write("y\n")
            with self.assertRaises(RuntimeError):
                ft.materialize(src)

    # --- the executable bit travels with the copy (state `mode`) ------------------------------------------------------

    def run_main(self, args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ss.main(args)
        return rc, buf.getvalue()

    def mode_of(self, path):
        return os.stat(path).st_mode & 0o777

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_an_equal_copy_with_another_bit_is_mode_and_write_fixes_it_without_force(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            src, dst = os.path.join(r, "shared/tokens.py"), os.path.join(r, "skills/a/scripts/tokens.py")
            os.chmod(src, 0o755)
            os.chmod(dst, 0o644)
            self.assertIn(("tokens.py", "mode"), {(i[1], i[3]) for i in ss.plan(r)})
            rc, out = self.run_main(["--check", "--root", r])
            self.assertEqual(rc, 1)
            self.assertIn("MODE: a/scripts/tokens.py (executable bit differs from shared/)", out)
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertEqual(self.mode_of(dst), 0o755)
            self.assertEqual(self.run_main(["--check", "--root", r])[0], 0)
            os.chmod(src, 0o644)                           # and the other way round: the bit is cleared
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertEqual(self.mode_of(dst), 0o644)

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_the_owner_bit_decides_as_in_git(self):
        # 0654 has group execute but not the owner's: Git records 100644, so the copy of a 0755 source is out of mode
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            dst = os.path.join(r, "skills/a/scripts/tokens.py")
            os.chmod(os.path.join(r, "shared/tokens.py"), 0o755)
            os.chmod(dst, 0o654)
            self.assertFalse(ss.is_exec(dst))
            self.assertIn(("tokens.py", "mode"), {(i[1], i[3]) for i in ss.plan(r)})
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertEqual(self.mode_of(dst), 0o755)

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_a_created_copy_gets_the_bit_of_its_source(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, tokens_copy=None)
            os.chmod(os.path.join(r, "shared/tokens.py"), 0o755)
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertTrue(ss.is_exec(os.path.join(r, "skills/a/scripts/tokens.py")))

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_only_the_executable_bits_change(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            dst = os.path.join(r, "skills/a/scripts/tokens.py")
            os.chmod(os.path.join(r, "shared/tokens.py"), 0o755)
            os.chmod(dst, 0o600)
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertEqual(self.mode_of(dst), 0o700)       # not 755: read and write bits are kept as they were
            ss.set_exec(dst, False)
            self.assertEqual(self.mode_of(dst), 0o600)

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_a_mirror_pair_keeps_the_bit_too(self):
        src, dst = self.mirror("skills/a/scripts/check_config.py", "skills/b/scripts/check_config.py")
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            for rel, mode in ((src, 0o755), (dst, 0o644)):
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write("#!/usr/bin/env python3\n")
                os.chmod(p, mode)
            rc, out = self.run_main(["--check", "--root", r])
            self.assertEqual(rc, 1)
            self.assertIn("MODE: b/(mirror)/check_config.py (executable bit differs from its mirror source)", out)
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 0)
            self.assertTrue(ss.is_exec(os.path.join(r, dst)))
            self.assertEqual(self.run_main(["--check", "--root", r])[0], 0)

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_a_drifted_script_keeps_content_and_mode_without_force(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r, tokens_copy="EDITED")
            dst = os.path.join(r, "skills/a/scripts/tokens.py")
            os.chmod(os.path.join(r, "shared/tokens.py"), 0o755)
            os.chmod(dst, 0o644)
            self.assertEqual(self.run_main(["--write", "--root", r])[0], 1)
            with open(dst) as fh:
                self.assertEqual(fh.read(), "EDITED")
            self.assertEqual(self.mode_of(dst), 0o644)
            self.assertEqual(self.run_main(["--write", "--force", "--root", r])[0], 0)
            with open(dst) as fh:
                self.assertEqual(fh.read(), "T1")
            self.assertEqual(self.mode_of(dst), 0o755)

    # --- the synced copies are marked: a comment line in the Python files, and .gitattributes ---------------------------

    def test_every_shared_python_file_carries_the_canonical_comment_line(self):
        root = os.path.dirname(HERE)
        names = sorted(n for n in ss.SHARED if n.endswith(".py"))
        self.assertEqual(names, ["cldr_plurals.py", "tokens.py"])      # fixture_tree.py left shared/ for the test kit (tests/_kit)
        for n in names:
            with open(os.path.join(root, "shared", n), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            at = 1 if lines[0].startswith("#!") else 0
            self.assertEqual(lines[at], ss.marker_line(n), n)
            self.assertEqual(ss.MARKER_RX.search(lines[at]).group("name"), n)

    def test_gitattributes_patterns_cover_every_copy_once(self):
        import fnmatch
        lines = ss.gitattributes_lines()
        self.assertEqual(len(lines), len(ss.SHARED) + len(ss.MIRRORS))
        self.assertEqual(len(lines), 4)
        patterns = [l.split()[0] for l in lines]

        def matches(pattern, path):
            pp, rp = pattern.split("/"), path.split("/")
            return len(pp) == len(rp) and all(fnmatch.fnmatchcase(r, q) for q, r in zip(pp, rp))

        root = os.path.dirname(HERE)
        dests = [os.path.relpath(d, root).replace(os.sep, "/") for _s, _n, d, _st in ss.plan(root)]
        self.assertEqual(len(dests), 13)
        for d in dests:
            self.assertEqual(sum(1 for q in patterns if matches(q, d)), 1, d)

    def test_gitattributes_block_equals_the_sync_patterns(self):
        root = os.path.dirname(HERE)
        with open(os.path.join(root, ".gitattributes"), encoding="utf-8") as fh:
            text = fh.read()
        block = text.split("# synced-copies:begin\n", 1)[1].split("# synced-copies:end", 1)[0]
        self.assertEqual(block.splitlines(), ss.gitattributes_lines())

    def test_repo_canonical_files_exist(self):
        root = os.path.dirname(HERE)
        for n in ("no-python-fallback.md", "tokens.py", "cldr_plurals.py", "localazy_plural_forms.json"):
            self.assertTrue(os.path.isfile(os.path.join(root, "shared", n)), n)
        with open(os.path.join(root, "shared", "no-python-fallback.md")) as fh:
            txt = fh.read()
        self.assertNotRegex(txt, r"(?i)(write|read)key\"?\s*[:=]\s*\"[A-Za-z0-9_-]{12,}")


if __name__ == "__main__":
    unittest.main()
