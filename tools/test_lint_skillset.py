"""Tests for lint_skillset.py: every rule gets a passing and a failing tree (stdlib only, temp dirs only)."""
import sys
sys.dont_write_bytecode = True
import contextlib
import copy
import importlib.util
import io
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def rd(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def wr(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ls = load("lint_skillset")

PAD = (" It looks at the files in the working folder, compares them with what the catalog says about the skill, and then writes "
       "a short report that names every difference it found, in the order of the lifecycle, so the next step is obvious "
       "to someone who has never opened this repository before and does not know any of the terms involved here.")
DESC = ("Checks the thing and reports what it found." + PAD + " Use for 'check the thing', 'is the thing fine', 'thing broken', "
        "'why is it red'. Reads only. Not for writing it (use localazy-setup-thing).")
DESC_W = ("Writes the thing after asking." + PAD + " Use for 'write the thing', 'set up the thing', 'create the thing'. "
          "Asks before writing. Not for checking it (use localazy-check-thing).")

CATALOG = {
    "families": ["localazy", "i18n"],
    "verbs": {"read-only": ["check", "scan"], "may-write": ["setup", "add"]},
    "states": {"a": "first", "b": "second"},
    "verb_only_names": [],
    "known_gaps": {},
    "not_skill_tokens": [],
    "router": "localazy-check-thing",
    "skills": [
        {"name": "localazy-check-thing", "family": "localazy", "verb": "check", "object": "thing", "stages": ["a"],
         "also_stages": [], "mode": "read-only", "needs": ["files"],
         "handoffs": [{"skill": "localazy-setup-thing", "when": "it is broken"}]},
        {"name": "localazy-setup-thing", "family": "localazy", "verb": "setup", "object": "thing", "stages": ["b"],
         "also_stages": ["a"], "mode": "writes-after-confirm", "needs": ["cli", "files"],
         "handoffs": [{"skill": "localazy-check-thing", "when": "it is written"}]},
    ],
}


ASK_READ = "**If you cannot ask**: assume the defaults, state them in the first line and carry on."
ASK_WRITE = "**If you cannot ask**: state the assumptions and show the plan; without an answer you do NOT write the file."


def skill_md(entry, desc, extra="", ask=None):
    if ask is None:
        ask = ASK_READ if entry["mode"] == "read-only" else ASK_WRITE
    return ("---\nname: %s\ndescription: \"%s\"\n---\n\n# Title\n\n%s\n\n## Ask first\n\nOne question.\n\n%s\n\nBody.%s\n\n%s\n\n## Files\n\n- none\n"
            % (entry["name"], desc, ls.expected_line(entry), ask, extra, ls.expected_next(entry)))


def build(root, cat=None, descs=None, extras=None, readme=True, asks=None):
    cat = cat or copy.deepcopy(CATALOG)
    descs = descs or {}
    extras = extras or {}

    def w(rel, text):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    w("skills/catalog.json", json.dumps(cat))
    for s in cat["skills"]:
        d = descs.get(s["name"], DESC if s["mode"] == "read-only" else DESC_W)
        w("skills/%s/SKILL.md" % s["name"], skill_md(s, d, extras.get(s["name"], ""), (asks or {}).get(s["name"])))
    if readme:
        w("docs/skills.md", "".join("| `%s` | x |\n" % s["name"] for s in cat["skills"]))
    return cat


class LintTests(unittest.TestCase):
    def run_lint(self, **kw):
        with tempfile.TemporaryDirectory() as r:
            build(r, **kw)
            rep, _ = ls.lint(r)
            return rep

    def rules(self, rep, kind="errors"):
        return sorted({e["rule"] for e in getattr(rep, kind)})

    def test_clean_tree_passes(self):
        rep = self.run_lint()
        self.assertEqual(rep.errors, [])

    def test_real_repo_has_no_errors(self):
        rep, info = ls.lint(ROOT)
        self.assertEqual(rep.errors, [], rep.errors[:5])
        self.assertEqual(info["skills"], 7)

    def test_real_catalog_is_the_seven_i18n_skills_without_the_lifecycle_model(self):
        cat = ls.load_catalog(ROOT)
        self.assertEqual(cat["families"], ["i18n"])
        self.assertEqual(sorted(s["name"] for s in cat["skills"]), sorted(cat["readme_order"]["i18n"]))
        self.assertEqual(len(cat["skills"]), 7)
        self.assertEqual((cat["router"], cat["verb_only_names"]), ("i18n-start", ["i18n-start"]))     # the entry point
        for key in ("states", "journey", "docs_mcp", "bundles", "known_gaps"):
            self.assertNotIn(key, cat)
        self.assertEqual([c["id"] for c in cat["concerns"]], ["C%d" % i for i in range(1, len(cat["concerns"]) + 1)])
        for s in cat["skills"]:
            for key in ("journey_stage", "stages", "also_stages", "bundle", "mcp_tools", "mcp_mentions", "mcp_fallback"):
                self.assertNotIn(key, s, s["name"])
            text = rd(os.path.join(ROOT, "skills", s["name"], "SKILL.md"))
            self.assertIn("\n" + ls.expected_line(s, staged=False) + "\n", text, s["name"])
            self.assertNotRegex(text, r"(?m)^Stage: ", s["name"])

    # --- a catalog without the lifecycle model (`states`, `router`): the public tree ------------------------------------

    def flat_catalog(self, keep=()):
        """CATALOG without `states` and `router` (and without the skills' stages), keeping the keys named in `keep`."""
        cat = copy.deepcopy(CATALOG)
        for key in ("states", "router", "known_gaps"):
            if key not in keep:
                del cat[key]
        if "states" not in keep:
            for s in cat["skills"]:
                del s["stages"], s["also_stages"]
        return cat

    def flat_tree(self, r, cat, lines=None):
        """A tree for `cat` whose status lines are `lines[name]`, or the catalog's own form."""
        build(r, cat=cat)
        for s in cat["skills"]:
            p = os.path.join(r, "skills", s["name"], "SKILL.md")
            text = rd(p).replace(ls.expected_line(s), ls.expected_line(s, ls.is_staged(cat)))
            if lines and s["name"] in lines:
                text = text.replace(ls.expected_line(s, ls.is_staged(cat)), lines[s["name"]])
            wr(p, text)

    def test_without_states_the_status_line_is_mode_and_needs(self):
        cat = self.flat_catalog()
        self.assertEqual(ls.expected_line(cat["skills"][1], staged=False), "Mode: writes after an explicit yes | Needs: CLI, files")
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat)
            rep, _ = ls.lint(r)
            self.assertEqual(rep.errors, [])
        old = "Stage: a | Mode: reads only | Needs: files"
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat, lines={"localazy-check-thing": old})
            rep, _ = ls.lint(r)
            self.assertEqual([(e["rule"], e["where"]) for e in rep.errors], [("mode", "localazy-check-thing")])
            self.assertIn("catalog has no `states`", rep.errors[0]["message"])
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat, lines={"localazy-check-thing": "Mode: writes after an explicit yes | Needs: files"})
            rep, _ = ls.lint(r)
            self.assertTrue(any("Mode/Needs line differs" in e["message"] for e in rep.errors))
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat, lines={"localazy-check-thing": "No status line here."})
            rep, _ = ls.lint(r)
            self.assertTrue(any("no `Mode: ... | Needs: ...` line" in e["message"] for e in rep.errors))

    def test_with_states_a_mode_only_line_is_an_error(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            entry = CATALOG["skills"][0]
            wr(p, rd(p).replace(ls.expected_line(entry), ls.expected_line(entry, staged=False)))
            rep, _ = ls.lint(r)
            self.assertTrue(any(e["rule"] == "mode" and "no `Stage: ... | Mode: ... | Needs: ...` line" in e["message"] for e in rep.errors))

    def test_without_states_a_listed_stage_is_unknown(self):
        cat = self.flat_catalog()
        cat["skills"][0]["stages"] = ["a"]
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat)
            rep, _ = ls.lint(r)
            self.assertTrue(any(e["rule"] == "catalog" and "unknown state 'a'" in e["message"] for e in rep.errors))

    def test_write_lines_writes_the_form_the_catalog_wants(self):
        cat = self.flat_catalog()
        with tempfile.TemporaryDirectory() as r:
            build(r)                                         # the files carry `Stage:` lines, as before the catalog lost `states`
            wr(os.path.join(r, "skills", "catalog.json"), json.dumps(cat))
            self.assertEqual([e["rule"] for e in ls.lint(r)[0].errors], ["mode", "mode"])
            ls.lint(r, write_lines=True)
            self.assertEqual(ls.lint(r)[0].errors, [])
            text = rd(os.path.join(r, "skills", "localazy-setup-thing", "SKILL.md"))
            self.assertIn("\nMode: writes after an explicit yes | Needs: CLI, files\n", text)
            self.assertNotIn("Stage:", text)
            wr(os.path.join(r, "skills", "catalog.json"), json.dumps(CATALOG))          # and back: the stage returns
            ls.lint(r, write_lines=True)
            self.assertEqual(ls.lint(r)[0].errors, [])
            self.assertIn("\nStage: b (also a) | Mode: writes after an explicit yes | Needs: CLI, files\n",
                          rd(os.path.join(r, "skills", "localazy-setup-thing", "SKILL.md")))

    def test_reachability_and_state_coverage_run_only_with_router_and_states(self):
        lost = {"name": "localazy-scan-lost", "family": "localazy", "verb": "scan", "object": "lost", "mode": "read-only",
                "needs": ["files"], "handoffs": [{"skill": "localazy-check-thing", "when": "x"}]}
        for keep in ((), ("router",), ("states",)):
            cat = self.flat_catalog(keep)
            entry = dict(lost)
            if "states" in keep:
                entry.update(stages=[], also_stages=[])
            cat["skills"].append(entry)
            with tempfile.TemporaryDirectory() as r:
                self.flat_tree(r, cat)
                rep, _ = ls.lint(r)
                self.assertEqual([e for e in rep.errors if e["rule"] in ("reachability", "state-coverage")], [], keep)
                self.assertEqual([w for w in rep.warnings if w["rule"] == "state-coverage"], [], keep)
        cat = self.flat_catalog(("router", "states"))           # both keys: the lifecycle model, and both rules run
        cat["states"]["c"] = "third"
        cat["skills"].append(dict(lost, stages=[], also_stages=[]))
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            rules = {e["rule"] for e in ls.lint(r)[0].errors}
            self.assertEqual(rules & {"reachability", "state-coverage"}, {"reachability", "state-coverage"})

    def test_name_grammar_bad_verb_and_and(self):
        cat = copy.deepcopy(CATALOG)
        cat["skills"][0].update(name="localazy-frobnicate-thing", verb="frobnicate")
        rep = self.run_lint(cat=cat)
        self.assertIn("naming", self.rules(rep))
        cat = copy.deepcopy(CATALOG)
        cat["skills"][1].update(name="localazy-setup-thing-and-more", object="thing-and-more")
        self.assertIn("naming", self.rules(self.run_lint(cat=cat)))

    def test_verb_only_name_needs_the_exception_list(self):
        cat = copy.deepcopy(CATALOG)
        cat["skills"][0].update(name="localazy-check", object="")
        self.assertIn("naming", self.rules(self.run_lint(cat=cat)))
        cat["verb_only_names"] = ["localazy-check"]
        rep = self.run_lint(cat=cat)
        self.assertNotIn("naming", self.rules(rep))

    def test_directory_must_equal_name_and_catalog_covers_both_ways(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            os.makedirs(os.path.join(r, "skills", "localazy-scan-extra"))
            with open(os.path.join(r, "skills", "localazy-scan-extra", "SKILL.md"), "w") as fh:
                fh.write("---\nname: localazy-scan-extra\ndescription: x\n---\n")
            rep, _ = ls.lint(r)
            self.assertTrue(any("not in skills/catalog.json" in e["message"] for e in rep.errors))
        cat = copy.deepcopy(CATALOG)
        cat["skills"].append(dict(copy.deepcopy(cat["skills"][0]), name="localazy-scan-ghost", verb="scan", object="ghost"))
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat, readme=False)
            os.remove(os.path.join(r, "skills", "localazy-scan-ghost", "SKILL.md"))
            rep, _ = ls.lint(r)
            self.assertTrue(any("no skills/localazy-scan-ghost/SKILL.md" in e["message"] for e in rep.errors))

    def test_frontmatter_name_must_equal_directory(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            wr(p, rd(p).replace("name: localazy-check-thing", "name: localazy-check-other"))
            rep, _ = ls.lint(r)
            self.assertTrue(any("frontmatter name" in e["message"] for e in rep.errors))

    def test_read_only_verb_cannot_write(self):
        cat = copy.deepcopy(CATALOG)
        cat["skills"][0]["mode"] = "writes-after-confirm"
        rep = self.run_lint(cat=cat)
        self.assertIn("mode", self.rules(rep))

    def test_stage_line_must_match_catalog(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-setup-thing", "SKILL.md")
            wr(p, rd(p).replace("Mode: writes after an explicit yes", "Mode: reads only"))
            rep, _ = ls.lint(r)
            self.assertIn("mode", self.rules(rep))

    def test_next_line_must_match_catalog_handoffs(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            wr(p, rd(p).replace("`localazy-setup-thing` when", "`localazy-check-thing` when"))
            rep, _ = ls.lint(r)
            self.assertIn("next", self.rules(rep))
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            wr(p, "".join(l for l in rd(p).splitlines(True) if not l.startswith("Next:")))
            rep, _ = ls.lint(r)
            self.assertTrue(any("no `Next:` line" in e["message"] for e in rep.errors))

    def test_stale_backticked_skill_name_is_an_error(self):
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nSee `localazy-old-name` for more."})
        self.assertIn("references", self.rules(rep))
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nSee `localazy-setup-thing` for more."})
        self.assertEqual(rep.errors, [])

    def test_stale_bare_name_with_known_verb_is_an_error_but_not_other_tokens(self):
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nOld name localazy-scan-things was removed."})
        self.assertIn("references", self.rules(rep))
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nThe file localazy-notes.md and the plugin localazy-tools."})
        self.assertEqual(rep.errors, [])

    def test_not_skill_tokens_allow_list(self):
        cat = copy.deepcopy(CATALOG)
        cat["not_skill_tokens"] = ["i18n-scan-ignore"]
        rep = self.run_lint(cat=cat, extras={"localazy-check-thing": "\n\nUse the marker `i18n-scan-ignore`."})
        self.assertEqual(rep.errors, [])
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nUse the marker `i18n-scan-ignore`."})
        self.assertIn("references", self.rules(rep))

    def test_use_target_in_description_must_resolve(self):
        rep = self.run_lint(descs={"localazy-check-thing": DESC.replace("localazy-setup-thing", "localazy-gone-thing")})
        self.assertIn("references", self.rules(rep))

    def test_sibling_path_is_an_error_outside_tests(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            sd = os.path.join(r, "skills", "localazy-check-thing")
            td = os.path.join(r, "tests", "localazy-check-thing")         # the tests live outside the skill: not this rule's business
            os.makedirs(os.path.join(sd, "scripts"))
            os.makedirs(td)
            wr(os.path.join(sd, "scripts", "x.py"), "p = '../localazy-setup-thing/scripts/y.py'\n")
            wr(os.path.join(td, "t.py"), "p = '../localazy-setup-thing/scripts/y.py'\n")
            rep, _ = ls.lint(r)
            bad = [e for e in rep.errors if e["rule"] == "standalone"]
            self.assertEqual(len(bad), 1)
            self.assertIn("scripts/x.py", bad[0]["where"])

    def test_description_formula_is_an_error(self):
        rep = self.run_lint(descs={"localazy-check-thing": "Checks it. " + "x" * 1100})
        msgs = " ".join(e["message"] for e in rep.errors)
        self.assertIn("1111 characters", msgs)
        rep = self.run_lint(descs={"localazy-check-thing": "Use this to check. Nothing else."})
        self.assertEqual(self.rules(rep), ["description"])
        msgs = " ".join(e["message"] for e in rep.errors)
        for part in ("opens with", "fewer than 3 quoted trigger", "no 'Not for", "characters (formula", "no mode sentence"):
            self.assertIn(part, msgs)

    def test_description_length_bounds(self):
        for n in (661, 700):
            filler = "z" * (n - len(DESC)) if n > len(DESC) else ""
            rep = self.run_lint(descs={"localazy-check-thing": DESC.replace(PAD, PAD + filler)})
            self.assertTrue(any("characters (formula" in e["message"] for e in rep.errors), n)
        short = "Checks it. Use for 'a one', 'a two', 'a three'. Reads only. Not for x (use localazy-setup-thing)."
        rep = self.run_lint(descs={"localazy-check-thing": short})
        self.assertTrue(any("characters (formula" in e["message"] for e in rep.errors))
        self.assertEqual(self.run_lint().errors, [])

    def test_not_for_clause_needs_a_real_skill(self):
        rep = self.run_lint(descs={"localazy-check-thing": DESC.replace("(use localazy-setup-thing)", "(somewhere else)")})
        self.assertTrue(any("names no neighbour" in e["message"] for e in rep.errors))

    def test_mode_sentence_must_agree_with_the_catalog(self):
        rep = self.run_lint(descs={"localazy-setup-thing": DESC_W.replace("Asks before writing.", "Does things.")})
        self.assertTrue(any("mode sentence" in e["message"] for e in rep.errors))
        rep = self.run_lint(descs={"localazy-check-thing": DESC.replace("Reads only.", "Does things.")})
        self.assertTrue(any("mode sentence" in e["message"] for e in rep.errors))

    def test_all_triggers_naming_localazy_is_only_a_warning(self):
        d = DESC.replace("'check the thing', 'is the thing fine', 'thing broken', 'why is it red'",
                         "'check the localazy thing', 'is the Localazy thing fine', 'localazy thing broken'")
        rep = self.run_lint(descs={"localazy-check-thing": d})
        self.assertEqual(rep.errors, [])
        self.assertTrue(any("bare phrasing" in w["message"] for w in rep.warnings))

    def test_read_only_skill_with_write_command_warns(self):
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nRun `localazy tag publish v1` now."})
        self.assertEqual(rep.errors, [])
        self.assertIn("read-only-writes", self.rules(rep, "warnings"))
        rep = self.run_lint(extras={"localazy-check-thing": "\n\nNever run `localazy tag publish v1` from here."})
        self.assertNotIn("read-only-writes", self.rules(rep, "warnings"))
        with tempfile.TemporaryDirectory() as r:
            build(r)
            sd = os.path.join(r, "skills", "localazy-check-thing", "scripts")
            os.makedirs(sd)
            wr(os.path.join(sd, "x.py"), "m = 'POST'\n")
            rep, _ = ls.lint(r)
            self.assertIn("read-only", self.rules(rep))  # an HTTP write literal in a read-only script is an error

    def test_router_missing_is_an_error_and_present_router_checks_reachability(self):
        cat = copy.deepcopy(CATALOG)
        cat["router"] = None
        self.assertIn("reachability", self.rules(self.run_lint(cat=cat)))
        cat["router"] = "localazy-not-there"
        self.assertTrue(any("not in the catalog" in e["message"] for e in self.run_lint(cat=cat).errors))
        cat = copy.deepcopy(CATALOG)
        cat["skills"].append({"name": "localazy-scan-lost", "family": "localazy", "verb": "scan", "object": "lost",
                              "stages": [], "also_stages": [], "mode": "read-only", "needs": ["files"],
                              "handoffs": [{"skill": "localazy-check-thing", "when": "x"}]})
        rep = self.run_lint(cat=cat)
        self.assertTrue(any("not reachable" in e["message"] and e["where"] == "localazy-scan-lost" for e in rep.errors))

    def test_reachability_survives_a_handoff_to_an_unknown_skill(self):
        # regression: used to raise KeyError when a hand-off named a skill absent from the catalog
        cat = copy.deepcopy(CATALOG)
        cat["skills"][0]["handoffs"].append({"skill": "localazy-ghost-skill", "when": "x"})
        rep = ls.Report()
        ls.check_reachability(cat, rep)
        self.assertEqual(rep.errors, [])
        self.assertTrue(any("unknown skill" in e["message"] for e in self.run_lint(cat=cat).errors))

    def test_state_without_owner_is_an_error_and_overlap_is_a_warning(self):
        cat = copy.deepcopy(CATALOG)
        cat["states"]["c"] = "third"
        cat["known_gaps"] = {"c": "planned"}
        rep = self.run_lint(cat=cat)
        e = [x for x in rep.errors if x["rule"] == "state-coverage"]
        self.assertEqual(len(e), 1)
        self.assertIn("known gap", e[0]["message"])
        cat = copy.deepcopy(CATALOG)
        for i in range(3):
            cat["skills"].append({"name": "localazy-scan-x%d" % i, "family": "localazy", "verb": "scan", "object": "x%d" % i,
                                  "stages": ["a"], "also_stages": [], "mode": "read-only", "needs": ["files"],
                                  "handoffs": [{"skill": "localazy-check-thing", "when": "x"}]})
            cat["skills"][0]["handoffs"].append({"skill": "localazy-scan-x%d" % i, "when": "x"})
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            rep, _ = ls.lint(r)
        w = [x for x in rep.warnings if x["rule"] == "state-coverage"]
        self.assertEqual(len(w), 1)
        self.assertIn("overlap", w[0]["message"])

    def test_unknown_state_and_handoff_are_catalog_errors(self):
        cat = copy.deepcopy(CATALOG)
        cat["skills"][0]["stages"] = ["z"]
        cat["skills"][1]["handoffs"] = [{"skill": "localazy-nope-nope", "when": "x"}]
        rep = self.run_lint(cat=cat)
        msgs = " ".join(e["message"] for e in rep.errors)
        self.assertIn("unknown state", msgs)
        self.assertIn("unknown skill", msgs)

    def test_skill_list_must_name_every_skill(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            wr(os.path.join(r, "docs", "skills.md"), "| `localazy-check-thing` | x |\n| `localazy-scan-old` | y |\n")
            rep, _ = ls.lint(r)
            msgs = " ".join(e["message"] for e in rep.errors if e["rule"] == "skill-list")
            self.assertIn("localazy-setup-thing is missing", msgs)
            self.assertIn("unknown skill localazy-scan-old", msgs)

    def test_write_lines_repairs_stage_and_next(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, "skills", "localazy-setup-thing", "SKILL.md")
            wr(p, "\n".join(l for l in rd(p).split("\n") if not l.startswith(("Stage:", "Next:"))))
            self.assertEqual(ls.main(["--root", r, "--quiet"]), 1)
            self.assertEqual(ls.main(["--root", r, "--quiet", "--write-lines"]), 0)
            self.assertEqual(ls.main(["--root", r, "--quiet"]), 0)
            fixed = rd(p)
            self.assertEqual(fixed.count("Stage:"), 1)
            self.assertEqual(fixed.count("\nNext:"), 1)
            self.assertLess(fixed.index("Next:"), fixed.index("## Files"))

    def test_scripted_skill_must_declare_python_floor_and_point_at_fallback(self):
        good_compat = 'compatibility: "Python 3.9+ (standard library only) for the helper scripts; the Localazy CLI for the steps that run it"\n'
        ptr = "No Python? Read `references/no-python-fallback.md` first."

        def tree(r, compat, pointer=ptr, cli=True):
            cat = build(r)
            for sk in cat["skills"]:
                sk["needs"] = ["cli"] if (cli and sk["name"] == "localazy-setup-thing") else ["files"]
            wr(os.path.join(r, "skills", "catalog.json"), json.dumps(cat))
            for sk in cat["skills"]:
                p = os.path.join(r, "skills", sk["name"], "SKILL.md")
                t = skill_md(sk, DESC if sk["mode"] == "read-only" else DESC_W, "\n" + pointer)
                if sk["name"] == "localazy-setup-thing" and compat:
                    t = t.replace("---\n\n# Title", compat + "---\n\n# Title", 1)
                wr(p, t)
            os.makedirs(os.path.join(r, "skills", "localazy-setup-thing", "scripts"))

        def errs(r):
            rep, _ = ls.lint(r)
            return [e["message"] for e in rep.errors if e["rule"] == "compatibility"]

        with tempfile.TemporaryDirectory() as r:
            tree(r, good_compat)
            self.assertEqual(errs(r), [])
        with tempfile.TemporaryDirectory() as r:
            tree(r, "")
            self.assertTrue(any("no `compatibility:`" in m for m in errs(r)))
        with tempfile.TemporaryDirectory() as r:
            tree(r, 'compatibility: "Python 3.8+ only; the Localazy CLI"\n')
            self.assertTrue(any("Python 3.9" in m for m in errs(r)))
        with tempfile.TemporaryDirectory() as r:
            tree(r, 'compatibility: "Python 3.9+ standard library only"\n')
            self.assertTrue(any("Localazy CLI" in m for m in errs(r)))
        with tempfile.TemporaryDirectory() as r:
            tree(r, 'compatibility: "Python 3.9+ standard library only"\n', cli=False)
            self.assertEqual(errs(r), [])      # CLI mention only when the catalog needs cli
        with tempfile.TemporaryDirectory() as r:
            tree(r, 'compatibility: "Python 3.9+ %s the Localazy CLI"\n' % ("x" * 500))
            self.assertTrue(any("500" in m for m in errs(r)))
        with tempfile.TemporaryDirectory() as r:
            tree(r, good_compat, pointer="Body.")
            self.assertTrue(any("no-python-fallback" in m for m in errs(r)))

    def test_every_skill_needs_an_if_you_cannot_ask_paragraph(self):
        def errs(**kw):
            with tempfile.TemporaryDirectory() as r:
                build(r, **kw)
                rep, _ = ls.lint(r)
                return [e for e in rep.errors if e["rule"] == "ask-first"]

        self.assertEqual(errs(), [])
        e = errs(asks={"localazy-check-thing": "Nothing else to say."})          # a read-only skill without the paragraph
        self.assertEqual(len(e), 1)
        self.assertIn("If you cannot ask", e[0]["message"])
        e = errs(asks={"localazy-setup-thing": "**If you cannot ask**: assume the defaults and carry on."})
        self.assertEqual(len(e), 1)                                               # a writing skill must say nothing is written
        self.assertIn("nothing is written", e[0]["message"])
        for ok in ("**If you cannot ask**: state the assumptions; you do not write anything without a yes.",
                   "**If you cannot ask**: print the dry run. Nothing is pushed.",
                   "**If you cannot ask**: assume, and never assume the yes for writing the file.",
                   "If you cannot ask (unattended): do NOT upload without an answer."):
            self.assertEqual(errs(asks={"localazy-setup-thing": ok}), [], ok)
        with tempfile.TemporaryDirectory() as r:                                  # no Ask first section at all
            build(r)
            md = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            wr(md, rd(md).replace("## Ask first", "## Questions"))
            rep, _ = ls.lint(r)
            self.assertTrue(any(e["rule"] == "ask-first" and "no `## Ask first`" in e["message"] for e in rep.errors))
        with tempfile.TemporaryDirectory() as r:                                  # the sentence in another section does not count
            build(r, asks={"localazy-check-thing": "Plain."})
            md = os.path.join(r, "skills", "localazy-check-thing", "SKILL.md")
            wr(md, rd(md).replace("## Files", "## Notes\n\nIf you cannot ask, assume.\n\n## Files"))
            rep, _ = ls.lint(r)
            self.assertEqual(len([e for e in rep.errors if e["rule"] == "ask-first"]), 1)

    def test_script_commands_may_only_use_flags_the_script_spells(self):
        def errs(r):
            rep, _ = ls.lint(r)
            return [e for e in rep.errors if e["rule"] == "script-flags"]

        def put(r, rel, text):
            os.makedirs(os.path.dirname(os.path.join(r, rel)), exist_ok=True)
            wr(os.path.join(r, rel), text)

        script = "import sys\nsys.dont_write_bytecode = True\nimport argparse\nap = argparse.ArgumentParser()\nap.add_argument('--format')\nap.add_argument('--all-scopes')\n"
        with tempfile.TemporaryDirectory() as r:
            build(r, extras={"localazy-setup-thing": "\n\nRun `python3 scripts/tool.py --all-scopes --format text` (see --help) and "
                                                      "`python3 localazy-setup-thing/scripts/tool.py src --format md`."})
            put(r, "skills/localazy-setup-thing/scripts/tool.py", script)
            self.assertEqual(errs(r), [])
        with tempfile.TemporaryDirectory() as r:
            build(r, extras={"localazy-setup-thing": "\n\nRun `python3 scripts/tool.py --all-scopes --renamed-flag text`."})
            put(r, "skills/localazy-setup-thing/scripts/tool.py", script)
            e = errs(r)
            self.assertEqual(len(e), 1)
            self.assertIn("--renamed-flag", e[0]["message"])
        with tempfile.TemporaryDirectory() as r:          # a reference file and an `also run:` string inside another script count too
            build(r)
            put(r, "skills/localazy-setup-thing/scripts/tool.py", script)
            put(r, "skills/localazy-setup-thing/references/r.md", "python3 scripts/tool.py --gone\n")
            put(r, "skills/localazy-check-thing/scripts/other.py", "import sys\nsys.dont_write_bytecode = True\n"
                "print('also run: python3 localazy-setup-thing/scripts/tool.py --format text --missing')\n")
            self.assertEqual(sorted(e["message"].split()[-1] for e in errs(r)), ["--gone", "--missing"])
        with tempfile.TemporaryDirectory() as r:          # the tests hold deliberately wrong examples and live outside skills/
            build(r)
            put(r, "skills/localazy-setup-thing/scripts/tool.py", script)
            put(r, "tests/localazy-setup-thing/notes.md", "python3 scripts/tool.py --gone\n")
            self.assertEqual(errs(r), [])

    def test_router_commands_are_checked_against_the_real_help(self):
        script = ("import sys\nsys.dont_write_bytecode = True\nimport argparse\n"
                  "ap = argparse.ArgumentParser()\nap.add_argument('--format')\n"
                  "# the next flag is only written in a comment: --ghost\n"
                  "ap.parse_args()\n")
        routes = {"commands": {"localazy-setup-thing": [
            {"scope": "repo", "template": "python3 -B <skills>/localazy-setup-thing/scripts/tool.py . --format text --ghost"}]}}
        with tempfile.TemporaryDirectory() as r:
            names = {"localazy-setup-thing", "localazy-check-thing"}
            os.makedirs(os.path.join(r, "skills", "localazy-setup-thing", "scripts"))
            wr(os.path.join(r, "skills", "localazy-setup-thing", "scripts", "tool.py"), script)
            rep = ls.Report()
            ls.check_concern_commands(r, routes, {"localazy-setup-thing"}, names, rep)
            msgs = [e["message"] for e in rep.errors]
            self.assertEqual(len(msgs), 1, msgs)
            self.assertIn("--help", msgs[0])                 # spelled in a comment (source check passes), absent from --help

    def test_shell_runner_must_not_start_unittest_with_bytecode(self):
        def errs(text, name="start.sh"):
            with tempfile.TemporaryDirectory() as r:
                build(r)
                p = os.path.join(r, "tests", "localazy-setup-thing", name)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                wr(p, text)
                rep, _ = ls.lint(r)
                return [e for e in rep.errors if e["rule"] == "bytecode"]

        self.assertEqual(len(errs("#!/usr/bin/env bash\npython3 -m unittest discover -s .\n")), 1)
        self.assertEqual(errs("#!/usr/bin/env bash\npython3 -B -m unittest discover -s .\n"), [])
        self.assertEqual(errs("#!/usr/bin/env bash\nexport PYTHONDONTWRITEBYTECODE=1\npython3 -m unittest\n"), [])
        self.assertEqual(errs("#!/usr/bin/env bash\n# python3 -m unittest is not run here\npython3 run_tests.py\n"), [])
        self.assertEqual(len(errs("#!/usr/bin/env bash\npython3 -m unittest discover -s .\n", name="../../skills/localazy-setup-thing/x.sh")), 1)

    def test_bytecode_flag_is_required_in_scripts_and_helpers(self):
        flag = "sys.dont_write_bytecode = True\n"

        def errs(r):
            rep, _ = ls.lint(r)
            return [e for e in rep.errors if e["rule"] == "bytecode"]

        def put(r, rel, text):
            os.makedirs(os.path.dirname(os.path.join(r, rel)), exist_ok=True)
            wr(os.path.join(r, rel), text)

        with tempfile.TemporaryDirectory() as r:
            build(r)
            self.assertEqual(errs(r), [])
            put(r, "skills/localazy-setup-thing/scripts/ok.py", '"""doc"""\nimport sys\n' + flag + "import os\n")
            put(r, "skills/localazy-setup-thing/scripts/helper.py", "import sys\n" + flag)
            put(r, "tests/localazy-setup-thing/test_cases.py",
                "import sys\n" + flag + "sys.path.insert(0, '..')\nimport helper\n")
            put(r, "shared/tokens.py", "import sys\n" + flag)
            self.assertEqual(errs(r), [])
        with tempfile.TemporaryDirectory() as r:
            build(r)
            put(r, "skills/localazy-setup-thing/scripts/bad.py", "import os\nprint(os.name)\n")
            e = errs(r)
            self.assertEqual(len(e), 1)
            self.assertIn("missing", e[0]["message"])
        with tempfile.TemporaryDirectory() as r:       # flag after a sibling import is too late
            build(r)
            put(r, "skills/localazy-setup-thing/scripts/helper.py", "import sys\n" + flag)
            put(r, "skills/localazy-setup-thing/scripts/late.py", "import sys\nimport helper\n" + flag)
            e = errs(r)
            self.assertEqual(len(e), 1)
            self.assertIn("must come before", e[0]["message"])
        with tempfile.TemporaryDirectory() as r:       # flag after a sys.path change is too late
            build(r)
            put(r, "skills/localazy-setup-thing/scripts/late.py", "import sys\nsys.path.insert(0, '.')\n" + flag)
            self.assertEqual(len(errs(r)), 1)
        with tempfile.TemporaryDirectory() as r:       # fixtures are data, not scripts; a stray cache is an error
            build(r)
            put(r, "tests/localazy-setup-thing/fixtures/app/manage.py", "print(1)\n")
            self.assertEqual(errs(r), [])
            put(r, "skills/localazy-setup-thing/scripts/__pycache__/x.cpython-39.pyc", "")
            self.assertEqual(len(errs(r)), 1)
            put(r, "tests/localazy-setup-thing/__pycache__/t.cpython-39.pyc", "")         # under tests/ too
            self.assertEqual(len(errs(r)), 2)
        with tempfile.TemporaryDirectory() as r:       # a test module and the kit are checked like scripts
            build(r)
            put(r, "tests/localazy-setup-thing/test_x.py", "import os\n")
            put(r, "tests/_kit/testkit.py", "import os\n")
            self.assertEqual(sorted(e["where"] for e in errs(r)), ["tests/_kit/testkit.py", "tests/localazy-setup-thing/test_x.py"])

    def test_skill_without_scripts_needs_no_compatibility(self):
        self.assertEqual([e for e in self.run_lint().errors if e["rule"] == "compatibility"], [])

    # ---- the health sweep `concerns` section --------------------------------------------------------------------

    def concern_cat(self, **change):
        cat = copy.deepcopy(CATALOG)
        cat["concerns"] = [{"id": "C1", "name": "Setup health", "owners": ["localazy-setup-thing"], "probe": "counts files",
                            "severity_rule": "high: none", "report": ["counts"]}]
        cat["skills"][1]["sweeps"] = ["C1"]
        for k, v in change.items():
            cat[k] = v
        return cat

    def concern_errors(self, cat, routes=None, extras=None):
        """The `concerns` errors of a tree whose router ships routes.json: by default a copy of the catalog's concerns."""
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat, extras=extras)
            if cat.get("router") and "concerns" in cat:
                p = os.path.join(r, "skills", cat["router"], "references", "routes.json")
                os.makedirs(os.path.dirname(p))
                wr(p, json.dumps({"concerns": cat["concerns"]} if routes is None else routes))
            rep, _ = ls.lint(r)
            return [e["message"] for e in rep.errors if e["rule"] == "concerns"]

    def ownerless(self, **change):
        """concern_cat with a second concern that no skill owns: it carries a fixed advice sentence instead."""
        cat = self.concern_cat()
        c2 = {"id": "C2", "name": "Credentials", "owners": [], "probe": "none", "severity_rule": "always unknown",
              "report": ["fixed advice"], "advice": "make sure no tool file holds a token"}
        c2.update(change)
        cat["concerns"].append({k: v for k, v in c2.items() if v is not None})
        return cat

    def test_concerns_section_is_optional_and_a_valid_one_passes(self):
        self.assertEqual(self.concern_errors(copy.deepcopy(CATALOG)), [])
        self.assertEqual(self.concern_errors(self.concern_cat()), [])

    def test_concern_owner_must_exist_and_have_a_router_handoff(self):
        cat = self.concern_cat()
        cat["concerns"][0]["owners"] = ["localazy-setup-ghost"]
        self.assertTrue(any("not a skill in the catalog" in m for m in self.concern_errors(cat)))
        cat = self.concern_cat()
        cat["skills"][0]["handoffs"] = [{"skill": "localazy-setup-thing", "when": "x"}]
        cat["concerns"].append({"id": "C2", "name": "Other", "owners": ["localazy-check-thing"], "probe": "p", "severity_rule": "r", "report": ["x"]})
        cat["skills"][0]["sweeps"] = ["C2"]
        self.assertTrue(any("cannot own a concern" in m for m in self.concern_errors(cat)))
        # an owner reachable only through another skill is not enough: the router must name it
        cat = copy.deepcopy(CATALOG)
        cat["skills"].append({"name": "localazy-add-extra", "family": "localazy", "verb": "add", "object": "extra", "stages": ["b"],
                              "also_stages": [], "mode": "writes-after-confirm", "needs": ["files"], "sweeps": ["C1"],
                              "handoffs": [{"skill": "localazy-check-thing", "when": "done"}]})
        cat["skills"][1]["handoffs"].append({"skill": "localazy-add-extra", "when": "more"})
        cat["concerns"] = [{"id": "C1", "name": "Extra", "owners": ["localazy-add-extra"], "probe": "p", "severity_rule": "r", "report": ["x"]}]
        self.assertTrue(any("no hand-off to owner localazy-add-extra" in m for m in self.concern_errors(cat)))

    def test_concern_needs_id_name_probe_rule_and_owner(self):
        for field, value in (("id", "X1"), ("name", ""), ("probe", ""), ("severity_rule", " "), ("owners", []),
                             ("report", []), ("report", [""]), ("report", "text")):
            cat = self.concern_cat()
            cat["concerns"][0][field] = value
            self.assertTrue(self.concern_errors(cat), field)
        cat = self.concern_cat()
        cat["concerns"].append(dict(cat["concerns"][0]))
        self.assertTrue(any("listed twice" in m for m in self.concern_errors(cat)))
        self.assertTrue(self.concern_errors(self.concern_cat(concerns=[])))

    def test_sweeps_field_must_agree_with_the_concerns(self):
        cat = self.concern_cat()
        cat["skills"][1]["sweeps"] = []
        self.assertTrue(any("`sweeps` is []" in m for m in self.concern_errors(cat)))
        cat = self.concern_cat()
        cat["skills"][0]["sweeps"] = ["C1"]
        self.assertTrue(any("`sweeps` is ['C1'] but the concerns that name it are []" in m for m in self.concern_errors(cat)))

    def test_router_routes_json_must_carry_the_same_concerns(self):
        cat = self.concern_cat()
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            p = os.path.join(r, "skills", "localazy-check-thing", "references", "routes.json")
            os.makedirs(os.path.dirname(p))
            wr(p, json.dumps({"concerns": cat["concerns"]}))
            rep, _ = ls.lint(r)
            self.assertEqual([e for e in rep.errors if e["rule"] == "concerns"], [])
            wr(p, json.dumps({"concerns": [dict(cat["concerns"][0], owners=["localazy-check-thing"])]}))
            rep, _ = ls.lint(r)
            self.assertTrue(any("routes.json" in e["where"] for e in rep.errors if e["rule"] == "concerns"))

    def test_concern_without_owner_passes_when_it_carries_advice(self):
        self.assertEqual(self.concern_errors(self.ownerless()), [])
        # an ownerless concern is in no skill's `sweeps`
        cat = self.ownerless()
        cat["skills"][1]["sweeps"] = ["C1", "C2"]
        self.assertTrue(any("`sweeps` is ['C1', 'C2'] but the concerns that name it are ['C1']" in m for m in self.concern_errors(cat)))

    def test_concern_without_owner_and_without_advice_fails(self):
        errs = self.concern_errors(self.ownerless(advice=None))
        self.assertTrue(any("needs at least one owner skill" in m and "`advice`" in m for m in errs), errs)

    def test_concern_advice_must_be_a_non_empty_sentence(self):
        for bad in ("", "  ", ["a sentence"], 3):
            errs = self.concern_errors(self.ownerless(advice=bad))
            self.assertTrue(any("`advice` must be a non-empty sentence" in m for m in errs), bad)
        cat = self.concern_cat()                                  # an owned concern may carry advice too, but a valid one
        cat["concerns"][0]["advice"] = ""
        self.assertTrue(any("`advice` must be" in m for m in self.concern_errors(cat)))

    def test_concern_owners_must_be_a_list_of_names(self):
        for bad in (None, "localazy-setup-thing", [3]):
            errs = self.concern_errors(self.ownerless(owners=bad))
            self.assertTrue(any("needs a list of owner skills" in m for m in errs), bad)

    def test_router_cannot_own_a_concern_even_with_advice(self):
        cat = self.ownerless(owners=["localazy-check-thing"])
        cat["skills"][0]["sweeps"] = ["C2"]
        self.assertTrue(any("cannot own a concern" in m for m in self.concern_errors(cat)))

    def test_router_routes_json_is_required(self):
        cat = self.concern_cat()
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            rep, _ = ls.lint(r)
            errs = [e for e in rep.errors if e["rule"] == "concerns"]
            self.assertEqual([e["where"] for e in errs], ["skills/localazy-check-thing/references/routes.json"])
            self.assertIn("no routes.json", errs[0]["message"])
        for bad in ([], {"commands": {}}, {"concerns": {"C1": {}}}):
            self.assertTrue(any("must be an object with a `concerns` list" in m for m in self.concern_errors(cat, routes=bad)), bad)
        cat = self.flat_catalog()                                 # no router: no routes file to require
        cat["concerns"] = [{"id": "C1", "name": "Setup health", "owners": ["localazy-setup-thing"], "probe": "counts files",
                            "severity_rule": "high: none", "report": ["counts"]}]
        cat["skills"][1]["sweeps"] = ["C1"]
        with tempfile.TemporaryDirectory() as r:
            self.flat_tree(r, cat)
            rep, _ = ls.lint(r)
            self.assertEqual([e for e in rep.errors if e["rule"] == "concerns"], [])

    def test_routes_json_compares_every_field_of_every_concern(self):
        cat = self.ownerless(must_state=["fixed advice"])
        self.assertEqual(self.concern_errors(cat, extras={"localazy-check-thing": " It prints fixed advice."}), [])
        changes = {"name": "Other", "probe": "other", "severity_rule": "other", "report": ["fixed advice", "more"],
                   "must_state": None, "owners": ["localazy-setup-thing"], "advice": "other advice"}
        self.assertEqual(sorted(changes), sorted(ls.ROUTES_FIELDS))
        for field, value in changes.items():
            stale = copy.deepcopy(cat["concerns"])
            if value is None:
                del stale[1][field]
            else:
                stale[1][field] = value
            errs = self.concern_errors(cat, routes={"concerns": stale})
            self.assertTrue(any("concern C2 differs from the catalog in `%s`" % field in m for m in errs), (field, errs))

    def test_routes_json_has_every_concern_once_and_no_other(self):
        cat = self.ownerless()
        both = cat["concerns"]
        cases = ((both[:1], "concern C2 of the catalog is missing"),
                 (both + [dict(both[1], id="C3")], "concern C3 is not in the catalog"),
                 (both + [both[1]], "concern C2 is listed twice"),
                 (both + [{"name": "no id"}], "needs an `id`"))
        for concerns, needle in cases:
            errs = self.concern_errors(cat, routes={"concerns": concerns})
            self.assertTrue(any(needle in m for m in errs), (needle, errs))

    def test_concern_report_checklist_is_required_and_must_match_routes_json(self):
        cat = self.concern_cat()
        del cat["concerns"][0]["report"]
        self.assertTrue(any("`report`" in m for m in self.concern_errors(cat)))
        cat = self.concern_cat()
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            p = os.path.join(r, "skills", "localazy-check-thing", "references", "routes.json")
            os.makedirs(os.path.dirname(p))
            wr(p, json.dumps({"concerns": [dict(cat["concerns"][0], report=["something else"])]}))
            rep, _ = ls.lint(r)
            self.assertTrue(any("routes.json" in e["where"] for e in rep.errors if e["rule"] == "concerns"))

    def commands_errors(self, commands, script_text="ap.add_argument('--all')\nap.add_argument('--config')\n", script=True):
        cat = self.concern_cat()
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            d = os.path.join(r, "skills", "localazy-setup-thing", "scripts")
            if script:
                os.makedirs(d)
                wr(os.path.join(d, "tool.py"), script_text)
            p = os.path.join(r, "skills", "localazy-check-thing", "references", "routes.json")
            os.makedirs(os.path.dirname(p))
            wr(p, json.dumps({"concerns": cat["concerns"], "commands": commands}))
            rep, _ = ls.lint(r)
            return [e["message"] for e in rep.errors if e["rule"] == "concerns"]

    def test_router_commands_must_point_at_a_real_script_and_real_flags(self):
        ok = {"localazy-setup-thing": [{"scope": "scope", "template": "python3 -B <skills>/localazy-setup-thing/scripts/tool.py --config {cfg} --all"}]}
        self.assertEqual(self.commands_errors(ok), [])
        bad_flag = {"localazy-setup-thing": [{"scope": "scope", "template": "python3 -B <skills>/localazy-setup-thing/scripts/tool.py --config {cfg} --gone"}]}
        self.assertTrue(any("does not spell the flag --gone" in m for m in self.commands_errors(bad_flag)))
        self.assertTrue(any("has no script scripts/tool.py" in m for m in self.commands_errors(ok, script=False)))
        wrong_skill = {"localazy-setup-thing": [{"scope": "repo", "template": "python3 -B <skills>/localazy-check-thing/scripts/tool.py --all"}]}
        self.assertTrue(any("template must start" in m for m in self.commands_errors(wrong_skill)))
        not_owner = {"localazy-check-thing": [{"scope": "repo", "template": "python3 -B <skills>/localazy-check-thing/scripts/tool.py --all"}]}
        self.assertTrue(any("owns no concern" in m for m in self.commands_errors(not_owner)))
        ghost = {"localazy-ghost": [{"scope": "repo", "template": "python3 -B <skills>/localazy-ghost/scripts/tool.py"}]}
        self.assertTrue(any("not a skill in the catalog" in m for m in self.commands_errors(ghost)))
        bad_scope = {"localazy-setup-thing": [{"scope": "world", "template": "python3 -B <skills>/localazy-setup-thing/scripts/tool.py"}]}
        self.assertTrue(any("need `scope`" in m for m in self.commands_errors(bad_scope)))
        self.assertTrue(any("must map a skill name" in m for m in self.commands_errors(["x"])))

    def test_must_state_phrases_must_reach_the_report_checklist(self):
        cat = self.concern_cat()
        cat["concerns"][0]["must_state"] = ["repo files"]
        self.assertTrue(any("phrase 'repo files' is missing" in m for m in self.concern_errors(cat)))
        cat["concerns"][0]["report"] = ["counts in repo files"]
        self.assertEqual(self.concern_errors(cat, extras={"localazy-check-thing": " It counts repo files."}), [])
        for bad in ([], "x", [""]):
            cat["concerns"][0]["must_state"] = bad
            self.assertTrue(any("must_state" in m for m in self.concern_errors(cat)), bad)

    def test_routes_json_must_carry_must_state(self):
        cat = self.concern_cat()
        cat["concerns"][0].update(must_state=["counts"], report=["counts"])
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            p = os.path.join(r, "skills", "localazy-check-thing", "references", "routes.json")
            os.makedirs(os.path.dirname(p))
            wr(p, json.dumps({"concerns": [dict(cat["concerns"][0])]}))
            rep, _ = ls.lint(r)
            self.assertEqual([e for e in rep.errors if e["rule"] == "concerns" and "routes.json" in e["where"]], [])
            stale = dict(cat["concerns"][0])
            del stale["must_state"]
            wr(p, json.dumps({"concerns": [stale]}))
            rep, _ = ls.lint(r)
            self.assertTrue(any("routes.json" in e["where"] for e in rep.errors if e["rule"] == "concerns"))

    def summary_errors(self, skill_text, must=None, checker=True):
        cat = self.concern_cat()
        if must:
            cat["concerns"][0].update(must_state=must, report=["counts " + " ".join(must)])
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat)
            d = os.path.join(r, "skills", "localazy-check-thing")
            os.makedirs(os.path.join(d, "references"))
            wr(os.path.join(d, "references", "routes.json"), json.dumps({"concerns": cat["concerns"]}))
            if checker:
                os.makedirs(os.path.join(d, "scripts"))
                wr(os.path.join(d, "scripts", "check_summary.py"), "import sys\nsys.dont_write_bytecode = True\n")
            with open(os.path.join(d, "SKILL.md"), "a") as fh:
                fh.write("\n" + skill_text + "\n")
            rep, _ = ls.lint(r)
            return [e["message"] for e in rep.errors if e["rule"] == "concerns"]

    def test_router_owner_summary_section_is_checked_when_the_checker_ships(self):
        full = "Owner summary: --format md, check_summary.py, about 350 words, tool accuracy notes in a separate file."
        self.assertEqual(self.summary_errors(full), [])
        for needle in ("check_summary.py", "--format md", "350", "tool accuracy notes"):
            errs = self.summary_errors(full.replace(needle, "x"))
            self.assertTrue(any("owner-summary section" in m for m in errs), needle)
        self.assertEqual(self.summary_errors("nothing", checker=False), [])      # no checker script, no requirement

    def test_must_state_phrase_must_appear_in_the_router_skill_md(self):
        full = "Owner summary: --format md, check_summary.py, about 350 words, tool accuracy notes. We say repo files here."
        self.assertEqual(self.summary_errors(full, must=["repo files"]), [])
        self.assertTrue(any("never says it" in m for m in self.summary_errors(full.replace("repo files", "x"), must=["repo files"])))

    def test_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as r:
            self.assertEqual(ls.main(["--root", r]), 2)
        with tempfile.TemporaryDirectory() as r:
            build(r, descs={"localazy-check-thing": DESC.replace("'check the thing', 'is the thing fine', 'thing broken', 'why is it red'",
                                                                 "'check the localazy thing', 'localazy thing red', 'is localazy fine'")})
            self.assertEqual(ls.main(["--root", r, "--quiet"]), 0)
            self.assertEqual(ls.main(["--root", r, "--quiet", "--strict"]), 1)  # warnings fail only with --strict

    def test_budget_warning(self):
        rep = self.run_lint(descs={"localazy-check-thing": DESC + " " + "y" * 800})
        self.assertNotIn("budget", self.rules(rep, "warnings"))  # far below 24000 for two skills

    # --- journey: the five journey stages in the catalog ---------------------------------------------------------------

    def journey_catalog(self):
        cat = copy.deepcopy(CATALOG)
        cat["skills"].append({"name": "i18n-scan-thing", "family": "i18n", "verb": "scan", "object": "thing", "stages": [],
                              "also_stages": ["b"], "mode": "read-only", "needs": ["files"],
                              "handoffs": [{"skill": "localazy-setup-thing", "when": "it is scanned"}]})
        cat["skills"][1]["handoffs"].append({"skill": "i18n-scan-thing", "when": "it needs a scan"})
        cat["concerns"] = [{"id": "C1", "name": "One", "owners": ["localazy-setup-thing"], "probe": "p", "severity_rule": "r",
                            "report": ["x"]}]
        cat["skills"][0]["handoffs"] = [{"skill": "localazy-setup-thing", "when": "it is broken"}]
        cat["skills"][1]["sweeps"] = ["C1"]
        cat["journey"] = {"stages": {"1": "A", "2": "B", "3": "C", "4": "D", "5": "E"},
                          "state_stage": {"a": 4, "b": 1}, "concern_stage": {"C1": 3}}
        for s, v in zip(cat["skills"], (0, 4, 2)):
            s["journey_stage"] = v
        return cat

    def journey_errors(self, cat):
        return [e["message"] for e in self.run_lint(cat=cat).errors if e["rule"] == "journey"]

    def test_journey_valid_tree_passes_and_the_section_is_optional(self):
        self.assertEqual(self.journey_errors(self.journey_catalog()), [])
        self.assertNotIn("journey", self.rules(self.run_lint()))          # the base catalog has no journey section

    def test_journey_stage_is_required_and_bounded(self):
        cat = self.journey_catalog()
        del cat["skills"][1]["journey_stage"]
        self.assertTrue(any("no `journey_stage`" in m for m in self.journey_errors(cat)))
        cat = self.journey_catalog()
        cat["skills"][1]["journey_stage"] = 6
        self.assertTrue(any("not an integer from 1 to 5" in m for m in self.journey_errors(cat)))
        cat = self.journey_catalog()
        cat["skills"][1]["journey_stage"] = 0
        self.assertTrue(any("reserved for the router" in m for m in self.journey_errors(cat)))

    def test_journey_i18n_skill_stays_in_stages_one_to_three(self):
        cat = self.journey_catalog()
        cat["skills"][2]["journey_stage"] = 4
        self.assertTrue(any("stage 1, 2 or 3" in m for m in self.journey_errors(cat)))

    def test_journey_maps_every_state_and_only_known_concerns(self):
        cat = self.journey_catalog()
        del cat["journey"]["state_stage"]["b"]
        self.assertTrue(any("no stage for state b" in m for m in self.journey_errors(cat)))
        cat = self.journey_catalog()
        cat["journey"]["concern_stage"]["C9"] = 2
        self.assertTrue(any("unknown concern C9" in m for m in self.journey_errors(cat)))
        cat = self.journey_catalog()
        cat["journey"]["stages"]["6"] = "F"
        self.assertTrue(any("journey.stages" in m for m in self.journey_errors(cat)))

    # --- mcp-tools: the skills' MCP fields against shared/mcp-tools.json -----------------------------------------------

    MCP_LIST = {"tools": [
        {"name": "localazy_projects", "kind": "read", "spends_credits": False},
        {"name": "localazy_read_thing", "kind": "read", "spends_credits": False},
        {"name": "localazy_edit_thing", "kind": "destructive", "spends_credits": False},
        {"name": "localazy_fill_thing", "kind": "destructive", "spends_credits": True},
    ]}

    def mcp_catalog(self):
        cat = copy.deepcopy(CATALOG)
        cat["not_mcp_tool_tokens"] = ["localazy_helper"]
        cat["skills"][0].update(mcp_tools=["localazy_projects", "localazy_read_thing"], mcp_mentions=["localazy_edit_thing"],
                                mcp_fallback="reads a saved JSON export")
        cat["skills"][1].update(mcp_tools=["localazy_projects", "localazy_edit_thing", "localazy_fill_thing"],
                                mcp_fallback="prints the plan")
        return cat

    def mcp_errors(self, cat=None, extras=None, drop=(), replace=None):
        cat = cat or self.mcp_catalog()
        extras = extras if extras is not None else {
            "localazy-check-thing": "\n\nSee references/mcp-usage.md: `localazy_read_thing`, then `localazy_edit_thing` in the next "
                                    "skill; `localazy_helper` is a function.",
            "localazy-setup-thing": "\n\nSee references/mcp-usage.md and references/mcp-scenarios.md; `localazy_fill_thing` spends credits.",
        }
        files = {
            "skills/localazy-check-thing/references/mcp-path.md": "# MCP path\n\n`localazy_read_thing` with the project.\n",
            "skills/localazy-check-thing/references/mcp-usage.md": "Every tool: `localazy_cancel_everything`.\n",
            "skills/localazy-setup-thing/references/mcp-path.md": "# MCP path\n\n## Credits\n\nTwo consents.\n",
            "skills/localazy-setup-thing/references/mcp-scenarios.md": "| Situation | Do | Not |\n",
            "tests/localazy-setup-thing/evals.json": "{\"x\": \"`localazy_unknown_in_tests`\"}\n",
            "shared/mcp-tools.json": json.dumps(self.MCP_LIST),
        }
        files.update(replace or {})
        with tempfile.TemporaryDirectory() as r:
            build(r, cat=cat, extras=extras)
            for rel, text in files.items():
                if rel in drop:
                    continue
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                wr(p, text)
            rep, _ = ls.lint(r)
            return [e["message"] for e in rep.errors if e["rule"] == "mcp-tools"]

    def test_mcp_tools_valid_tree_passes_and_the_rule_needs_the_list(self):
        self.assertEqual(self.mcp_errors(), [])
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_tools"].append("localazy_nonexistent")
        self.assertEqual(self.mcp_errors(cat=cat, drop=("shared/mcp-tools.json",)), [])     # no list: the rule is off

    def test_mcp_tools_unknown_tool_and_both_lists(self):
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_tools"].append("localazy_nonexistent")
        self.assertTrue(any("localazy_nonexistent is not a tool" in m for m in self.mcp_errors(cat=cat)))
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_mentions"].append("localazy_read_thing")
        self.assertTrue(any("in both mcp_tools and mcp_mentions" in m for m in self.mcp_errors(cat=cat)))

    def test_mcp_tools_backticked_tool_must_be_in_a_list_or_allowed(self):
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_mentions"] = []
        self.assertTrue(any("`localazy_edit_thing` is named but is in neither" in m for m in self.mcp_errors(cat=cat)))
        cat = self.mcp_catalog()
        cat["not_mcp_tool_tokens"] = []
        self.assertTrue(any("`localazy_helper` is not a tool" in m for m in self.mcp_errors(cat=cat)))
        # a file name is not a tool token: the closing backtick must follow the name
        extras = {"localazy-check-thing": "\n\nSee references/mcp-usage.md and `localazy_plural_forms.json`.",
                  "localazy-setup-thing": "\n\nSee references/mcp-usage.md and references/mcp-scenarios.md."}
        self.assertEqual(self.mcp_errors(extras=extras), [])

    def test_mcp_tools_read_only_skill_calls_only_read_tools(self):
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_tools"].append("localazy_edit_thing")
        cat["skills"][0]["mcp_mentions"] = []
        self.assertTrue(any("read-only skill calls localazy_edit_thing" in m for m in self.mcp_errors(cat=cat)))

    def test_mcp_tools_needs_fallback_bootstrap_and_references(self):
        cat = self.mcp_catalog()
        del cat["skills"][0]["mcp_fallback"]
        self.assertTrue(any("needs `mcp_fallback`" in m for m in self.mcp_errors(cat=cat)))
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_fallback"] = "a | b"
        self.assertTrue(any("needs `mcp_fallback`" in m for m in self.mcp_errors(cat=cat)))
        cat = self.mcp_catalog()
        cat["skills"][0]["mcp_tools"].remove("localazy_projects")
        self.assertTrue(any("must list localazy_projects" in m for m in self.mcp_errors(cat=cat)))
        self.assertTrue(any("needs references/mcp-path.md" in m
                            for m in self.mcp_errors(drop=("skills/localazy-check-thing/references/mcp-path.md",))))
        extras = {"localazy-check-thing": "\n\n`localazy_read_thing` and `localazy_edit_thing`.",
                  "localazy-setup-thing": "\n\nSee references/mcp-usage.md and references/mcp-scenarios.md."}
        self.assertTrue(any("does not name references/mcp-usage.md" in m for m in self.mcp_errors(extras=extras)))

    def test_mcp_tools_write_tool_needs_scenarios_and_credits_section(self):
        self.assertTrue(any("needs references/mcp-scenarios.md" in m
                            for m in self.mcp_errors(drop=("skills/localazy-setup-thing/references/mcp-scenarios.md",))))
        extras = {"localazy-check-thing": "\n\nSee references/mcp-usage.md: `localazy_read_thing`, `localazy_edit_thing`.",
                  "localazy-setup-thing": "\n\nSee references/mcp-usage.md; `localazy_fill_thing` spends credits."}
        self.assertTrue(any("needs references/mcp-scenarios.md" in m for m in self.mcp_errors(extras=extras)))
        errs = self.mcp_errors(replace={"skills/localazy-setup-thing/references/mcp-path.md": "# MCP path\n\nAn estimate first.\n"})
        self.assertTrue(any("needs a `## Credits` section" in m for m in errs))

    def test_real_tree_has_no_mcp_tool_list_so_the_rule_is_off(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, "shared", "mcp-tools.json")))
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "mcp-tools"], [])

    # --- fixtures-tracked: a fixture that the root .gitignore matches never reaches git ------------------------------

    GITIGNORE = ".env\n.env.*\n*.log\nlocalazy.keys.json\nnode_modules/\n"

    def fixture_errors(self, files, gitignore=GITIGNORE):
        """files: paths relative to the root (a trailing / makes a folder); returns the fixtures-tracked errors."""
        with tempfile.TemporaryDirectory() as r:
            build(r)
            if gitignore is not None:
                wr(os.path.join(r, ".gitignore"), "# comment\n!keep.log\n__pycache__/\n*.pyc\n" + gitignore)
            for rel in files:
                p = os.path.join(r, rel)
                if rel.endswith("/"):
                    os.makedirs(p, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    wr(p, "x\n")
            rep, _ = ls.lint(r)
            return [e for e in rep.errors if e["rule"] == "fixtures-tracked"]

    def test_fixtures_tracked_passes_encoded_names(self):
        t = "tests/localazy-check-thing/fixtures/x/"
        self.assertEqual(self.fixture_errors([t + "_fx_.env", t + "_fx_app.log.fx", t + "_fx_localazy.keys.json",
                                              t + "_fx_.env.production", t + "en.json"]), [])

    def test_fixtures_tracked_reports_an_ignored_name_with_its_encoding(self):
        t = "tests/localazy-check-thing/fixtures/x/"
        errs = self.fixture_errors([t + ".env"])
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["where"], t + ".env")
        self.assertIn("(.env)", errs[0]["message"])
        self.assertIn("store it as _fx_.env and", errs[0]["message"])
        self.assertIn("tests/_kit/fixture_tree.py", errs[0]["message"])
        errs = self.fixture_errors(["tests/localazy-check-thing/fixtures/app.log"])
        self.assertEqual(len(errs), 1)
        self.assertIn("store it as _fx_app.log.fx and", errs[0]["message"])

    def test_fixtures_tracked_checks_encoded_names_too(self):
        errs = self.fixture_errors(["tests/localazy-check-thing/fixtures/_fx_app.log"])
        self.assertEqual(len(errs), 1)
        self.assertIn("(*.log)", errs[0]["message"])
        self.assertIn("store it as _fx_app.log.fx and", errs[0]["message"])

    def test_fixtures_tracked_folders_caches_and_scope(self):
        errs = self.fixture_errors(["tests/localazy-check-thing/fixtures/web/node_modules/"])
        self.assertEqual([e["where"] for e in errs], ["tests/localazy-check-thing/fixtures/web/node_modules"])
        self.assertIn("_fx_node_modules", errs[0]["message"])
        # cache patterns are never reported, and files outside tests/ are not this rule's business
        self.assertEqual(self.fixture_errors(["tests/localazy-check-thing/__pycache__/m.pyc",
                                              "tests/localazy-check-thing/fixtures/.DS_Store",
                                              "skills/localazy-check-thing/scripts/.env"]), [])

    def test_fixtures_tracked_reports_a_folder_that_a_file_pattern_matches(self):
        # git applies a pattern without a trailing slash to folders too: the whole tree under .env.local is ignored
        t = "tests/localazy-check-thing/fixtures/"
        errs = self.fixture_errors([t + ".env.local/de.json"])
        self.assertEqual([e["where"] for e in errs], [t + ".env.local"])
        self.assertIn("(.env.*)", errs[0]["message"])
        self.assertIn("store it as _fx_.env.local and", errs[0]["message"])
        self.assertEqual(self.fixture_errors([t + "logs.log/a.txt"])[0]["where"], t + "logs.log")
        self.assertEqual(self.fixture_errors([t + "_fx_.env.local/de.json"]), [])
        # a folder-only pattern still never matches a file of that name
        self.assertEqual(self.fixture_errors([t + "node_modules"]), [])

    def test_fixtures_tracked_without_a_root_gitignore_reports_nothing(self):
        self.assertEqual(self.fixture_errors(["tests/localazy-check-thing/fixtures/.env"], gitignore=None), [])

    def test_encoded_fixture_name(self):
        pats = ls.gitignore_patterns(ROOT)
        self.assertIn("localazy.keys.json", pats)
        self.assertNotIn("__pycache__/", pats)
        self.assertEqual(ls.encoded_fixture_name(".env.staging", pats), "_fx_.env.staging")
        self.assertEqual(ls.encoded_fixture_name("app.log", pats), "_fx_app.log.fx")
        self.assertEqual(ls.encoded_fixture_name("_fx_app.log", pats), "_fx_app.log.fx")


