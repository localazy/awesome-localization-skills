"""Tests for tools/skillmd.py, the one frontmatter parser, and for the wrappers that the tools keep (stdlib only)."""
import sys
sys.dont_write_bytecode = True
import glob
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load(name):
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sm = load("skillmd")
ls = load("lint_skillset")
vs = load("validate_skills")
cm = load("check_manifests")

def catalog_skill_files():
    import json
    with open(os.path.join(ROOT, "skills", "catalog.json"), encoding="utf-8") as fh:
        return [os.path.join(ROOT, "skills", s["name"], "SKILL.md") for s in json.load(fh)["skills"]]


WELL_FORMED = ("---\nname: a\ndescription: x\n---\nbody\n", "---\nname: a\n---", "---\n---\nbody\n", "---\nname: a\n---\n",
               "---\nname: a\n---\nx\n---\ny\n")
REAL = sorted(glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")))     # every SKILL.md on disk


def rd(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


class Split(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(sm.split("---\nname: a\n---\nbody\n"), ("name: a\n", "---\n", "body\n", None))
        self.assertEqual(sm.split("name: a\n"), (None, None, "name: a\n", "no frontmatter"))
        self.assertEqual(sm.split("---\nname: a\nbody\n"), (None, None, "---\nname: a\nbody\n", "frontmatter not closed"))
        self.assertEqual(sm.split("---\nname: a\n---"), ("name: a\n", "---", "", None))          # the closing line at the end
        self.assertEqual(sm.split("---\n---\nbody\n"), ("", "---\n", "body\n", None))            # empty frontmatter
        self.assertEqual(sm.split("---\nname: a\n---\nx\n---\ny\n"), ("name: a\n", "---\n", "x\n---\ny\n", None))  # the first closes
        self.assertEqual(sm.split("---\nname: a\n---x\n")[3], "frontmatter not closed")         # `---x` does not close

    def test_identity_for_every_real_skill_and_every_well_formed_input(self):
        self.assertEqual(sorted(catalog_skill_files()), REAL)          # the catalog's skills, each with its SKILL.md
        for text in [rd(p) for p in REAL] + list(WELL_FORMED):
            head, closer, body, error = sm.split(text)
            self.assertIsNone(error, text[:40])
            self.assertEqual("---\n" + head + closer + body, text)


class Parse(unittest.TestCase):
    def test_values(self):
        head = ("plain:   a value  \n"
                'dq: "say \\"hi\\" and \\\\ back"\n'
                "sq: 'it''s'\n"
                "quoted_colon: \"a: b\"\n"
                "folded: >\n  one\n  two\n\n  three\n"
                "folded_strip: >-\n  four\n  five\n"
                "literal: |\n  six\n  seven\n"
                "literal_strip: |-\n  eight\n"
                "not a key line\n"
                "rep: first\nrep: last\n")
        self.assertEqual(sm.parse(head), {
            "plain": "a value", "dq": 'say "hi" and \\ back', "sq": "it's", "quoted_colon": "a: b", "folded": "one two three",
            "folded_strip": "four five", "literal": "six\nseven", "literal_strip": "eight", "rep": "last"})

    def test_keys_in_file_order(self):
        self.assertEqual(sm.keys("b: 1\na: 2\n_x: 3\n9lives: 4\n-extra: 7\nb: 5\n  indented: 6\n- item: 8\n"),
                         ["b", "a", "_x", "9lives", "-extra"])

    def test_load(self):
        self.assertEqual(sm.load("---\nname: a\n---\nbody\n"), ({"name": "a"}, "body\n", None))
        self.assertEqual(sm.load("body\n"), (None, "body\n", "no frontmatter"))


class Wrappers(unittest.TestCase):
    def test_the_three_wrappers_agree_on_every_real_skill(self):
        for path in REAL:
            name = os.path.basename(os.path.dirname(path))
            text = rd(path)
            lname, ldesc, _rest = ls.frontmatter(text)
            data, error = vs.parse_frontmatter(text)
            head, whole = cm.frontmatter(path)
            self.assertIsNone(error, name)
            self.assertEqual(whole, text)
            self.assertEqual((lname, ldesc), (data["name"], data["description"]), name)
            self.assertEqual(ls.frontmatter_field(text, "name"), lname, name)
            self.assertEqual(sm.parse(head)["description"], ldesc, name)
            self.assertEqual(lname, name)

    def test_the_known_differences(self):
        long_desc = "Checks the thing and reports what it found. " * 12
        folded = "---\nname: a\ndescription: >-\n  " + long_desc.strip().replace(". ", ".\n  ") + "\n---\nbody\n"
        _n, desc, _r = ls.frontmatter(folded)
        self.assertEqual(desc, long_desc.strip())                       # 1. a block scalar is read, so the length check sees text
        rep = ls.Report()
        ls.check_description("a", desc, {"a"}, rep)
        self.assertFalse([e for e in rep.errors if "characters" in e["message"]])
        with tempfile.TemporaryDirectory() as r:                       # 2. a description: line in the body is not read
            os.makedirs(os.path.join(r, "skills", "x"))
            with open(os.path.join(r, "skills", "x", "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\nname: x\n---\n\ndescription: not this\n")
            with open(os.path.join(r, "skills", "x", "SKILL.md"), encoding="utf-8") as fh:
                self.assertIsNone(ls.frontmatter(fh.read())[1])
            with open(os.path.join(r, "skills", "x", "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\nname: x\n---")                          # 4. ends right after the closing line
            self.assertEqual(cm.frontmatter(os.path.join(r, "skills", "x", "SKILL.md")), ("name: x", "---\nname: x\n---"))
        self.assertEqual(vs.parse_frontmatter("---x\nname: a\n---\n"), (None, "no frontmatter"))   # 3. `---x` is no opening

    def test_wrapper_return_values(self):
        good, none, unclosed = "---\nname: a\ndescription: d\n---\nbody\n", "body\n", "---\nname: a\nbody\n"
        self.assertEqual(ls.frontmatter(good), ("a", "d", "\nbody\n"))
        self.assertTrue(ls.frontmatter(good)[2].startswith("\n"))
        self.assertEqual(ls.frontmatter(none), (None, None, none))
        self.assertEqual(ls.frontmatter(unclosed), (None, None, unclosed))
        self.assertEqual(ls.frontmatter_field(good, "description"), "d")
        self.assertIsNone(ls.frontmatter_field(good, "license"))
        self.assertIsNone(ls.frontmatter_field(none, "name"))
        self.assertIsNone(ls.frontmatter_field(unclosed, "name"))
        self.assertEqual(vs.parse_frontmatter(good), ({"name": "a", "description": "d"}, None))
        self.assertEqual(vs.parse_frontmatter(none), (None, "no frontmatter"))
        self.assertEqual(vs.parse_frontmatter(unclosed), (None, "frontmatter not closed"))
        with tempfile.TemporaryDirectory() as r:
            for text, want in ((good, ("name: a\ndescription: d", good)), (none, (None, none)), (unclosed, (None, unclosed))):
                p = os.path.join(r, "SKILL.md")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(text)
                self.assertEqual(cm.frontmatter(p), want)

    def test_the_manifest_fallback_still_reports_digit_and_underscore_keys(self):
        with tempfile.TemporaryDirectory() as r:
            os.makedirs(os.path.join(r, "skills", "s"))
            with open(os.path.join(r, "skills", "s", "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\nname: s\ndescription: d\n_x: 1\n9lives: 1\n-extra: accepted\n---\nbody\n")
            saved_root, saved_yaml = cm.ROOT, sys.modules.get("yaml", "absent")
            sys.modules["yaml"] = None                                  # `import yaml` raises ImportError: the stdlib fallback runs
            cm.ROOT = r
            del cm.errors[:]
            try:
                cm.check_frontmatter("s")
                found = list(cm.errors)
            finally:
                cm.ROOT = saved_root
                del cm.errors[:]
                if saved_yaml == "absent":
                    del sys.modules["yaml"]
                else:
                    sys.modules["yaml"] = saved_yaml
        self.assertEqual(len(found), 1, found)
        self.assertIn("non-standard frontmatter keys", found[0])
        self.assertIn("'9lives'", found[0])
        self.assertIn("'_x'", found[0])
        self.assertIn("'-extra'", found[0])


if __name__ == "__main__":
    unittest.main()