# --- size: SKILL.md bytes, long references without a contents list, the size table ------------------------------------

# The size warnings of the real repository, path -> number of copies (None: an own file). The live tree may lose a warning
# (fix the file, then remove its entry), but never gains one: a new oversized file, a new warned reference or one more
# copy of a warned shared file fails. That the scanner finds what it should is proved on the fixtures above.
SIZE_KNOWN = {
    "skills/i18n-scan-patterns/references/rules.md": None,
}
COPIES_RX = __import__("re").compile(r"\((\d+) cop(?:y|ies)\)")


def pad_to(path, size):
    """Make the file exactly `size` bytes: its text, then a body line of x's (ASCII, so characters are bytes)."""
    text = rd(path).rstrip("\n") + "\n\n"
    rest = size - len(text.encode("utf-8")) - 1
    assert rest >= 1, "test setup: %s is already %d bytes" % (path, len(text))
    wr(path, text + "x" * rest + "\n")
    assert os.path.getsize(path) == size


def ref_lines(n, contents_at=None, label="## Contents", entry="- One section"):
    """A reference of exactly n lines; with contents_at, the label on that line (1-based) and a list entry under it."""
    lines = ["# Title", ""] + ["Line %d of the reference." % i for i in range(3, n + 1)]
    if contents_at:
        lines[contents_at - 1] = label
        if entry is not None:
            lines[contents_at] = entry
    assert len(lines) == n
    return "\n".join(lines) + "\n"


class SizeTests(unittest.TestCase):
    def tree(self, r, **kw):
        build(r, **kw)
        return os.path.join(r, "skills", "localazy-check-thing")

    def size_findings(self, r):
        rep, _ = ls.lint(r)
        return ([e for e in rep.errors if e["rule"] == "size"], [w for w in rep.warnings if w["rule"] == "size"])

    def put(self, r, rel, text):
        p = os.path.join(r, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        wr(p, text)

    def main_out(self, args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ls.main(args)
        return rc, buf.getvalue()

    def test_skill_md_warning_boundary(self):
        for size, n_warn in ((20000, 0), (20001, 1)):
            with tempfile.TemporaryDirectory() as r:
                pad_to(os.path.join(self.tree(r), "SKILL.md"), size)
                errs, warns = self.size_findings(r)
                self.assertEqual((len(errs), len(warns)), (0, n_warn), size)
                if warns:
                    self.assertEqual(warns[0]["where"], "skills/localazy-check-thing/SKILL.md")
                    self.assertIn("20,001 bytes (warning above 20,000, error above 32,000)", warns[0]["message"])

    def test_skill_md_error_boundary(self):
        with tempfile.TemporaryDirectory() as r:
            pad_to(os.path.join(self.tree(r), "SKILL.md"), 32000)
            errs, warns = self.size_findings(r)
            self.assertEqual((len(errs), len(warns)), (0, 1))
        with tempfile.TemporaryDirectory() as r:
            pad_to(os.path.join(self.tree(r), "SKILL.md"), 32001)
            errs, warns = self.size_findings(r)
            self.assertEqual((len(errs), len(warns)), (1, 0))
            self.assertIn("32,001 bytes, above the limit of 32,000", errs[0]["message"])
            self.assertIn('"Facts that bite"', errs[0]["message"])

    def test_reference_length_and_contents_list(self):
        cases = ((ref_lines(100), 0), (ref_lines(101), 1), (ref_lines(101, contents_at=3), 0), (ref_lines(101, contents_at=40), 1))
        for text, n_warn in cases:
            with tempfile.TemporaryDirectory() as r:
                self.tree(r)
                self.put(r, "skills/localazy-check-thing/references/deep/notes.md", text)
                _e, warns = self.size_findings(r)
                self.assertEqual(len(warns), n_warn, text[:80])
                if warns:
                    self.assertEqual(warns[0]["where"], "skills/localazy-check-thing/references/deep/notes.md")
                    self.assertIn("101 lines and no contents list in its first 30 lines", warns[0]["message"])

    def test_contents_label_forms(self):
        for label in ("## Contents", "**Contents**", "Contents:", "### Table of contents", "  contents  "):
            self.assertTrue(ls.has_contents_list(ref_lines(101, 5, label=label).splitlines()), label)
        self.assertTrue(ls.has_contents_list(ref_lines(101, 5, entry="1. First").splitlines()))

    def test_shared_copies_are_reported_once_on_the_source(self):
        text = ref_lines(150)
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            # a shared name the sync knows (SHARED in tools/sync_shared.py), with byte-identical copies in two skills
            name = "no-python-fallback.md"
            self.assertIn(name, ls.sync_shared.SHARED)
            self.put(r, "shared/" + name, text)
            self.put(r, "skills/localazy-check-thing/references/" + name, text)
            self.put(r, "skills/localazy-setup-thing/references/" + name, text)
            self.put(r, "skills/localazy-scan-other/references/" + name, text.replace("Line 7 ", "Line seven "))
            _e, warns = self.size_findings(r)
            by = {w["where"]: w["message"] for w in warns}
            self.assertEqual(sorted(by), ["shared/" + name, "skills/localazy-scan-other/references/" + name])
            self.assertIn("(2 copies)", by["shared/" + name])
            self.assertIn("then run python3 tools/sync_shared.py --write", by["shared/" + name])
            self.assertNotIn("cop", by["skills/localazy-scan-other/references/" + name])   # drifted: its own file

    def test_prose_and_a_label_without_a_list_are_not_a_contents_list(self):
        prose = ref_lines(101, 3, label="Contents are subject to change.", entry="- One section")
        bare = ref_lines(101, 3, label="## Contents", entry=None)
        for text in (prose, bare):
            with tempfile.TemporaryDirectory() as r:
                self.tree(r)
                self.put(r, "skills/localazy-check-thing/references/notes.md", text)
                self.assertEqual(len(self.size_findings(r)[1]), 1, text.splitlines()[2])

    def test_a_mirror_copy_is_reported_once_on_its_source(self):
        src, dst = "skills/localazy-check-thing/references/facts.md", "skills/localazy-setup-thing/references/facts.md"
        saved = ls.sync_shared.MIRRORS
        ls.sync_shared.MIRRORS = ((src, dst),)               # the real tree has no mirror today; the mechanism stays
        self.addCleanup(setattr, ls.sync_shared, "MIRRORS", saved)
        text = ref_lines(101)
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            self.put(r, src, text)
            self.put(r, dst, text)
            _e, warns = self.size_findings(r)
            self.assertEqual([(w["where"], "(1 copy)" in w["message"]) for w in warns], [(src, True)])

    def test_report_sizes(self):
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            self.put(r, "skills/localazy-check-thing/references/notes.md", ref_lines(120))
            rc, out = self.main_out(["--root", r, "--report", "sizes"])
            self.assertEqual(rc, 0)
            rows = out.splitlines()
            self.assertTrue(rows[0].startswith("SKILL.md"))
            self.assertEqual(sum(1 for x in rows if x.startswith(("localazy-check-thing ", "localazy-setup-thing "))), 2)
            self.assertTrue(any(x.startswith("skills/localazy-check-thing/references/notes.md") and " no " in x for x in rows))
            self.assertTrue(rows[-1].startswith("limits: "))
            rc, out = self.main_out(["--root", r, "--report", "sizes", "--format", "json"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertEqual(data["limits"]["skill_max_bytes"], 32000)
            self.assertEqual(data["limits"]["skill_warn_bytes"], 20000)
            self.assertEqual(sorted(s["skill"] for s in data["skills"]), ["localazy-check-thing", "localazy-setup-thing"])
            self.assertEqual(data["references"][0]["copies"], None)

    def test_strict_except(self):
        bare = DESC.replace("'check the thing', 'is the thing fine', 'thing broken', 'why is it red'",
                            "'check the localazy thing', 'localazy thing red', 'is localazy fine'")
        with tempfile.TemporaryDirectory() as r:
            pad_to(os.path.join(self.tree(r), "SKILL.md"), 20001)              # a size warning, nothing else
            rc, out = self.main_out(["--root", r, "--strict"])
            self.assertEqual(rc, 1)
            self.assertIn("warn  size", out)
            for extra in ([], ["--quiet"]):
                rc, out = self.main_out(["--root", r, "--strict", "--strict-except", "size"] + extra)
                self.assertEqual(rc, 0, extra)
                self.assertIn("warn  size", out, extra)
            rc, _out = self.main_out(["--root", r, "--strict-except", "size"])
            self.assertEqual(rc, 2)                                             # usage error without --strict
        with tempfile.TemporaryDirectory() as r:
            pad_to(os.path.join(self.tree(r, descs={"localazy-check-thing": bare}), "SKILL.md"), 20001)
            rc, out = self.main_out(["--root", r, "--strict", "--strict-except", "size"])
            self.assertEqual(rc, 1)                                             # the description warning still fails
            self.assertIn("warn  description", out)
        with tempfile.TemporaryDirectory() as r:
            pad_to(os.path.join(self.tree(r), "SKILL.md"), 32001)              # a size error is never exempt
            rc, out = self.main_out(["--root", r, "--strict", "--strict-except", "size"])
            self.assertEqual(rc, 1)
            self.assertIn("ERROR size", out)

    def test_real_repo_size_warnings_stay_within_the_known_ones(self):
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "size"], [])
        got = {}
        for w in rep.warnings:
            if w["rule"] == "size":
                m = COPIES_RX.search(w["message"])
                got[w["where"]] = int(m.group(1)) if m else None
        self.assertEqual(sorted(set(got) - set(SIZE_KNOWN)), [], "a new size warning: fix the file, do not list it")
        for path, copies in got.items():
            if copies is not None:
                self.assertLessEqual(copies, SIZE_KNOWN[path] or 0, "%s: more copies of a warned file" % path)
            else:
                self.assertIsNone(SIZE_KNOWN[path], path)

    def test_a_fence_closes_only_at_a_bare_run_of_its_character(self):
        # ```python inside an outer ``` block is content, not a closer; the same with ~~~ and an info string
        for fence in ("```", "~~~"):
            lines = ref_lines(120).splitlines()
            lines[2:7] = [fence + "markdown", fence + "python", "## Contents", "- An example section", fence]
            self.assertFalse(ls.has_contents_list(lines), fence)
            lines[2:7] = [fence, "example", fence + "  ", "## Contents", "- A real section"]      # blanks after a closer are fine
            self.assertTrue(ls.has_contents_list(lines), fence)

    def test_a_contents_list_inside_fenced_code_does_not_count(self):
        lines = ref_lines(120).splitlines()
        lines[2:6] = ["```markdown", "## Contents", "- An example section", "```"]
        self.assertFalse(ls.has_contents_list(lines))
        lines[2:6] = ["~~~", "## Contents", "~~~", "- after the fence"]
        self.assertFalse(ls.has_contents_list(lines))            # the label is in the fence, the entry is not
        with tempfile.TemporaryDirectory() as r:
            self.tree(r)
            text = "\n".join(["# Title", "", "```markdown", "## Contents", "- An example section", "```"]
                             + ["Line %d of the reference." % i for i in range(7, 121)]) + "\n"
            self.put(r, "skills/localazy-check-thing/references/fenced.md", text)
            self.assertEqual(len(self.size_findings(r)[1]), 1)


# --- exec-bit: a script with a shebang is executable, a module without one is not ---------------------------------------

@unittest.skipIf(os.name == "nt", "Windows has no executable bit")
class ExecBitTests(unittest.TestCase):
    SCRIPT = "#!/usr/bin/env python3\nimport sys\nsys.dont_write_bytecode = True\n"
    MODULE = "import sys\nsys.dont_write_bytecode = True\n"

    def put(self, r, rel, text, mode):
        p = os.path.join(r, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        wr(p, text)
        os.chmod(p, mode)

    def exec_errors(self, files):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            for rel, text, mode in files:
                self.put(r, rel, text, mode)
            rep, _ = ls.lint(r)
            return [(e["where"], e["message"]) for e in rep.errors if e["rule"] == "exec-bit"]

    def test_a_shebang_without_the_bit_is_an_error(self):
        errs = self.exec_errors([("skills/localazy-check-thing/scripts/run.py", self.SCRIPT, 0o644)])
        self.assertEqual(errs, [("skills/localazy-check-thing/scripts/run.py", "has a shebang but is not executable. "
                                 "Fix: chmod +x skills/localazy-check-thing/scripts/run.py")])

    def test_only_the_owner_bit_makes_a_script_executable(self):
        # Git records the owner's execute bit: 0654 is 100644 in Git, so a shebang script with it is not executable there
        errs = self.exec_errors([("skills/localazy-check-thing/scripts/run.py", self.SCRIPT, 0o654)])
        self.assertEqual([m for _w, m in errs], ["has a shebang but is not executable. Fix: chmod +x skills/localazy-check-thing/scripts/run.py"])
        self.assertEqual(self.exec_errors([("tools/helper.py", self.MODULE, 0o654)]), [])   # and a module with 0654 is fine

    def test_the_bit_without_a_shebang_is_an_error(self):
        errs = self.exec_errors([("tools/helper.py", self.MODULE, 0o755)])
        self.assertEqual(len(errs), 1)
        self.assertIn("is executable but has no shebang (it is imported, not run). Fix: chmod -x tools/helper.py", errs[0][1])

    def test_both_or_neither_is_clean_in_every_place(self):
        files = []
        for base in ("skills/localazy-check-thing/scripts", "tests/localazy-check-thing", "tests/_kit", "shared", "tools"):
            files += [(base + "/run.py", self.SCRIPT, 0o755), (base + "/mod.py", self.MODULE, 0o644),
                      (base + "/run.sh", "#!/usr/bin/env bash\necho ok\n", 0o755)]
        self.assertEqual(self.exec_errors(files), [])

    def test_fixtures_and_expected_are_ignored(self):
        self.assertEqual(self.exec_errors([("tests/localazy-check-thing/fixtures/app/run.py", self.SCRIPT, 0o644),
                                           ("tests/localazy-check-thing/expected/x.sh", "#!/bin/sh\n", 0o644)]), [])

    def test_a_synced_copy_gets_the_sync_hint(self):
        errs = self.exec_errors([("shared/x.py", self.SCRIPT, 0o755), ("skills/localazy-check-thing/scripts/x.py", self.SCRIPT, 0o644)])
        self.assertEqual(errs, [("skills/localazy-check-thing/scripts/x.py", "a synced copy whose executable bit differs from shared/x.py. "
                                 "Fix: python3 tools/sync_shared.py --write")])

    def test_real_repo_has_no_exec_bit_error(self):
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "exec-bit"], [])


# --- tests-layout: one golden switch, UPDATE_GOLDEN=1, and golden output in folders named expected ----------------------

class TestsLayoutTests(unittest.TestCase):
    HEAD = "import os\nimport sys\nsys.dont_write_bytecode = True\n"
    RUNNER = "tests/localazy-check-thing/test_cases.py"

    def layout_errors(self, files, dirs=()):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            for rel, text in files:
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                wr(p, text)
            for rel in dirs:
                os.makedirs(os.path.join(r, rel), exist_ok=True)
            rep, _ = ls.lint(r)
            return [(e["where"], e["message"]) for e in rep.errors if e["rule"] == "tests-layout"]

    def py(self, body, rel=None):
        return self.layout_errors([(rel or self.RUNNER, self.HEAD + body)])

    KIT = "tests/_kit/testkit.py"

    def test_only_the_kit_reads_the_switch_and_a_docstring_passes(self):
        doc = '"""UPDATE_GOLDEN=1 rewrites goldens (only when a change is intended)."""\nMSG = "golden differs (UPDATE_GOLDEN=1 if intended)"\n'
        read = 'UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"\n'
        self.assertEqual(self.py(doc), [])                                              # a mention is not a read
        self.assertEqual(self.py(doc, rel=self.KIT), [])
        self.assertEqual(self.py(read, rel=self.KIT), [])                               # the kit reads it, in the supported form
        self.assertEqual(self.py("UPDATE = os.environ.get('UPDATE_GOLDEN') == '1'\n", rel=self.KIT), [])
        errs = self.py(read)                                                            # a test file does not, in any form
        self.assertEqual(len(errs), 1)
        self.assertIn("UPDATE_GOLDEN is read outside the test kit. Fix: compare with testkit.golden(path, actual)", errs[0][1])
        self.assertEqual(len(self.py(read, rel="tests/localazy-check-thing/group/helper.py")), 1)

    def test_other_reads_of_the_switch_are_errors(self):
        for line in ('if os.environ.get("UPDATE_GOLDEN"):\n    pass\n', 'U = os.environ["UPDATE_GOLDEN"] == "1"\n',
                     'U = os.getenv("UPDATE_GOLDEN") == "1"\n', 'U = "UPDATE_GOLDEN" in os.environ\n',
                     'U = os.environ.get("UPDATE_GOLDEN") == "0"\n', 'U = os.environ.get("REGEN_GOLDENS") == "1"\n'):
            errs = self.py(line)
            self.assertEqual(len(errs), 1, line)
            self.assertTrue(errs[0][0].startswith(self.RUNNER + ":"), errs)
            kit = self.py(line, rel=self.KIT)                                           # in the kit too: only the exact form
            self.assertEqual(len(kit), 1, line)
            self.assertTrue(kit[0][0].startswith(self.KIT + ":"), kit)
        self.assertIn("golden switch REGEN_GOLDENS", self.py('U = os.environ.get("REGEN_GOLDENS") == "1"\n')[0][1])
        self.assertIn("read in an unsupported way", self.py('U = os.environ.get("UPDATE_GOLDEN")\n', rel=self.KIT)[0][1])

    def test_switches_read_from_the_arguments_are_errors(self):
        for line in ('U = "--update" in sys.argv\n', 'import argparse\nap = argparse.ArgumentParser()\nap.add_argument("--update")\n',
                     'import argparse\nap = argparse.ArgumentParser()\nap.add_argument("--regen-goldens")\n'):
            errs = self.py(line)
            self.assertEqual(len(errs), 1, line)
            self.assertIn("read from the arguments", errs[0][1])

    def test_a_shell_runner_must_not_touch_the_switch(self):
        rel = "tests/localazy-check-thing/check.sh"
        for text, n in (('#!/usr/bin/env bash\nif [ -n "$UPDATE_GOLDEN" ]; then echo x; fi\n', 1),
                        ("#!/usr/bin/env bash\nexport UPDATE_GOLDEN=1\n", 1),
                        ("#!/usr/bin/env bash\n# UPDATE_GOLDEN=1 is read by the Python file\necho ok\n", 0),
                        ('#!/usr/bin/env bash\necho "$#" >/dev/null; export UPDATE_GOLDEN=1\n', 1),   # `$#` is not a comment
                        ("#!/usr/bin/env bash\necho ${#x}; export UPDATE_GOLDEN=1\n", 1),
                        ("#!/usr/bin/env bash\necho 'a # b' # UPDATE_GOLDEN is only named in this comment\n", 0),
                        ("#!/usr/bin/env bash\necho 'first\nsecond #'; export UPDATE_GOLDEN=1\n", 1),   # a quote across lines
                        ("#!/usr/bin/env bash\n(true)# UPDATE_GOLDEN is only named here\n", 0),          # a comment after a subshell
                        ("#!/usr/bin/env bash\necho $(true)#; export UPDATE_GOLDEN=1\n", 1)):           # `$(x)#` is one word
            errs = self.layout_errors([(rel, text)])
            self.assertEqual(len(errs), n, text)
            if errs:
                self.assertIn("a shell runner must not read or set the golden switch", errs[0][1])

    def test_the_update_alias_is_an_error_in_every_test_file(self):
        # the old `--update` alias of two runners is gone: the `in sys.argv` test and the `remove` fail anywhere
        alias = 'UPDATE = False\nif "--update" in sys.argv:\n    sys.argv.remove("--update")\n    UPDATE = True\n'
        self.assertFalse(hasattr(ls, "UPDATE_ALIAS_FILES"))
        for rel in (self.RUNNER, "tests/localazy-setup-thing/test_cases.py", "tests/localazy-check-thing/group/test_group.py"):
            errs = self.layout_errors([(rel, self.HEAD + alias)])
            self.assertEqual([m.split(" read from")[0] for _w, m in errs], ["golden switch --update"] * 2, rel)

    def test_an_old_runner_name_and_a_stray_folder_are_errors(self):
        errs = self.layout_errors([("tests/localazy-check-thing/run_tests.py", self.HEAD),
                                   ("tests/localazy-check-thing/group/run_tests.sh", "#!/bin/sh\n"),
                                   ("tests/localazy-check-thing/fixtures/app/run_tests.py", self.HEAD),   # fixture data: not read
                                   ("tests/_kit/testkit.py", self.HEAD + 'U = os.environ.get("UPDATE_GOLDEN") == "1"\n'),   # the kit reads it
                                   ("tests/helpers/x.py", self.HEAD)])
        self.assertEqual([w for w, _m in errs], ["tests/helpers", "tests/localazy-check-thing/run_tests.py",
                                                 "tests/localazy-check-thing/group/run_tests.sh"])
        self.assertIn("a folder of tests/ is _kit (the test kit) or the name of a skill", errs[0][1])
        self.assertIn("a runner of the old layout: tests/run.py runs every group of a skill", errs[1][1])

    def test_golden_folders_are_found_inside_fixtures_but_fixture_contents_are_not_read(self):
        errs = self.layout_errors([("tests/localazy-check-thing/fixtures/app/legacy.py", 'X = "REGEN_GOLDENS"\n')],
                                  dirs=["tests/localazy-check-thing/fixtures/case/golden"])
        self.assertEqual(errs, [("tests/localazy-check-thing/fixtures/case/golden",
                                 "golden output lives in a folder named expected. Fix: git mv it to expected, or give an input "
                                 "fixture another name.")])

    def test_a_file_that_does_not_parse(self):
        errs = self.py("def broken(:\n")
        self.assertEqual(len(errs), 1)
        self.assertTrue(errs[0][1].startswith("cannot parse: "))

    def test_real_repo_has_no_tests_layout_error(self):
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "tests-layout"], [])


# --- module-size: the long skill scripts are held at today's ceilings ------------------------------------------------

class ModuleSizeTests(unittest.TestCase):
    HEAD = "import sys\nsys.dont_write_bytecode = True\n"
    SCRIPT = "skills/localazy-setup-thing/scripts/tool.py"

    def module(self, lines, functions=()):
        """A module of exactly `lines` lines; `functions`: (name, lines) of top-level functions, or (class, method, lines)."""
        body = self.HEAD
        for f in functions:
            if len(f) == 2:
                body += "def %s():\n" % f[0] + "    x = 1\n" * (f[1] - 1)
            else:
                body += "class %s:\n    def %s(self):\n" % (f[0], f[1]) + "        x = 1\n" * (f[2] - 1)
        n = body.count("\n")
        self.assertLessEqual(n, lines)
        return body + "y = 2\n" * (lines - n)

    def errors(self, files, ceilings=None):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            for rel, text in files.items():
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                wr(p, text)
            if ceilings is not None:
                os.makedirs(os.path.join(r, "tools"), exist_ok=True)
                wr(os.path.join(r, "tools", "module_sizes.json"), json.dumps(dict({"limits": {"file_lines": 1000, "function_lines": 150}},
                                                                                   **ceilings)))
            rep, _ = ls.lint(r)
            return [(e["where"], e["message"]) for e in rep.errors if e["rule"] == "module-size"]

    def test_a_new_long_file_and_a_new_long_function_fail(self):
        errs = self.errors({self.SCRIPT: self.module(1001, [("long_one", 151)])}, ceilings={})
        self.assertEqual([w for w, _m in errs], [self.SCRIPT, self.SCRIPT + ":long_one"])
        self.assertIn("the file has 1,001 lines, above the limit of 1,000", errs[0][1])
        self.assertIn("the function has 151 lines, above the limit of 150", errs[1][1])
        self.assertEqual(len(self.errors({"shared/big.py": self.module(1001)})), 1)      # shared/ too; no ceiling file: default limits

    def test_exactly_at_the_limit_passes(self):
        self.assertEqual(self.errors({self.SCRIPT: self.module(1000, [("at_limit", 150), ("C", "method", 150)])}, ceilings={}), [])

    def test_a_listed_file_that_grew_fails_and_one_that_shrank_passes(self):
        ceilings = {"files": {self.SCRIPT: 1200}, "functions": {self.SCRIPT + ":C.method": 200, self.SCRIPT + ":f": 160}}
        self.assertEqual(self.errors({self.SCRIPT: self.module(1199, [("C", "method", 199), ("f", 10)])}, ceilings), [])
        self.assertEqual(self.errors({self.SCRIPT: self.module(1200, [("C", "method", 200), ("f", 160)])}, ceilings), [])
        errs = self.errors({self.SCRIPT: self.module(1201, [("C", "method", 201), ("f", 160)])}, ceilings)
        self.assertEqual([w for w, _m in errs], [self.SCRIPT, self.SCRIPT + ":C.method"])
        self.assertIn("the file grew to 1,201 lines, above its ceiling of 1,200", errs[0][1])
        self.assertIn("never raise a ceiling to get green", errs[1][1])

    def test_a_listed_entry_that_no_longer_exists_fails(self):
        errs = self.errors({self.SCRIPT: self.module(20)}, {"files": {"skills/localazy-setup-thing/scripts/gone.py": 1500},
                                                            "functions": {self.SCRIPT + ":gone": 300}})
        self.assertEqual([m.split(" is listed")[0] for _w, m in errs], ["skills/localazy-setup-thing/scripts/gone.py", self.SCRIPT + ":gone"])
        self.assertEqual(self.errors({}, {"files": {"x.py": 0}})[0][1].split(":")[0], "cannot read")

    def test_a_synced_copy_is_checked_on_its_source(self):
        big = self.module(1001)
        errs = self.errors({"shared/big.py": big, "skills/localazy-setup-thing/scripts/big.py": big}, ceilings={})
        self.assertEqual([w for w, _m in errs], ["shared/big.py"])

    def test_the_report_shows_the_slack(self):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            p = os.path.join(r, self.SCRIPT)
            os.makedirs(os.path.dirname(p))
            wr(p, self.module(1150, [("f", 170)]))
            os.makedirs(os.path.join(r, "tools"))
            wr(os.path.join(r, "tools", "module_sizes.json"), json.dumps({"files": {self.SCRIPT: 1200},
                                                                          "functions": {self.SCRIPT + ":f": 180}}))
            text = ls.module_size_report_text(r)
            self.assertRegex(text, r"(?m)^skills/localazy-setup-thing/scripts/tool\.py +1,200 +1,150 +50$")
            self.assertRegex(text, r"(?m)^skills/localazy-setup-thing/scripts/tool\.py:f +180 +170 +10$")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(ls.main(["--root", r, "--report", "module-sizes", "--format", "json"]), 0)
            rows = json.loads(buf.getvalue())["rows"]
            self.assertEqual([(x["name"], x["ceiling"] - x["lines"]) for x in rows], [(self.SCRIPT, 50), (self.SCRIPT + ":f", 10)])

    def test_real_repo_holds_its_ceilings(self):
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "module-size"], [])
        _limits, rows, problems = ls.module_size_facts(ROOT)
        self.assertEqual(problems, [])
        self.assertTrue(all(r["ceiling"] is not None and r["lines"] is not None and r["lines"] <= r["ceiling"] for r in rows), rows)


# --- no-tests-in-skill: a skill folder holds only what an agent uses --------------------------------------------------

class NoTestsInSkillTests(unittest.TestCase):
    def errors(self, files, dirs=()):
        with tempfile.TemporaryDirectory() as r:
            build(r)
            for rel, text in files:
                p = os.path.join(r, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                wr(p, text)
            for rel in dirs:
                os.makedirs(os.path.join(r, rel), exist_ok=True)
            rep, _ = ls.lint(r)
            return [(e["where"], e["message"]) for e in rep.errors if e["rule"] == "no-tests-in-skill"]

    def test_a_tests_folder_in_a_skill_is_an_error(self):
        errs = self.errors([], dirs=["skills/localazy-check-thing/tests"])
        self.assertEqual([w for w, _m in errs], ["skills/localazy-check-thing/tests"])
        self.assertIn("the tests live in tests/localazy-check-thing/", errs[0][1])
        self.assertEqual(self.errors([], dirs=["tests/localazy-check-thing", "skills/localazy-check-thing/references/tests-notes"]), [])

    def test_a_backticked_tests_path_in_a_skill_md_or_a_reference_is_an_error(self):
        errs = self.errors([("skills/localazy-check-thing/references/r.md", "Run `python3 tests/run_tests.py` first.\n"
                                                                             "See `tests/fixtures/x.json` and `(tests/expected/)`.\n"
                                                                             "Keys under tests/, fixtures/ and docs/ are fake.\n"),
                            ("skills/localazy-check-thing/references/sub/deep.md", "`a` then `tests/x.md`\n")])
        self.assertEqual([w for w, _m in errs], ["skills/localazy-check-thing/references/r.md:1",
                                                 "skills/localazy-check-thing/references/r.md:2",
                                                 "skills/localazy-check-thing/references/r.md:2",
                                                 "skills/localazy-check-thing/references/sub/deep.md:1"])
        self.assertIn("`python3 tests/run_tests.py` points at a test file, which is never installed", errs[0][1])
        self.assertEqual(self.errors([("skills/localazy-check-thing/references/r.md", "`unittests/x.py`, `my-tests/a` and `--include-tests`\n")]), [])

    def test_a_skill_md_counts_too(self):
        self.assertEqual(self.errors([]), [])                 # the base skill set is clean
        with tempfile.TemporaryDirectory() as r:
            build(r, extras={"localazy-check-thing": "\n\n- `tests/run_tests.py`: the tests.\n"})
            rep, _ = ls.lint(r)
            self.assertEqual([e["where"].split(":")[0] for e in rep.errors if e["rule"] == "no-tests-in-skill"],
                             ["skills/localazy-check-thing/SKILL.md"])

    def test_a_script_that_imports_the_test_kit_is_an_error(self):
        # a test that imports the module in the kit's interpreter would pass, the installed script would not
        errs = self.errors([("skills/localazy-check-thing/scripts/score.py", "import os\nimport testkit\n"),
                            ("skills/localazy-check-thing/scripts/lazy.py", "def f():\n    from fixture_tree import restore\n"),
                            ("skills/localazy-check-thing/scripts/ok.py", "import os\nfrom . import sibling\nimport testing\n")])
        self.assertEqual([w for w, _m in errs], ["skills/localazy-check-thing/scripts/lazy.py:2",
                                                 "skills/localazy-check-thing/scripts/score.py:2"])
        self.assertIn("imports testkit of the test kit", errs[1][1])

    def test_real_repo_has_no_tests_in_a_skill(self):
        rep, _ = ls.lint(ROOT)
        self.assertEqual([e for e in rep.errors if e["rule"] == "no-tests-in-skill"], [])


if __name__ == "__main__":
    unittest.main()
