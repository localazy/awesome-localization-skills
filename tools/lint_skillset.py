#!/usr/bin/env python3
"""Lint the skill set against skills/catalog.json (the source of truth for names, safety class, stages and hand-offs).

  python3 tools/lint_skillset.py                  # report; exit 1 on any error (warnings never fail)
  python3 tools/lint_skillset.py --strict         # warnings also fail
  python3 tools/lint_skillset.py --strict --strict-except size   # the gate: warnings fail, except those of the named rule(s)
  python3 tools/lint_skillset.py --report sizes [--format json]  # the size table only (no other rule runs); exit 0
  python3 tools/lint_skillset.py --report module-sizes [--format json]   # the module and function ceilings and their slack
  python3 tools/lint_skillset.py --write-lines    # rewrite the status (`Stage:` or `Mode:`) and `Next:` lines of every SKILL.md
  python3 tools/lint_skillset.py --format json

Errors (exit 1)
  naming      name is `<family>-<verb>-<object>` with a verb from the closed list in the catalog (two documented
              exceptions: names in `verb_only_names`), directory == frontmatter name == catalog name, at most 64 characters
  catalog     every skill directory is in the catalog and every catalog entry has a directory; fields agree with the
              name; stages are known states (a catalog without `states` knows none); hand-offs resolve and are not
              self-references; mode is valid
  mode        a read-only verb implies `read-only`; the status line of the SKILL.md agrees with the catalog: `Stage: ... |
              Mode: ... | Needs: ...` when the catalog has `states`, else `Mode: ... | Needs: ...` (and no `Stage:` line)
  next        the SKILL.md has a `Next:` line and its backticked skills are exactly the catalog hand-offs
  references  every skill name written in backticks (or after "use") resolves; a token that looks like a skill name
              (family and a known verb) but is not in the catalog is stale; `not_skill_tokens` is the allow-list
  concerns    the health-sweep `concerns` section of the catalog (optional, but valid when present): unique ids `C<n>`,
              a name, a probe, a severity rule and a `report` checklist, a list of owner skills (empty only when the concern
              carries a non-empty `advice` sentence: no skill in the set owns it), every owner exists, is not the router and
              is a direct hand-off of the router, a skill's `sweeps` list agrees with the concerns that name it; with a
              `router`, the router's generated `references/routes.json` must exist and carry the same concerns, every field
              compared (name, probe, severity_rule, report, must_state, owners, advice); its ready `commands` name a script
              that exists in a concern owner and only flags that script's source spells
  standalone  no `../<skill>/` path in a skill's SKILL.md, references or scripts (a skill is installed alone; the tests in
              tests/<skill>/ may cross-check siblings because they skip when the sibling is absent)
  description the description formula: opens with a third-person verb (not "Use"/"When"), at least 3 quoted triggers,
              450 to 660 characters (hard cap 1024), a `Not for ... (use <skill>)` clause whose targets resolve, and a mode
              sentence that agrees with the catalog mode (read-only: "Read-only" / "never writes"; writes: "Asks before writing")
  reachability  only when the catalog has the keys `router` and `states` (the lifecycle model): the catalog names a router,
              the router is in the catalog, and every skill is reachable from it through hand-offs
  state-coverage  only when the catalog has the keys `router` and `states`: every state has at least one primary owner
  read-only   a read-only skill's scripts contain no HTTP write-method literal (POST, PUT, DELETE, PATCH)
  readme      README.md names every skill (and no unknown one) in its catalog tables
  journey     when the catalog has `journey` (the five stages of the localization journey): `stages` has exactly the keys "1" to "5";
              `state_stage` maps every state and nothing else, `concern_stage` every concern id and nothing else, each to
              1..5; every skill has an integer `journey_stage` 1..5, or 0 for the router only; an `i18n-*` skill has 1, 2 or 3
  generated   when the catalog has `bundles`: every skill has a `bundle` that exists, every bundle has a skill, `readme_order`
              lists every skill exactly once per family, every skill has a one-line `summary` (inputs of the generated README parts)
  compatibility  a skill with a scripts/ folder declares `compatibility:` in its frontmatter (1 to 500 characters)
              that names "Python 3.9" and, when the catalog `needs` include cli, the "Localazy CLI"; its SKILL.md points
              at references/no-python-fallback.md (the byte-identical copy itself is checked by tools/sync_shared.py)
  bytecode    every Python script of a skill (scripts/), of tests/ (without fixtures/ and expected/), of shared/ and of tools/ sets
              `sys.dont_write_bytecode = True` as a top-level statement before any `sys.path` change and before any import
              of a sibling module (`python3 -I` ignores PYTHONDONTWRITEBYTECODE, so a run would write __pycache__ into the
              skill folder); a stray __pycache__ or .pyc under skills/, shared/ or tests/ is an error too
  ask-first   every SKILL.md has an `## Ask first` section that contains an `If you cannot ask` paragraph (the non-interactive
              path: state the assumption and carry on); in a skill whose catalog mode is `writes-after-confirm` that paragraph
              must also say that without an answer nothing is written (a "do not ... write/push/upload/..." sentence)
  script-flags  a command that names one of the skills' own Python scripts (in a SKILL.md, a reference, a script's `also run:`
              text) may only use `--flags` that script spells; the router's ready commands are also checked against the
              script's real `--help` output (a flag renamed in argparse fails here, not in a user's terminal)
  mcp-tools   when shared/mcp-tools.json exists (the hosted Localazy MCP server's tools): every name in a skill's `mcp_tools`
              (tools it calls) and `mcp_mentions` (tools it only names) is a listed tool and in at most one of the two; every
              backticked `localazy_<name>` in a skill's .md files (references/mcp-usage.md and references/mcp-scenarios.md
              excepted) is in one of the two or in the catalog's `not_mcp_tool_tokens`; a read-only skill calls only
              tools of kind read; a skill with `mcp_tools` lists `localazy_projects`, has a one-line `mcp_fallback`, names
              references/mcp-usage.md in its SKILL.md and has references/mcp-path.md; a write or destructive tool needs
              references/mcp-scenarios.md, named in the SKILL.md; a tool that spends credits needs a `## Credits` section in
              references/mcp-path.md
  fixtures-tracked  no file or folder under tests/<skill>/ has a name that the root .gitignore matches (the cache patterns
              of FIXTURE_CACHE_PATTERNS excepted): such a fixture never reaches git, so a clean clone fails or, worse, a test
              passes vacuously. Checked by name, without git; the message proposes the encoded name (`_fx_<name>`, or
              `_fx_<name>.fx` when that is still matched) that tests/_kit/fixture_tree.py restores in the test's temp copy
  size        a SKILL.md above 32,000 bytes (the whole file, frontmatter included)
  module-size a Python file of skills/*/scripts/ or shared/ above 1,000 lines, or a function in one above 150 lines (lines from
              `def` to its last line, nested functions and methods included under their dotted name), must be listed in
              tools/module_sizes.json and may not be larger than its entry; a listed file or function that no longer exists
              fails too (remove the entry). A synced copy is checked on its source in shared/. `--report module-sizes` shows
              each entry with its size now and the slack
  exec-bit    every *.py and *.sh under skills/*/scripts, tests/ (not fixtures/, expected/, node_modules/), shared/ and
              tools/: a file with a shebang (`#!`) is executable, a file without one is not (it is imported, not run); a synced
              copy whose bit differs from shared/<name> is fixed by tools/sync_shared.py --write. "Executable" is the owner's
              execute bit, the one Git records (0654 is 100644 in Git). Read from the file system; skipped on Windows
  tests-layout  the tests live in tests/: a folder there is _kit (the test kit) or the name of a skill; no file under
              tests/<skill>/ is named run_tests.* (tests/run.py is the one runner); one golden switch, read in one place:
              testkit.golden() in tests/_kit/testkit.py reads it as `os.environ.get("UPDATE_GOLDEN") == "1"` and a Python file
              under tests/<skill>/ never reads it (the name as a whole string constant is a read; a help text or a message
              that only mentions it is fine); another switch name such as REGEN_GOLDENS, or a switch flag such as `--update`
              in the arguments, is an error everywhere under tests/; a shell script there does not touch the switch; no folder under tests/<skill>/ is named golden or goldens (golden output
              lives in a folder named expected)
  no-tests-in-skill  a skill folder holds only what an agent uses: no folder skills/<name>/tests, no backticked path that
              starts with `tests/` in a SKILL.md or a reference (the tests are never installed, so a shipped file must not
              point at them), and no Python file under scripts/ imports a module of the test kit (tests/_kit/*.py, or
              `_kit` itself), anywhere in the file: a test that imports such a module in the kit's interpreter would pass
              while the installed script fails
Warnings (printed, exit 0 unless --strict). Most are heuristics that can be wrong
  description   no quoted trigger without the word "localazy" (the formula asks for one bare phrasing)
  read-only-writes  a read-only skill's SKILL.md mentions a write command (text heuristic, often a hand-off sentence)
  state-coverage    a state with more than 3 primary owners (overlap alarm; a design judgement, not a defect); with the rule
  budget        the sum of description lengths is above 24000 characters
  size          a SKILL.md above 20,000 bytes; a reference (any *.md under skills/<name>/references/) above 100 lines without a
                contents list (a label line `## Contents`, `**Contents**` or `Contents:` in its first 30 lines with a list entry
                in the next 3 non-empty lines). A synced copy (tools/sync_shared.py) is reported once, on its source, with the
                number of copies; a copy that has drifted is reported as its own file

--strict makes warnings fail; --strict-except RULE (repeatable, only with --strict) keeps the warnings of that rule printed but
not failing. Exit codes: 0 clean (warnings allowed), 1 errors, 2 usage error.
"""
import argparse
import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import sync_shared  # noqa: E402  (the sync's own map of copies: rule `size` reports a synced copy once, on its source)
import skillmd  # noqa: E402  (the one frontmatter parser)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME_RX = re.compile(r"^(?P<family>[a-z0-9]+)-(?P<verb>[a-z]+)(?:-(?P<object>[a-z0-9]+(?:-[a-z0-9]+){0,2}))?$")
TOKEN_RX = re.compile(r"(?<![\w./-])((?:localazy|i18n)-[a-z][a-z0-9]*(?:-[a-z0-9]+)*)(?![\w-])")
BACKTICK_RX = re.compile(r"`((?:localazy|i18n)-[a-z][a-z0-9-]*)`")
USE_RX = re.compile(r"\((?:use|then use) ((?:localazy|i18n)-[a-z][a-z0-9-]*)\)")
SIBLING_PATH_RX = re.compile(r"\.\./((?:localazy|i18n)-[a-z][a-z0-9-]*)/")
STAGE_LINE_RX = re.compile(r"^Stage: (?P<stage>[^|]+?) \| Mode: (?P<mode>[^|]+?) \| Needs: (?P<needs>.+?)[ \t]*$", re.M)
MODE_LINE_RX = re.compile(r"^Mode: (?P<mode>[^|]+?) \| Needs: (?P<needs>.+?)[ \t]*$", re.M)     # the status line without states
STAGE_VAL_RX = re.compile(r"^(?P<main>utility|[a-m](?:, [a-m])*)(?: \(also (?P<also>[a-m](?:, [a-m])*)\))?$")
NEXT_RX = re.compile(r"^Next: (.*)$", re.M)
MODE_TEXT = {"read-only": "reads only", "writes-after-confirm": "writes after an explicit yes"}
NEEDS_TEXT = {"cli": "CLI", "rest": "REST", "files": "files"}
TEXT_EXT = (".md", ".json", ".py", ".sh", ".txt", ".yml", ".yaml")
# write-looking strings in a read-only skill (heuristic, warn only)
WRITE_SCRIPT_RX = re.compile(r"""["'](POST|PUT|DELETE|PATCH)["']""")
WRITE_TEXT_RXS = (
    (re.compile(r"localazy\s+upload(?![^\n]*\s-s\b)(?![^\n]*simulat)"), "a real `localazy upload` (without -s)"),
    (re.compile(r"localazy\s+tag\s+(?:-\w\s+\S+\s+)*(?:publish|promote|merge|delete)"), "a `localazy tag` write"),
    (re.compile(r"localazy\s+batch\s+(?:translate|tm|approve)"), "a `localazy batch` run"),
)


def err_warn():
    return [], []


class Report:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, rule, where, msg):
        self.errors.append({"severity": "error", "rule": rule, "where": where, "message": msg})

    def warn(self, rule, where, msg):
        self.warnings.append({"severity": "warning", "rule": rule, "where": where, "message": msg})


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter(text):
    """Return (name, description, rest), read by tools/skillmd.py. `rest` is the text after the closing `---`, with the newline
    that ends that line. Without frontmatter, or when it is not closed: (None, None, text)."""
    head, closer, body, error = skillmd.split(text)
    if error:
        return None, None, text
    fields = skillmd.parse(head)
    return fields.get("name"), fields.get("description"), closer[3:] + body


def frontmatter_field(text, key):
    """The value of a frontmatter key (unquoted; a block scalar is read), or None."""
    head, _closer, _body, error = skillmd.split(text)
    if error:
        return None
    return skillmd.parse(head).get(key)


def check_compatibility(sd, n, s, text, rep):
    """Skills that ship scripts must declare the Python floor (and the CLI when the catalog says they need it)."""
    if not os.path.isdir(os.path.join(sd, "scripts")):
        return
    where = "skills/%s/SKILL.md" % n
    compat = frontmatter_field(text, "compatibility")
    if not compat:
        rep.error("compatibility", where, "skill has scripts/ but no `compatibility:` frontmatter (say Python 3.9+, stdlib only)")
    else:
        if len(compat) > 500:
            rep.error("compatibility", where, "compatibility is %d characters (limit 500)" % len(compat))
        if "Python 3.9" not in compat:
            rep.error("compatibility", where, "compatibility does not mention 'Python 3.9' (the declared floor)")
        if "cli" in s["needs"] and "Localazy CLI" not in compat:
            rep.error("compatibility", where, "catalog needs include cli but compatibility does not mention the 'Localazy CLI'")
    if "references/no-python-fallback.md" not in text:
        rep.error("compatibility", where, "SKILL.md does not point at references/no-python-fallback.md")


def load_catalog(root):
    path = os.path.join(root, "skills", "catalog.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def stage_text(entry):
    main = ", ".join(entry.get("stages") or []) or "utility"
    also = ", ".join(entry.get("also_stages") or [])
    return main + (" (also %s)" % also if also else "")


def expected_line(entry, staged=True):
    """The status line of a SKILL.md: `Stage: ... | Mode: ... | Needs: ...`, or without the stage when the catalog has no
    `states` (staged False)."""
    tail = "Mode: %s | Needs: %s" % (MODE_TEXT[entry["mode"]], ", ".join(NEEDS_TEXT[n] for n in entry["needs"]))
    return ("Stage: %s | %s" % (stage_text(entry), tail)) if staged else tail


def is_staged(cat):
    """True when the catalog models lifecycle states: the status lines then carry `Stage:`."""
    return "states" in cat


def expected_next(entry):
    parts = ["`%s` when %s" % (h["skill"], h["when"]) for h in entry["handoffs"]]
    return "Next: " + "; ".join(parts) + "."


def iter_text_files(skill_dir):
    for dp, dn, fn in os.walk(skill_dir):
        dn[:] = [d for d in dn if d != "__pycache__"]
        for f in fn:
            if f.endswith(TEXT_EXT):
                yield os.path.join(dp, f)


def check_catalog_shape(cat, rep):
    names = [s["name"] for s in cat["skills"]]
    for n in {x for x in names if names.count(x) > 1}:
        rep.error("catalog", "skills/catalog.json", "duplicate entry %s" % n)
    states = set(cat.get("states") or {})
    read_only = set(cat["verbs"]["read-only"])
    may_write = set(cat["verbs"]["may-write"])
    for v in sorted(read_only & may_write):
        rep.error("catalog", "skills/catalog.json", "verb %s is in both lists" % v)
    for s in cat["skills"]:
        n = s["name"]
        m = NAME_RX.match(n)
        if len(n) > 64:
            rep.error("naming", n, "name longer than 64 characters")
        if not m:
            rep.error("naming", n, "name does not match <family>-<verb>-<object>")
            continue
        if m.group("family") not in cat["families"]:
            rep.error("naming", n, "family %r is not one of %s" % (m.group("family"), cat["families"]))
        verb = m.group("verb")
        if verb not in read_only and verb not in may_write:
            rep.error("naming", n, "verb %r is not in the closed verb list (catalog.json verbs)" % verb)
        if not m.group("object") and n not in cat.get("verb_only_names", []):
            rep.error("naming", n, "name has no object (only names in verb_only_names may be verb-only)")
        if s.get("family") != m.group("family") or s.get("verb") != verb or s.get("object", "") != (m.group("object") or ""):
            rep.error("catalog", n, "family/verb/object fields do not match the name")
        if " and " in n.replace("-", " ") or "-and-" in n:
            rep.error("naming", n, "a name with 'and' means two skills")
        if s["mode"] not in MODE_TEXT:
            rep.error("catalog", n, "mode must be read-only or writes-after-confirm")
        if verb in read_only and s["mode"] != "read-only":
            rep.error("mode", n, "verb %r is a read-only verb but the catalog mode is %s" % (verb, s["mode"]))
        for key in ("stages", "also_stages"):
            for st in s.get(key) or []:
                if st not in states:
                    rep.error("catalog", n, "%s: unknown state %r" % (key, st))
        for nd in s["needs"]:
            if nd not in NEEDS_TEXT:
                rep.error("catalog", n, "needs: unknown value %r" % nd)
        if not s["needs"]:
            rep.error("catalog", n, "needs must not be empty")
        for h in s["handoffs"]:
            if h["skill"] not in names:
                rep.error("catalog", n, "hand-off to unknown skill %s" % h["skill"])
            if h["skill"] == n:
                rep.error("catalog", n, "hand-off to itself")
            if not h.get("when"):
                rep.error("catalog", n, "hand-off to %s has no condition" % h["skill"])
        if not s["handoffs"]:
            rep.error("catalog", n, "a skill needs at least one hand-off (its `Next:` line)")


JOURNEY_STAGES = ("1", "2", "3", "4", "5")


def _stage_value(v, allow_zero=False):
    return isinstance(v, int) and not isinstance(v, bool) and (1 <= v <= 5 or (allow_zero and v == 0))


def check_journey(cat, rep):
    """The five journey stages: the catalog `journey` section and each skill's `journey_stage`."""
    if "journey" not in cat:
        return
    where = "skills/catalog.json"
    j = cat["journey"]
    if not isinstance(j, dict):
        rep.error("journey", where, "`journey` must be an object with `stages`, `state_stage` and `concern_stage`")
        return
    stages = j.get("stages")
    if not isinstance(stages, dict) or sorted(stages) != list(JOURNEY_STAGES) or not all(isinstance(v, str) and v.strip() for v in stages.values()):
        rep.error("journey", where, "journey.stages must have exactly the keys \"1\" to \"5\", each with a name")
    for key, want, what in (("state_stage", set(cat.get("states", {})), "state"),
                            ("concern_stage", {c.get("id") for c in cat.get("concerns", []) if isinstance(c, dict)}, "concern")):
        m = j.get(key)
        if not isinstance(m, dict):
            rep.error("journey", where, "journey.%s must map every %s to a stage 1 to 5" % (key, what))
            continue
        for k in sorted(want - set(m)):
            rep.error("journey", where, "journey.%s has no stage for %s %s" % (key, what, k))
        for k in sorted(set(m) - want):
            rep.error("journey", where, "journey.%s names unknown %s %s" % (key, what, k))
        for k, v in sorted(m.items()):
            if not _stage_value(v):
                rep.error("journey", where, "journey.%s[%s] is %r (a stage 1 to 5)" % (key, k, v))
    router = cat.get("router")
    for s in cat["skills"]:
        n = s["name"]
        if "journey_stage" not in s:
            rep.error("journey", n, "no `journey_stage` (1 to 5, the journey stage; 0 only for the router)")
            continue
        v = s["journey_stage"]
        if not _stage_value(v, allow_zero=True):
            rep.error("journey", n, "journey_stage %r is not an integer from 1 to 5" % (v,))
        elif v == 0 and n != router:
            rep.error("journey", n, "journey_stage 0 (every stage) is reserved for the router %s" % router)
        elif n.startswith("i18n-") and v not in (1, 2, 3):
            rep.error("journey", n, "an i18n-* skill belongs to stage 1, 2 or 3 (vendor-neutral output), not %d" % v)


def check_generated_inputs(cat, rep):
    """Fields that become README tables, bundles and manifests (only when the catalog has `bundles`)."""
    if "bundles" not in cat:
        return
    where = "skills/catalog.json"
    bnames = [b.get("name") for b in cat["bundles"]]
    for b in cat["bundles"]:
        if not b.get("name") or not b.get("description") or not b.get("tags"):
            rep.error("generated", where, "bundle %r needs name, description and tags" % b.get("name"))
    for n in {x for x in bnames if bnames.count(x) > 1}:
        rep.error("generated", where, "bundle %s is listed twice" % n)
    used = set()
    for s in cat["skills"]:
        b = s.get("bundle")
        if b not in bnames:
            rep.error("generated", s["name"], "bundle %r is not one of the catalog bundles %s" % (b, bnames))
        used.add(b)
        summ = s.get("summary", "")
        if not summ or "|" in summ or "\n" in summ:
            rep.error("generated", s["name"], "needs a one-line `summary` without '|' (the README table cell)")
    for b in bnames:
        if b not in used:
            rep.error("generated", where, "bundle %s has no skill" % b)
    order = cat.get("readme_order", {})
    for fam in cat["families"]:
        want = sorted(s["name"] for s in cat["skills"] if s["family"] == fam)
        got = order.get(fam, [])
        if sorted(got) != want or len(got) != len(set(got)):
            rep.error("generated", where, "readme_order[%s] must list every %s skill exactly once" % (fam, fam))


def check_skill(root, cat, s, rep, all_names, not_tokens):
    n = s["name"]
    sd = os.path.join(root, "skills", n)
    md = os.path.join(sd, "SKILL.md")
    if not os.path.isfile(md):
        rep.error("catalog", n, "catalog entry has no skills/%s/SKILL.md" % n)
        return None
    text = read(md)
    fm_name, desc, body = frontmatter(text)
    if fm_name != n:
        rep.error("naming", n, "frontmatter name %r differs from the directory/catalog name" % fm_name)
    if not desc:
        rep.error("description", n, "no frontmatter description")
    else:
        if len(desc) > 1024:
            rep.error("description", n, "description is %d characters (limit 1024)" % len(desc))
        check_description(n, desc, all_names, rep, s["mode"])
    check_compatibility(sd, n, s, text, rep)
    check_status_line(n, s, body, is_staged(cat), rep)
    check_ask_first(n, s, body, rep)
    # Next line
    nxt = NEXT_RX.search(body)
    if not nxt:
        rep.error("next", n, "no `Next:` line")
    else:
        targets = re.findall(r"`((?:localazy|i18n)-[a-z][a-z0-9-]*)`", nxt.group(1))
        for t in targets:
            if t not in all_names:
                rep.error("next", n, "Next: names unknown skill %s" % t)
        if sorted(targets) != sorted(h["skill"] for h in s["handoffs"]):
            rep.error("next", n, "Next: targets differ from the catalog hand-offs (run tools/lint_skillset.py --write-lines)")
    # references, standalone, read-only writes
    for path in iter_text_files(sd):
        rel = os.path.relpath(path, root)
        try:
            content = read(path)
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(content.splitlines(), 1):
            for t in set(BACKTICK_RX.findall(line)) | set(USE_RX.findall(line)):
                if t not in all_names and t not in not_tokens:
                    rep.error("references", "%s:%d" % (rel, i), "`%s` is not a skill in the catalog" % t)
            for t in TOKEN_RX.findall(line):
                mm = NAME_RX.match(t)
                if (mm and mm.group("verb") in cat_verbs(cat) and t not in all_names and t not in not_tokens
                        and not any(t.startswith(x + "-") for x in all_names)):
                    rep.error("references", "%s:%d" % (rel, i), "%s looks like a skill name but is not in the catalog (stale after a rename?)" % t)
            for sib in SIBLING_PATH_RX.findall(line):
                rep.error("standalone", "%s:%d" % (rel, i), "path into sibling skill %s (a skill is installed alone; vendor the file or name the skill)" % sib)
    if s["mode"] == "read-only":
        check_read_only(root, sd, s, rep)
    return desc


def check_status_line(n, s, body, staged, rep):
    """Rule `mode`: the `Stage: ... | Mode: ... | Needs: ...` line (catalog with `states`) or the `Mode: ... | Needs: ...` line
    (catalog without) agrees with the catalog."""
    want = expected_line(s, staged)
    if staged:
        m = STAGE_LINE_RX.search(body)
        if not m:
            rep.error("mode", n, "no `Stage: ... | Mode: ... | Needs: ...` line")
            return
        if m.group(0).strip() != want:
            rep.error("mode", n, "Stage/Mode/Needs line differs from the catalog (want: %s)" % want)
        if not STAGE_VAL_RX.match(m.group("stage").strip()):
            rep.error("mode", n, "Stage value %r is not parseable" % m.group("stage"))
        return
    if STAGE_LINE_RX.search(body):
        rep.error("mode", n, "a `Stage:` line, but the catalog has no `states` (want: %s; run tools/lint_skillset.py --write-lines)" % want)
        return
    m = MODE_LINE_RX.search(body)
    if not m:
        rep.error("mode", n, "no `Mode: ... | Needs: ...` line")
    elif m.group(0).strip() != want:
        rep.error("mode", n, "Mode/Needs line differs from the catalog (want: %s)" % want)


ASK_SECTION_RX = re.compile(r"^## Ask first[ \t]*\n(.*?)(?=^## |\Z)", re.S | re.M)
CANNOT_ASK_RX = re.compile(r"if you cannot ask", re.I)
NO_WRITE_RX = re.compile(
    r"\b(?:do not|does not|don't|never|not)\W+(?:\w+\W+){0,5}?(?:writ(?:e|es|ing)|push(?:es|ed)?|upload(?:s|ed)?|creat(?:e|es|ed)|appl(?:y|ies|ied)|edit|"
    r"send|delete|replace|run|install|promote|move|add|change|touch)\b|\bnothing (?:is|gets|will be) (?:written|pushed|uploaded|created|changed|sent|applied)\b", re.I)


def ask_first_paragraph(body):
    """The `## Ask first` section and its `If you cannot ask` paragraph (None when absent)."""
    m = ASK_SECTION_RX.search(body)
    if not m:
        return None, None
    for para in re.split(r"\n\s*\n", m.group(1)):
        if CANNOT_ASK_RX.search(para):
            return m.group(1), para
    return m.group(1), None


def check_ask_first(n, s, body, rep):
    """Universal rule: the non-interactive path is written down in every skill, and in a writing skill it says nothing is written."""
    sec, para = ask_first_paragraph(body)
    if sec is None:
        rep.error("ask-first", n, "no `## Ask first` section")
    elif para is None:
        rep.error("ask-first", n, "`## Ask first` has no `If you cannot ask` paragraph (the agent must state its assumption and continue)")
    elif s["mode"] == "writes-after-confirm" and not NO_WRITE_RX.search(para):
        rep.error("ask-first", n, "the `If you cannot ask` paragraph of a writing skill must say that without an answer nothing is written "
                                  "(a sentence such as \"you do NOT write ... without a yes\")")


_VERBS = {}


def cat_verbs(cat):
    if "all" not in _VERBS:
        _VERBS["all"] = set(cat["verbs"]["read-only"]) | set(cat["verbs"]["may-write"])
    return _VERBS["all"]


DESC_MIN, DESC_MAX = 450, 660
MODE_DESC_RX = {
    "read-only": re.compile(r"read-?only|reads only|never (?:writes|edits|changes|modifies|uploads|sends)|does not (?:write|edit|change)"
                            r"|writes nothing|only reads|changes nothing|writes no", re.I),
    "writes-after-confirm": re.compile(r"asks before|only after|after (?:an explicit|you|your|confirm)|with your (?:ok|confirmation)", re.I),
}


def check_description(n, desc, all_names, rep, mode=None):
    first = desc.split()[0] if desc.split() else ""
    if first.lower() in ("use", "uses", "when", "this", "a", "an", "the") or not first[:1].isupper():
        rep.error("description", n, "description opens with %r; open with a third-person verb (Checks, Writes ...)" % first)
    head = desc.split("Not for")[0]
    quoted = re.findall(r"""(?:'[^']{3,}'|"[^"]{3,}")""", head)
    if len(quoted) < 3:
        rep.error("description", n, "fewer than 3 quoted trigger phrases (%d)" % len(quoted))
    elif not any("localazy" not in q.lower() for q in quoted):
        rep.warn("description", n, "every quoted trigger names Localazy; add a bare phrasing a non-expert would type")
    nf = re.search(r"Not for .*", desc)
    if not nf:
        rep.error("description", n, "no 'Not for X (use <skill>)' clause")
    else:
        targets = re.findall(r"\(use ([a-z0-9-]+)\)", nf.group(0))
        if not targets:
            rep.error("description", n, "'Not for' clause names no neighbour as (use <skill>)")
        for t in targets:
            if t not in all_names:
                rep.error("references", n, "description points at unknown skill %s" % t)
    if not DESC_MIN <= len(desc) <= DESC_MAX:
        rep.error("description", n, "description is %d characters (formula: %d to %d)" % (len(desc), DESC_MIN, DESC_MAX))
    if mode in MODE_DESC_RX and not MODE_DESC_RX[mode].search(head):
        rep.error("description", n, "no mode sentence that agrees with the catalog mode %s (e.g. 'Read-only.' or 'Asks before writing.')" % mode)


def check_read_only(root, sd, s, rep):
    n = s["name"]
    sdir = os.path.join(sd, "scripts")
    if os.path.isdir(sdir):
        for f in sorted(os.listdir(sdir)):
            if f.endswith(".py"):
                for i, line in enumerate(read(os.path.join(sdir, f)).splitlines(), 1):
                    if line.lstrip().startswith("#"):
                        continue
                    if WRITE_SCRIPT_RX.search(line):
                        rep.error("read-only", "skills/%s/scripts/%s:%d" % (n, f, i),
                                  "read-only skill has an HTTP write method literal")
    md = os.path.join(sd, "SKILL.md")
    in_fence = False
    for i, line in enumerate(read(md).splitlines(), 1):
        if line.startswith("```"):
            in_fence = not in_fence
        for rx, what in WRITE_TEXT_RXS:
            if rx.search(line) and not re.search(r"(never|not|without|hand|only after|after an explicit|explicit yes|asks?|until)", line, re.I):
                rep.warn("read-only-writes", "skills/%s/SKILL.md:%d" % (n, i), "read-only skill mentions %s" % what)


def check_readme(root, cat, rep):
    path = os.path.join(root, "README.md")
    if not os.path.isfile(path):
        rep.error("readme", "README.md", "missing")
        return
    names = {s["name"] for s in cat["skills"]}
    rows = set(re.findall(r"^\|\s*`((?:localazy|i18n)-[a-z0-9-]+)`\s*\|", read(path), re.M))
    for n in sorted(names - rows):
        rep.error("readme", "README.md", "skill %s is missing from the catalog tables" % n)
    bundles = {b.get("name") for b in cat.get("bundles", [])}
    for n in sorted(rows - names - bundles):
        rep.error("readme", "README.md", "catalog table row for unknown skill %s" % n)


def check_states(cat, rep):
    prim = {st: [] for st in cat["states"]}
    for s in cat["skills"]:
        for st in s["stages"]:
            if st in prim:
                prim[st].append(s["name"])
    for st, owners in sorted(prim.items()):
        if not owners:
            gap = cat.get("known_gaps", {}).get(st)
            rep.error("state-coverage", "state %s" % st, "no primary owner (%s)%s" % (cat["states"][st], " - known gap: " + gap if gap else ""))
        elif len(owners) > 3:
            rep.warn("state-coverage", "state %s" % st, "%d primary owners (%s): overlap alarm" % (len(owners), ", ".join(owners)))


def check_reachability(cat, rep):
    names = [s["name"] for s in cat["skills"]]
    router = cat.get("router")
    graph = {s["name"]: [h["skill"] for h in s["handoffs"]] for s in cat["skills"]}
    if not router:
        rep.error("reachability", "skills/catalog.json", "no router skill: set `router` to the entry-point skill")
        return
    if router not in graph:
        rep.error("reachability", "skills/catalog.json", "router %s is not in the catalog" % router)
        return
    seen, todo = {router}, [router]
    while todo:
        # .get: a hand-off to a name missing from the catalog is reported by check_catalog_shape, never a KeyError here
        for d in graph.get(todo.pop(), []):
            if d not in seen:
                seen.add(d)
                if d in graph:
                    todo.append(d)
    for n in sorted(set(names) - seen):
        rep.error("reachability", n, "not reachable from the router %s through hand-offs" % router)


CONCERN_ID_RX = re.compile(r"^C[0-9]+$")


def check_concerns(root, cat, rep):
    """The health sweep: concerns, their owner skills, and the router's hand-offs to them (see skills/catalog.json `concerns`)."""
    if "concerns" not in cat:
        return
    where = "skills/catalog.json"
    concerns = cat["concerns"]
    if not isinstance(concerns, list) or not concerns:
        rep.error("concerns", where, "`concerns` must be a non-empty list")
        return
    names = {s["name"] for s in cat["skills"]}
    router = cat.get("router")
    router_entry = next((s for s in cat["skills"] if s["name"] == router), None)
    direct = {h["skill"] for h in router_entry["handoffs"]} if router_entry else set()
    ids = [c.get("id") if isinstance(c, dict) else None for c in concerns]
    for cid in {x for x in ids if x is not None and ids.count(x) > 1}:
        rep.error("concerns", where, "concern %s is listed twice" % cid)
    owned = {}
    for c in concerns:
        if not isinstance(c, dict):
            rep.error("concerns", where, "a concern must be an object")
            continue
        cid = c.get("id")
        if not isinstance(cid, str) or not CONCERN_ID_RX.match(cid):
            rep.error("concerns", where, "concern id %r must look like C1" % (cid,))
            continue
        for field in ("name", "probe", "severity_rule"):
            if not isinstance(c.get(field), str) or not c[field].strip():
                rep.error("concerns", cid, "needs a non-empty `%s`" % field)
        report = c.get("report")
        if not isinstance(report, list) or not report or not all(isinstance(x, str) and x.strip() for x in report):
            rep.error("concerns", cid, "needs a non-empty list `report`: what the final report must include for this concern")
        must = c.get("must_state")
        if must is not None:
            if not isinstance(must, list) or not must or not all(isinstance(x, str) and x.strip() for x in must):
                rep.error("concerns", cid, "`must_state` must be a non-empty list of phrases the report checklist has to carry")
            else:
                text = " ".join(report if isinstance(report, list) else []).lower()
                for phrase in must:
                    if phrase.lower() not in text:
                        rep.error("concerns", cid, "`must_state` phrase %r is missing from the `report` checklist" % phrase)
        advice = c.get("advice")
        if advice is not None and (not isinstance(advice, str) or not advice.strip()):
            rep.error("concerns", cid, "`advice` must be a non-empty sentence (printed when no skill in the set owns the concern)")
        owners = c.get("owners")
        if not isinstance(owners, list) or not all(isinstance(o, str) for o in owners):
            rep.error("concerns", cid, "needs a list of owner skills in `owners` (primary first; empty only with `advice`)")
            continue
        if not owners:
            if advice is None:
                rep.error("concerns", cid, "needs at least one owner skill in `owners` (primary first), or an `advice` sentence "
                                           "when no skill in the set owns it")
            continue
        if len(set(owners)) != len(owners):
            rep.error("concerns", cid, "an owner is listed twice")
        for o in owners:
            owned.setdefault(o, []).append(cid)
            if o not in names:
                rep.error("concerns", cid, "owner %s is not a skill in the catalog" % o)
            elif o == router:
                rep.error("concerns", cid, "the router cannot own a concern (it names the owner)")
            elif router_entry and o not in direct:
                rep.error("concerns", cid, "router %s has no hand-off to owner %s (it must name every concern owner)" % (router, o))
    for s in cat["skills"]:
        want = sorted(owned.get(s["name"], []))
        have = sorted(s.get("sweeps", []))
        if have != want:
            rep.error("concerns", s["name"], "`sweeps` is %s but the concerns that name it are %s" % (have, want))
    if router:
        routes = load_routes(root, router, rep)
        if routes is None:
            return
        compare_routes(routes, concerns, "skills/%s/references/routes.json" % router, rep)
        check_concern_commands(root, routes, set(owned), names, rep)
        check_router_summary(root, router, concerns, rep)


ROUTES_FIELDS = ("name", "probe", "severity_rule", "report", "must_state", "owners", "advice")
ROUTES_REGEN = "regenerate with: python3 scripts/check_health.py --dump-routes > references/routes.json"


def load_routes(root, router, rep):
    """The router's generated routes file: required when the catalog has `router` and `concerns`."""
    where = "skills/%s/references/routes.json" % router
    path = os.path.join(root, "skills", router, "references", "routes.json")
    if not os.path.isfile(path):
        rep.error("concerns", where, "the router has concerns but no routes.json (%s)" % ROUTES_REGEN)
        return None
    try:
        routes = json.loads(read(path))
    except ValueError:
        rep.error("concerns", where, "routes.json is not valid JSON")
        return None
    if not isinstance(routes, dict) or not isinstance(routes.get("concerns"), list):
        rep.error("concerns", where, "routes.json must be an object with a `concerns` list (%s)" % ROUTES_REGEN)
        return None
    return routes


def compare_routes(routes, concerns, where, rep):
    """Every concern of the catalog is in routes.json once, with every field of ROUTES_FIELDS equal; nothing else is there."""
    want = {c["id"]: c for c in concerns if isinstance(c, dict) and isinstance(c.get("id"), str)}
    got, ids = {}, []
    for c in routes["concerns"]:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str):
            rep.error("concerns", where, "every entry of `concerns` needs an `id` (%s)" % ROUTES_REGEN)
            continue
        ids.append(c["id"])
        got[c["id"]] = c
    for cid in sorted({x for x in ids if ids.count(x) > 1}):
        rep.error("concerns", where, "concern %s is listed twice (%s)" % (cid, ROUTES_REGEN))
    for cid in sorted(set(want) - set(got)):
        rep.error("concerns", where, "concern %s of the catalog is missing (%s)" % (cid, ROUTES_REGEN))
    for cid in sorted(set(got) - set(want)):
        rep.error("concerns", where, "concern %s is not in the catalog (%s)" % (cid, ROUTES_REGEN))
    for cid in sorted(set(want) & set(got)):
        diff = [f for f in ROUTES_FIELDS if want[cid].get(f) != got[cid].get(f)]
        if diff:
            rep.error("concerns", where, "concern %s differs from the catalog in %s (%s)"
                      % (cid, ", ".join("`%s`" % f for f in diff), ROUTES_REGEN))


def check_router_summary(root, router, concerns, rep):
    """The router's report is a one-page owner summary: when it ships `check_summary.py`, its SKILL.md must name that checker,
    `--format md` and the ~350-word limit, and every concern's `must_state` phrases must reach the SKILL.md Report section."""
    skill_md = os.path.join(root, "skills", router, "SKILL.md")
    if not os.path.isfile(skill_md):
        return
    text = read(skill_md)
    where = "skills/%s/SKILL.md" % router
    if os.path.isfile(os.path.join(root, "skills", router, "scripts", "check_summary.py")):
        for needle, why in (("check_summary.py", "the checker script"), ("--format md", "the pre-filled skeleton"), ("350", "the word target")):
            if needle not in text:
                rep.error("concerns", where, "the owner-summary section must name %s (%s)" % (needle, why))
        if "tool accuracy notes" not in text.lower():
            rep.error("concerns", where, "the owner-summary section must keep the tool accuracy notes separate (name them)")
    low = text.lower()
    for c in concerns:
        for phrase in c.get("must_state") or []:
            if isinstance(phrase, str) and phrase.lower() not in low:
                rep.error("concerns", where, "concern %s must_state %r but SKILL.md never says it" % (c.get("id"), phrase))


COMMAND_SCRIPT_RX = re.compile(r"^python3 -B <skills>/([a-z0-9-]+)/scripts/([A-Za-z0-9_]+\.py)\b")
COMMAND_FLAG_RX = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")


def check_concern_commands(root, routes, owner_skills, names, rep):
    """The router prints ready offline commands. Each one must point at a script that exists in the owner skill and use only
    flags that script's source spells (a flag renamed in the script fails here, not in a user's terminal)."""
    where = "skills/%s/references/routes.json" % routes_router(root)
    cmds = routes.get("commands")
    if cmds is None:
        return
    if not isinstance(cmds, dict):
        rep.error("concerns", where, "`commands` must map a skill name to a list of {scope, template}")
        return
    for skill, items in sorted(cmds.items()):
        if skill not in names:
            rep.error("concerns", where, "commands: %s is not a skill in the catalog" % skill)
            continue
        if skill not in owner_skills:
            rep.error("concerns", where, "commands: %s owns no concern (only concern owners get a ready command)" % skill)
        for it in items if isinstance(items, list) else []:
            tpl = it.get("template") if isinstance(it, dict) else None
            if not isinstance(tpl, str) or it.get("scope") not in ("repo", "scope"):
                rep.error("concerns", where, "commands: %s entries need `scope` (repo or scope) and a `template`" % skill)
                continue
            m = COMMAND_SCRIPT_RX.match(tpl)
            if not m or m.group(1) != skill:
                rep.error("concerns", where, "commands: %s template must start `python3 -B <skills>/%s/scripts/<script>.py`: %s" % (skill, skill, tpl))
                continue
            path = os.path.join(root, "skills", skill, "scripts", m.group(2))
            if not os.path.isfile(path):
                rep.error("concerns", where, "commands: %s has no script scripts/%s" % (skill, m.group(2)))
                continue
            text = read(path)
            help_text = real_help(path)
            for flag in sorted(set(COMMAND_FLAG_RX.findall(tpl))):
                if flag not in text:
                    rep.error("concerns", where, "commands: %s does not spell the flag %s (command: %s)" % (m.group(2), flag, tpl))
                elif help_text is not None and flag not in ALWAYS_FLAGS and flag not in help_text:
                    rep.error("concerns", where, "commands: `%s --help` does not list the flag %s (command: %s)" % (m.group(2), flag, tpl))


SCRIPT_REF_RX = re.compile(r"(?:(?P<skill>(?:localazy|i18n)-[a-z][a-z0-9-]*)/scripts/|\bscripts/)?(?P<script>[A-Za-z][A-Za-z0-9_]*\.py)\b")
SEGMENT_END_RX = re.compile(r"[`|#;]|&&|\s>\s|\s2>")
ALWAYS_FLAGS = {"--help", "-h"}
_HELP_CACHE = {}


def script_index(root):
    """name.py -> {skill: folder of its scripts} for every script of every skill."""
    idx = {}
    base = os.path.join(root, "skills")
    for sk in sorted(os.listdir(base)):
        d = os.path.join(base, sk, "scripts")
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".py"):
                    idx.setdefault(f, {})[sk] = d
    return idx


def script_flag_text(folder):
    """All flag-bearing source of one scripts/ folder (a flag may live in a helper module next to the script)."""
    out = []
    for f in sorted(os.listdir(folder)):
        if f.endswith(".py"):
            try:
                out.append(read(os.path.join(folder, f)))
            except (OSError, UnicodeDecodeError):
                pass
    return "\n".join(out)


def real_help(path):
    """`--help` output of a script (None when it cannot be run: a fixture, a script with no argparse, a timeout)."""
    if path not in _HELP_CACHE:
        out = None
        try:
            r = subprocess.run([sys.executable, "-B", "-I", path, "--help"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=30)
            if r.returncode == 0 and "usage" in r.stdout.lower():
                out = r.stdout
        except (OSError, subprocess.SubprocessError):
            out = None
        _HELP_CACHE[path] = out
    return _HELP_CACHE[path]


def check_script_flags(root, rep):
    """A command that names a skill's own script may only use flags that script spells. Covers SKILL.md, references and
    the `also run:` strings inside scripts (the tests, which hold deliberately wrong examples, live outside skills/)."""
    idx = script_index(root)
    base = os.path.join(root, "skills")
    for sk in sorted(os.listdir(base)):
        sd = os.path.join(base, sk)
        if not os.path.isdir(sd):
            continue
        for path in iter_text_files(sd):
            rel = os.path.relpath(path, root)
            if not path.endswith((".md", ".py")):
                continue
            try:
                content = read(path)
            except (OSError, UnicodeDecodeError):
                continue
            for i, line in enumerate(content.splitlines(), 1):
                if ".py" not in line or "--" not in line:
                    continue
                hits = list(SCRIPT_REF_RX.finditer(line))
                for k, m in enumerate(hits):
                    name = m.group("script")
                    owners = idx.get(name)
                    if not owners:
                        continue
                    if m.group("skill") in owners:
                        folder = owners[m.group("skill")]
                    elif sk in owners:
                        folder = owners[sk]
                    elif len(owners) == 1:
                        folder = list(owners.values())[0]
                    else:
                        continue
                    end = hits[k + 1].start() if k + 1 < len(hits) else len(line)
                    seg = line[m.end():end]
                    cut = SEGMENT_END_RX.search(seg)
                    if cut:
                        seg = seg[:cut.start()]
                    src = script_flag_text(folder)
                    helped = real_help(os.path.join(folder, name))
                    known = src + (helped or "")      # source misses flags built in a loop, --help misses sub-command flags: either one counts
                    for flag in sorted(set(COMMAND_FLAG_RX.findall(seg))):
                        if flag not in ALWAYS_FLAGS and flag not in known:
                            rep.error("script-flags", "%s:%d" % (rel, i), "%s does not spell the flag %s" % (name, flag))


def routes_router(root):
    try:
        return load_catalog(root).get("router", "")
    except (OSError, ValueError):
        return ""


BYTECODE_DIRS_SKIP = ("fixtures", "expected", "node_modules")


def _is_flag(node):
    return (isinstance(node, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "dont_write_bytecode"
                                                  and isinstance(t.value, ast.Name) and t.value.id == "sys" for t in node.targets)
            and isinstance(node.value, ast.Constant) and node.value.value is True)


def _touches_sys_path(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and sub.attr == "path" and isinstance(sub.value, ast.Name) and sub.value.id == "sys":
            return True
    return False


def check_bytecode_file(path, rel, rep):
    """One Python file: the flag must exist at module level and come before sys.path changes and sibling imports."""
    try:
        tree = ast.parse(read(path))
    except (OSError, SyntaxError, ValueError) as exc:
        rep.error("bytecode", rel, "cannot parse: %s" % exc)
        return
    here = os.path.dirname(path)
    siblings = {f[:-3] for f in os.listdir(here) if f.endswith(".py")}
    flag_at = None
    for node in tree.body:
        if _is_flag(node):
            flag_at = node.lineno
            break
    if flag_at is None:
        rep.error("bytecode", rel, "missing `sys.dont_write_bytecode = True` (first statement after `import sys`; `python3 -I` would write __pycache__)")
        return
    for node in tree.body:
        if node.lineno >= flag_at:
            break
        local = False
        if isinstance(node, ast.Import):
            local = any(a.name.split(".")[0] in siblings for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            local = node.level > 0 or (node.module or "").split(".")[0] in siblings
        if local or (not isinstance(node, (ast.Import, ast.ImportFrom)) and _touches_sys_path(node)):
            rep.error("bytecode", rel, "`sys.dont_write_bytecode = True` (line %d) must come before the line %d that changes sys.path or imports a sibling module"
                      % (flag_at, node.lineno))
            return


def check_bytecode(root, rep):
    bases = [os.path.join(root, "skills"), os.path.join(root, "shared"), os.path.join(root, "tools"), os.path.join(root, "tests")]
    for base in bases:
        stray_ok = base == bases[2]          # tools/ may hold a cache from an unflagged run; skills/, shared/ and tests/ may not
        for d, ds, fs in os.walk(base):
            if "__pycache__" in ds:
                ds.remove("__pycache__")
                if not stray_ok:
                    rep.error("bytecode", os.path.relpath(os.path.join(d, "__pycache__"), root),
                              "__pycache__ directory in the tree (delete it; scripts must not write bytecode)")
            ds[:] = sorted(x for x in ds if x not in BYTECODE_DIRS_SKIP)
            for f in sorted(fs):
                rel = os.path.relpath(os.path.join(d, f), root)
                if f.endswith(".pyc") and not stray_ok:
                    rep.error("bytecode", rel, "compiled bytecode file in the tree")
                elif f.endswith(".py"):
                    check_bytecode_file(os.path.join(d, f), rel, rep)


def _exec_files(root):
    """(path, rel) of every *.py and *.sh that rule `exec-bit` covers."""
    bases = [os.path.join(root, "shared"), os.path.join(root, "tools"), os.path.join(root, "tests")]
    skills = os.path.join(root, "skills")
    if os.path.isdir(skills):
        for sk in sorted(os.listdir(skills)):
            bases.append(os.path.join(skills, sk, "scripts"))
    for base in bases:
        for d, ds, fs in os.walk(base):
            ds[:] = sorted(x for x in ds if x not in BYTECODE_DIRS_SKIP and x != "__pycache__")
            for f in sorted(fs):
                if f.endswith((".py", ".sh")):
                    p = os.path.join(d, f)
                    yield p, os.path.relpath(p, root).replace(os.sep, "/")


def check_exec_bits(root, rep):
    """Rule `exec-bit`: a file with a shebang is executable; a file without one is not. A copy under skills/ that equals
    shared/<name> must carry the bit of its source (the sync keeps it)."""
    if os.name == "nt":
        return
    shared = os.path.join(root, "shared")
    for p, rel in _exec_files(root):
        with open(p, "rb") as fh:
            data = fh.read()
        shebang = data[:2] == b"#!"
        executable = bool(os.stat(p).st_mode & 0o100)          # the owner's bit: what Git records
        src = os.path.join(shared, os.path.basename(p))
        if rel.startswith("skills/") and os.path.isfile(src):
            with open(src, "rb") as fh:
                same = fh.read() == data
            if same:
                if executable != bool(os.stat(src).st_mode & 0o100):
                    rep.error("exec-bit", rel, "a synced copy whose executable bit differs from shared/%s. Fix: python3 tools/sync_shared.py "
                                               "--write" % os.path.basename(p))
                continue          # an equal copy follows its source; a wrong source is reported on shared/
        if shebang and not executable:
            rep.error("exec-bit", rel, "has a shebang but is not executable. Fix: chmod +x %s" % rel)
        elif executable and not shebang:
            rep.error("exec-bit", rel, "is executable but has no shebang (it is imported, not run). Fix: chmod -x %s" % rel)


GOLDEN_ENV = "UPDATE_GOLDEN"
GOLDEN_NAME_RXS = (re.compile(r"^(?:REGEN|REGENERATE|BLESS|WRITE|ACCEPT)_(?:GOLDENS?|EXPECTED|SNAPSHOTS?)$"),
                   re.compile(r"^UPDATE_(?:GOLDENS|EXPECTED|SNAPSHOTS?)$"))
GOLDEN_FLAG_RX = re.compile(r"^--(?:update|regen|regenerate|bless|accept)(?:-(?:goldens?|expected|snapshots?))?$")
GOLDEN_SHELL_RX = re.compile(r"UPDATE_GOLDEN|(?:REGEN|REGENERATE|BLESS|WRITE|ACCEPT)_(?:GOLDENS?|EXPECTED|SNAPSHOTS?)|UPDATE_(?:GOLDENS|EXPECTED|SNAPSHOTS?)"
                             r"|(?<![\w-])--(?:update|regen|regenerate|bless|accept)(?:-(?:goldens?|expected|snapshots?))?(?![\w-])")
GOLDEN_FOLDERS = ("golden", "goldens")
TESTS_KIT = "_kit"            # tests/_kit: the runner's boot module and the test kit; every other folder of tests/ is a skill's


def _is_golden_read(node):
    """`os.environ.get("UPDATE_GOLDEN") == "1"`, the one supported read of the golden switch."""
    if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq) and len(node.comparators) == 1):
        return False
    right, call = node.comparators[0], node.left
    if not (isinstance(right, ast.Constant) and right.value == "1" and isinstance(call, ast.Call)):
        return False
    f = call.func
    return (isinstance(f, ast.Attribute) and f.attr == "get" and isinstance(f.value, ast.Attribute) and f.value.attr == "environ"
            and isinstance(f.value.value, ast.Name) and f.value.value.id == "os" and not call.keywords and len(call.args) == 1
            and isinstance(call.args[0], ast.Constant) and call.args[0].value == GOLDEN_ENV)


def check_tests_layout_python(path, rel, rep, kit=False):
    """One Python file under tests/: `kit` (a file of tests/_kit) may read the switch in the supported form; a test file of
    a skill may not read it at all (testkit.golden() does)."""
    try:
        tree = ast.parse(read(path))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError) as exc:
        rep.error("tests-layout", rel, "cannot parse: %s" % exc)
        return
    supported = set()
    for node in ast.walk(tree):
        if kit and _is_golden_read(node):
            supported.add(id(node.left.args[0]))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value, line = node.value, node.lineno
            if value == GOLDEN_ENV and id(node) not in supported:
                if kit:
                    rep.error("tests-layout", "%s:%d" % (rel, line), 'UPDATE_GOLDEN is read in an unsupported way. Fix: os.environ.get('
                                                                   '"UPDATE_GOLDEN") == "1" (only the value 1 may rewrite goldens).')
                else:
                    rep.error("tests-layout", "%s:%d" % (rel, line), "UPDATE_GOLDEN is read outside the test kit. Fix: compare with "
                                                                   "testkit.golden(path, actual), the one place that reads the switch.")
            elif any(rx.match(value) for rx in GOLDEN_NAME_RXS):
                rep.error("tests-layout", "%s:%d" % (rel, line), "golden switch %s. The one switch is the environment variable UPDATE_GOLDEN=1. "
                                                               'Fix: read os.environ.get("UPDATE_GOLDEN") == "1".' % value)
            elif GOLDEN_FLAG_RX.match(value):
                rep.error("tests-layout", "%s:%d" % (rel, line), "golden switch %s read from the arguments. Fix: read "
                                                               'os.environ.get("UPDATE_GOLDEN") == "1" and run UPDATE_GOLDEN=1 python3 '
                                                               "tests/run.py <skill>." % value)
        elif isinstance(node, ast.Name) and any(rx.match(node.id) for rx in GOLDEN_NAME_RXS):
            rep.error("tests-layout", "%s:%d" % (rel, node.lineno), "golden switch %s. The one switch is the environment variable "
                                                                  'UPDATE_GOLDEN=1. Fix: read os.environ.get("UPDATE_GOLDEN") == "1".' % node.id)


def shell_code_lines(text):
    """Each physical line of a shell script without its comment. Quote state carries across lines (a quoted string may span
    lines). A `#` starts a comment only at the start of a word outside quotes: after a blank, a newline, `;`, `&`, `|`, `(`, or
    the `)` that closes a subshell `( ... )` (not `$( ... )`); so `$#`, `${#x}`, `a#b` and `$(x)#` are code. Unbalanced quotes
    leave the rest of the file code, the safe side."""
    lines, cur, quote, prev, parens, comment, i = [], [], None, "\n", [], False, 0
    while i < len(text):
        c = text[i]
        if c == "\n":
            lines.append("".join(cur))
            cur, comment = [], False
            if not quote:
                prev = "\n"
            i += 1
            continue
        if comment:
            i += 1
            continue
        if quote:
            if c == "\\" and quote == '"' and i + 1 < len(text) and text[i + 1] != "\n":
                cur.append(text[i:i + 2])
                i, prev = i + 2, "x"
                continue
            if c == quote:
                quote = None
            cur.append(c)
            prev, i = c, i + 1
            continue
        if c == "\\":
            nxt = text[i + 1] if i + 1 < len(text) else ""
            cur.append(c + (nxt if nxt != "\n" else ""))
            i, prev = i + (2 if nxt and nxt != "\n" else 1), "x"
            continue
        if c in "'\"":
            quote = c
        elif c == "(":
            parens.append("cmd" if prev == "$" else "sub")
        elif c == ")":
            kind = parens.pop() if parens else "sub"
            if kind == "cmd":
                cur.append(c)
                prev, i = "x", i + 1             # `$(x)#y` is one word: the `#` is not a comment
                continue
        elif c == "#" and prev in " \t\n;&|()":
            comment = True
            i += 1
            continue
        cur.append(c)
        prev, i = c, i + 1
    if cur:
        lines.append("".join(cur))
    return lines


def check_tests_layout_shell(path, rel, rep):
    try:
        text = read(path)
    except (OSError, UnicodeDecodeError):
        return
    for i, code in enumerate(shell_code_lines(text), 1):
        if GOLDEN_SHELL_RX.search(code):
            rep.error("tests-layout", "%s:%d" % (rel, i), "a shell runner must not read or set the golden switch; the Python test file reads "
                                                         "UPDATE_GOLDEN. Fix: remove it here.")


def tests_skill_dirs(root):
    """(name, path) of every folder tests/<name>/ that is not the kit and not a name that starts with `_` or `.`."""
    base = os.path.join(root, "tests")
    if not os.path.isdir(base):
        return []
    return [(n, os.path.join(base, n)) for n in sorted(os.listdir(base))
            if os.path.isdir(os.path.join(base, n)) and n != "__pycache__" and not n.startswith(("_", "."))]


def check_tests_layout(root, rep):
    """Rule `tests-layout`: a folder of tests/ is the kit or a skill's; no runner of the old layout (run_tests.*); one golden
    switch, read only by the kit (`os.environ.get("UPDATE_GOLDEN") == "1"` in tests/_kit; no read in a skill's tests, nothing
    in shell) and no folder named golden(s) under tests/<skill>/ (golden output lives in a folder named expected)."""
    base = os.path.join(root, "tests")
    if not os.path.isdir(base):
        return
    skills_dir = os.path.join(root, "skills")
    skills = set(d for d in os.listdir(skills_dir) if os.path.isdir(os.path.join(skills_dir, d))) if os.path.isdir(skills_dir) else set()
    for name in sorted(os.listdir(base)):
        if name in (TESTS_KIT, "__pycache__") or not os.path.isdir(os.path.join(base, name)):
            continue
        if name not in skills:
            rep.error("tests-layout", "tests/%s" % name, "a folder of tests/ is %s (the test kit) or the name of a skill, whose tests "
                                                        "it holds. Fix: git mv it to tests/<skill>/ or into tests/%s." % (TESTS_KIT, TESTS_KIT))
    kit_dir = os.path.join(base, TESTS_KIT)
    for f in (sorted(os.listdir(kit_dir)) if os.path.isdir(kit_dir) else []):
        if f.endswith(".py") and os.path.isfile(os.path.join(kit_dir, f)):
            check_tests_layout_python(os.path.join(kit_dir, f), "tests/%s/%s" % (TESTS_KIT, f), rep, kit=True)
    for sk, tests in tests_skill_dirs(root):
        if sk not in skills:
            continue
        for d, ds, fs in os.walk(tests):
            ds[:] = sorted(x for x in ds if x != "__pycache__")
            for x in ds:
                if x in GOLDEN_FOLDERS:
                    rel = os.path.relpath(os.path.join(d, x), root).replace(os.sep, "/")
                    rep.error("tests-layout", rel, "golden output lives in a folder named expected. Fix: git mv it to expected, or give "
                                                   "an input fixture another name.")
            inside = os.path.relpath(d, tests).replace(os.sep, "/").split("/")
            if any(p in BYTECODE_DIRS_SKIP for p in inside):
                continue                       # folders are checked at any depth; file contents not inside fixtures/expected
            for f in sorted(fs):
                p = os.path.join(d, f)
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                if f.startswith("run_tests."):
                    rep.error("tests-layout", rel, "a runner of the old layout: tests/run.py runs every group of a skill. Fix: name "
                                                   "a module with cases test_<name>.py and delete a runner that only starts groups.")
                    continue
                if f.endswith(".py"):
                    check_tests_layout_python(p, rel, rep)
                elif f.endswith(".sh"):
                    check_tests_layout_shell(p, rel, rep)


UNITTEST_RX = re.compile(r"-m\s+(?:unittest|pytest)\b")


def check_shell_runners(root, rep):
    """`python3 -m unittest discover` imports every test module before the module's own `sys.dont_write_bytecode` runs, so a shell
    script under skills/ or tests/ that starts it without -B (or PYTHONDONTWRITEBYTECODE) leaves __pycache__ behind."""
    walks = (w for base in (os.path.join(root, "skills"), os.path.join(root, "tests")) for w in os.walk(base))   # lazy: pruning works
    for d, ds, fs in walks:
        ds[:] = sorted(x for x in ds if x not in BYTECODE_DIRS_SKIP and x != "__pycache__")
        for f in sorted(fs):
            if not f.endswith(".sh"):
                continue
            path = os.path.join(d, f)
            try:
                text = read(path)
            except (OSError, UnicodeDecodeError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                code = line.split("#", 1)[0]
                if UNITTEST_RX.search(code) and not re.search(r"\s-\w*B\w*\s", code) and "PYTHONDONTWRITEBYTECODE" not in text:
                    rep.error("bytecode", "%s:%d" % (os.path.relpath(path, root), i),
                              "unittest/pytest started without -B or PYTHONDONTWRITEBYTECODE: it imports the test modules before their flag runs and writes __pycache__")


MCP_TOOLS_JSON = os.path.join("shared", "mcp-tools.json")
MCP_TOKEN_RX = re.compile(r"`(localazy_[a-z0-9_]+)`")
MCP_EXEMPT_DOCS = ("references/mcp-usage.md", "references/mcp-scenarios.md")
CREDITS_RX = re.compile(r"^## Credits\b", re.M)


def check_mcp_tools(root, cat, rep):
    """The skills' MCP tool fields against the server's tool list in shared/mcp-tools.json (rule `mcp-tools`)."""
    path = os.path.join(root, MCP_TOOLS_JSON)
    if not os.path.isfile(path):
        return
    try:
        tools = {t["name"]: t for t in json.loads(read(path)).get("tools", [])}
    except (ValueError, KeyError, TypeError) as exc:
        rep.error("mcp-tools", "shared/mcp-tools.json", "cannot read the tool list: %s" % exc)
        return
    allow = set(cat.get("not_mcp_tool_tokens", []))
    for s in cat["skills"]:
        n = s["name"]
        sd = os.path.join(root, "skills", n)
        calls, mentions = list(s.get("mcp_tools") or []), list(s.get("mcp_mentions") or [])
        for t in calls + mentions:
            if t not in tools:
                rep.error("mcp-tools", n, "%s is not a tool of the Localazy MCP server (shared/mcp-tools.json)" % t)
        for t in sorted(set(calls) & set(mentions)):
            rep.error("mcp-tools", n, "%s is in both mcp_tools and mcp_mentions (a tool is either called or only named)" % t)
        if os.path.isdir(sd):
            for p in iter_text_files(sd):
                rel = os.path.relpath(p, sd).replace(os.sep, "/")
                if not p.endswith(".md") or rel in MCP_EXEMPT_DOCS:
                    continue
                try:
                    content = read(p)
                except UnicodeDecodeError:
                    continue
                for i, line in enumerate(content.splitlines(), 1):
                    for t in sorted(set(MCP_TOKEN_RX.findall(line))):
                        if t in allow or t in calls or t in mentions:
                            continue
                        where = "skills/%s/%s:%d" % (n, rel, i)
                        if t in tools:
                            rep.error("mcp-tools", where, "`%s` is named but is in neither mcp_tools nor mcp_mentions of %s" % (t, n))
                        else:
                            rep.error("mcp-tools", where, "`%s` is not a tool of the Localazy MCP server (renamed? or add it to "
                                                          "not_mcp_tool_tokens when it is not a tool)" % t)
        if not calls:
            continue
        if s["mode"] == "read-only":
            for t in calls:
                if t in tools and tools[t].get("kind") != "read":
                    rep.error("mcp-tools", n, "read-only skill calls %s, a %s tool (name it in mcp_mentions instead)" % (t, tools[t].get("kind")))
        fb = s.get("mcp_fallback")
        if not isinstance(fb, str) or not fb.strip() or "|" in fb or "\n" in fb:
            rep.error("mcp-tools", n, "a skill with mcp_tools needs `mcp_fallback`: one line without '|', what it does without the MCP")
        if "localazy_projects" not in calls:
            rep.error("mcp-tools", n, "mcp_tools must list localazy_projects (the first call of a session, references/mcp-usage.md)")
        md = os.path.join(sd, "SKILL.md")
        text = read(md) if os.path.isfile(md) else ""
        if "references/mcp-usage.md" not in text:
            rep.error("mcp-tools", n, "SKILL.md does not name references/mcp-usage.md (the shared MCP rules)")
        mcp_path = os.path.join(sd, "references", "mcp-path.md")
        if not os.path.isfile(mcp_path):
            rep.error("mcp-tools", n, "a skill with mcp_tools needs references/mcp-path.md (its calls and arguments)")
        if any(tools.get(t, {}).get("kind") in ("write", "destructive") for t in calls):
            if not os.path.isfile(os.path.join(sd, "references", "mcp-scenarios.md")) or "references/mcp-scenarios.md" not in text:
                rep.error("mcp-tools", n, "a skill that calls a write tool needs references/mcp-scenarios.md and names it in SKILL.md")
        spend = [t for t in calls if tools.get(t, {}).get("spends_credits")]
        if spend and (not os.path.isfile(mcp_path) or not CREDITS_RX.search(read(mcp_path))):
            rep.error("mcp-tools", n, "calls %s, which spends credits: references/mcp-path.md needs a `## Credits` section "
                                      "(the bounded fill and the recurring automation, consented apart)" % ", ".join(spend))


FIXTURE_CACHE_PATTERNS = ("__pycache__/", "*.pyc", ".DS_Store", ".venv/", "*.swp")
FIXTURE_PREFIX, FIXTURE_SUFFIX = "_fx_", ".fx"


def gitignore_patterns(root):
    """The root .gitignore patterns that can hide a fixture: no comments, negations or cache patterns ([] without the file)."""
    path = os.path.join(root, ".gitignore")
    if not os.path.isfile(path):
        return []
    out = []
    for line in read(path).splitlines():
        pat = line.strip()
        if not pat or pat.startswith("#") or pat.startswith("!") or pat in FIXTURE_CACHE_PATTERNS:
            continue
        out.append(pat)
    return out


def _ignored_by(name, patterns, folder):
    """The first pattern that matches a base name, as git matches it: a pattern ending with `/` matches only a folder (by
    equality); any other pattern matches a file or a folder (by fnmatch), so `.env.*` also hides a folder `.env.local`."""
    for pat in patterns:
        if pat.endswith("/"):
            if folder and name == pat[:-1]:
                return pat
        elif fnmatch.fnmatch(name, pat):
            return pat
    return None


def encoded_fixture_name(name, patterns, folder=False):
    """`_fx_<name>` when no pattern matches it, else `_fx_<name>.fx`; an already encoded name is encoded from its plain form."""
    plain = name
    if plain.startswith(FIXTURE_PREFIX):
        plain = plain[len(FIXTURE_PREFIX):]
        if plain.endswith(FIXTURE_SUFFIX) and len(plain) > len(FIXTURE_SUFFIX):
            plain = plain[:-len(FIXTURE_SUFFIX)]
    first = FIXTURE_PREFIX + plain
    if _ignored_by(first, patterns, folder) is None:
        return first
    return first + FIXTURE_SUFFIX


def check_fixtures_tracked(root, rep):
    """A test fixture whose name the root .gitignore matches never reaches git (rule `fixtures-tracked`)."""
    patterns = gitignore_patterns(root)
    if not patterns:
        return
    for _sk, tests in tests_skill_dirs(root):
        for d, ds, fs in os.walk(tests):
            ds[:] = sorted(x for x in ds if x != "__pycache__")
            for name, folder in [(x, True) for x in ds] + [(x, False) for x in sorted(fs)]:
                pat = _ignored_by(name, patterns, folder)
                if pat is None:
                    continue
                rel = os.path.relpath(os.path.join(d, name), root).replace(os.sep, "/")
                rep.error("fixtures-tracked", rel,
                          "%s is matched by the root .gitignore (%s), so it never reaches git: store it as %s and let the test "
                          "restore it (tests/_kit/fixture_tree.py)" % (rel, pat, encoded_fixture_name(name, patterns, folder)))


CODE_SPAN_RX = re.compile(r"`([^`\n]+)`")


def check_no_tests_in_skill(root, rep):
    """Rule `no-tests-in-skill`: no folder skills/<name>/tests, and no backticked path that starts with tests/ in a SKILL.md or
    a reference (a word of an inline code span; a `tests/` folder of the user's project is named without backticks)."""
    base = os.path.join(root, "skills")
    if not os.path.isdir(base):
        return
    for sk in sorted(os.listdir(base)):
        sd = os.path.join(base, sk)
        if not os.path.isdir(sd):
            continue
        if os.path.lexists(os.path.join(sd, "tests")):
            rep.error("no-tests-in-skill", "skills/%s/tests" % sk, "a skill folder holds only what an agent uses; the tests live in "
                                                                   "tests/%s/ and are never installed. Fix: git mv them there." % sk)
        docs = [os.path.join(sd, "SKILL.md")]
        for dp, dn, fn in os.walk(os.path.join(sd, "references")):
            dn[:] = sorted(dn)
            docs += [os.path.join(dp, f) for f in sorted(fn) if f.endswith(".md")]
        for doc in docs:
            try:
                text = read(doc)
            except (OSError, UnicodeDecodeError):
                continue
            rel = os.path.relpath(doc, root).replace(os.sep, "/")
            for i, line in enumerate(text.splitlines(), 1):
                for m in CODE_SPAN_RX.finditer(line):
                    if any(w.lstrip("'\"(").startswith("tests/") for w in m.group(1).split()):
                        rep.error("no-tests-in-skill", "%s:%d" % (rel, i), "`%s` points at a test file, which is never installed. "
                                                                           "Fix: delete the sentence or that clause." % m.group(1))
        check_kit_imports(root, sd, rep)


def kit_modules(root):
    """The module names of the test kit: the stems of tests/_kit/*.py, and `_kit` itself."""
    kit = os.path.join(root, "tests", "_kit")
    names = {f[:-3] for f in os.listdir(kit) if f.endswith(".py")} if os.path.isdir(kit) else set()
    return names | {"_kit", "testkit", "boot", "fixture_tree"}


def check_kit_imports(root, sd, rep):
    """Part of rule `no-tests-in-skill`: no Python file under scripts/ imports a module of the test kit."""
    kit = kit_modules(root)
    for dp, dn, fn in os.walk(os.path.join(sd, "scripts")):
        dn[:] = sorted(d for d in dn if d != "__pycache__")
        for f in sorted(fn):
            if not f.endswith(".py"):
                continue
            path = os.path.join(dp, f)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            try:
                tree = ast.parse(read(path))
            except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    hits = [a.name for a in node.names if a.name.split(".")[0] in kit]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    hits = [node.module] if (node.module or "").split(".")[0] in kit else []
                else:
                    continue
                for name in hits:
                    rep.error("no-tests-in-skill", "%s:%d" % (rel, node.lineno), "imports %s of the test kit (tests/_kit/), which is "
                                                                                  "never installed. Fix: drop the import; a script "
                                                                                  "needs only its own folder and the standard "
                                                                                  "library." % name)


SKILL_WARN_BYTES = 20000      # a SKILL.md above it is a warning
SKILL_MAX_BYTES = 32000       # a SKILL.md above it is an error
REF_CONTENTS_LINES = 100      # a reference above it needs a contents list
REF_CONTENTS_HEAD = 30        # the contents list must start in the first 30 lines
CONTENTS_RX = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|\*\*)?(?:table of contents|contents)(?:\*\*)?:?[ \t]*$", re.I)
LIST_ENTRY_RX = re.compile(r"^[ \t]*(?:[-*+]|\d+\.)[ \t]+\S")
FENCE_RX = re.compile(r"^ {0,3}(`{3,}|~{3,})")                     # an opening fence (an info string may follow)
FENCE_CLOSE_RX = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")       # a closing fence: nothing but blanks after the run
SKILL_SIZE_FIX = ('Fix: move detail lines of "Facts that bite" into the reference that the step already names; '
                  'hard rules stay in SKILL.md.')
WARNING_RULES = ("description", "read-only-writes", "state-coverage", "budget", "size")


def fenced(lines):
    """For each line: True when it is a code fence line or inside a fenced code block (``` or ~~~). A block closes only at a
    run of its own character, at least as long as the opening, with nothing but blanks after it (```python inside is content)."""
    out, fence = [], None
    for line in lines:
        m = FENCE_RX.match(line)
        if fence:
            out.append(True)
            c = FENCE_CLOSE_RX.match(line)
            if c and c.group(1)[0] == fence[0] and len(c.group(1)) >= len(fence):
                fence = None
        else:
            out.append(bool(m))
            fence = m.group(1) if m else None
    return out


def has_contents_list(lines):
    """A label line (`## Contents`, `**Contents**`, `Contents:`) in the first REF_CONTENTS_HEAD lines, with a list entry in
    one of the next 3 non-empty lines; both outside fenced code. A prose sentence that starts with "Contents" is not a label,
    and an example inside a code block is not a contents list."""
    code = fenced(lines)
    for i, line in enumerate(lines[:REF_CONTENTS_HEAD]):
        if code[i] or not CONTENTS_RX.match(line):
            continue
        following = [j for j in range(i + 1, len(lines)) if lines[j].strip()][:3]
        if any(not code[j] and LIST_ENTRY_RX.match(lines[j]) for j in following):
            return True
    return False


def _copies(n):
    return "%d cop%s" % (n, "y" if n == 1 else "ies")


def size_facts(root):
    """(skills, references): one row per SKILL.md, and one row per reference over REF_CONTENTS_LINES lines. A synced copy
    (from the sync's own map, tools/sync_shared.py) is folded into one row on its source, with the number of in-sync copies;
    a copy that has drifted is its own row (`copies` None)."""
    base = os.path.join(root, "skills")
    skills = []
    dirs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []
    for d in dirs:
        md = os.path.join(base, d, "SKILL.md")
        if not os.path.isfile(md):
            continue
        with open(md, "rb") as fh:
            data = fh.read()
        size = len(data)
        state = "error" if size > SKILL_MAX_BYTES else ("warning" if size > SKILL_WARN_BYTES else "ok")
        skills.append({"skill": d, "bytes": size, "lines": len(data.decode("utf-8", "replace").splitlines()),
                       "tokens_estimate": (size + 2) // 4, "state": state})   # bytes / 4, rounded half up
    skills.sort(key=lambda r: (-r["bytes"], r["skill"]))
    source_of = {}                 # in-sync copy (normalised absolute path) -> its source (normalised absolute path)
    try:
        for _skill, name, dest, state in sync_shared.plan(root):
            if state in ("ok", "mode"):          # the same bytes as the source (mode: only the executable bit differs)
                source_of[os.path.normpath(dest)] = os.path.normpath(sync_shared._canon(root, name, dest))
    except OSError:
        source_of = {}
    groups = {}                    # path that carries the row -> number of copies (None for an own file)
    for d in dirs:
        refs = os.path.join(base, d, "references")
        for dp, dn, fn in os.walk(refs):
            dn[:] = sorted(x for x in dn if x != "__pycache__")
            for f in sorted(fn):
                if not f.endswith(".md"):
                    continue
                p = os.path.normpath(os.path.join(dp, f))
                if p in source_of:
                    src = source_of[p]
                    groups[src] = (groups.get(src) or 0) + 1
                else:
                    groups.setdefault(p, None)
    references = []
    for p, copies in groups.items():
        try:
            with open(p, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        lines = data.decode("utf-8", "replace").splitlines()
        if len(lines) <= REF_CONTENTS_LINES:
            continue
        references.append({"path": os.path.relpath(p, root).replace(os.sep, "/"), "lines": len(lines), "bytes": len(data),
                           "contents": has_contents_list(lines), "copies": copies})
    references.sort(key=lambda r: (-r["bytes"], r["path"]))
    return skills, references


def check_sizes(root, rep):
    """Rule `size`: SKILL.md bytes (warning above SKILL_WARN_BYTES, error above SKILL_MAX_BYTES), and a long reference without a
    contents list (warning). A synced copy is reported once, on its source: the fix is one edit there."""
    skills, references = size_facts(root)
    for r in skills:
        where = "skills/%s/SKILL.md" % r["skill"]
        if r["state"] == "error":
            rep.error("size", where, "SKILL.md is {:,} bytes, above the limit of {:,}. {}".format(r["bytes"], SKILL_MAX_BYTES, SKILL_SIZE_FIX))
        elif r["state"] == "warning":
            rep.warn("size", where, "SKILL.md is {:,} bytes (warning above {:,}, error above {:,}). {}".format(
                r["bytes"], SKILL_WARN_BYTES, SKILL_MAX_BYTES, SKILL_SIZE_FIX))
    for r in sorted(references, key=lambda x: x["path"]):
        if r["contents"]:
            continue
        head = "%d lines and no contents list in its first %d lines" % (r["lines"], REF_CONTENTS_HEAD)
        if r["copies"] is None:
            rep.warn("size", r["path"], "%s. Fix: add a \"## Contents\" list under the title, one line per section." % head)
        else:
            rep.warn("size", r["path"], "%s (%s). Fix: add a \"## Contents\" list under the title of %s, then run "
                                        "python3 tools/sync_shared.py --write." % (head, _copies(r["copies"]), r["path"]))


MODULE_SIZES = os.path.join("tools", "module_sizes.json")
MODULE_FILE_LINES = 1000        # defaults when tools/module_sizes.json has no `limits`
MODULE_FUNCTION_LINES = 150


def module_ceilings(root):
    """(limits, files, functions) from tools/module_sizes.json; ValueError when it cannot be read. Without the file: the default
    limits and no entry."""
    path = os.path.join(root, MODULE_SIZES)
    if not os.path.isfile(path):
        return {"file_lines": MODULE_FILE_LINES, "function_lines": MODULE_FUNCTION_LINES}, {}, {}
    data = json.loads(read(path))
    limits = dict({"file_lines": MODULE_FILE_LINES, "function_lines": MODULE_FUNCTION_LINES}, **(data.get("limits") or {}))
    files, functions = data.get("files") or {}, data.get("functions") or {}
    for table in (limits, files, functions):
        if not isinstance(table, dict) or not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in table.values()):
            raise ValueError("limits, files and functions must map names to positive whole numbers")
    return limits, files, functions


def module_files(root):
    """rel paths of the Python files that rule `module-size` covers: skills/*/scripts/*.py and shared/*.py; a synced copy
    (the same bytes as shared/<name>) is left out, because its source is checked."""
    out = []
    shared = os.path.join(root, "shared")
    for f in sorted(os.listdir(shared)) if os.path.isdir(shared) else []:
        if f.endswith(".py"):
            out.append("shared/" + f)
    skills = os.path.join(root, "skills")
    for sk in sorted(os.listdir(skills)) if os.path.isdir(skills) else []:
        sd = os.path.join(skills, sk, "scripts")
        for f in sorted(os.listdir(sd)) if os.path.isdir(sd) else []:
            p = os.path.join(sd, f)
            if not f.endswith(".py") or not os.path.isfile(p):
                continue
            src = os.path.join(shared, f)
            if os.path.isfile(src):
                with open(p, "rb") as a, open(src, "rb") as b:
                    if a.read() == b.read():
                        continue
            out.append("skills/%s/scripts/%s" % (sk, f))
    return out


def function_sizes(text):
    """[(dotted name, lines)] of every function and method of a module, nested ones included (`Class.method`, `outer.inner`)."""
    out = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + ch.name
                if not isinstance(ch, ast.ClassDef):
                    out.append((name, ch.end_lineno - ch.lineno + 1))
                walk(ch, name + ".")
            else:
                walk(ch, prefix)
    walk(ast.parse(text), "")
    return out


def module_size_facts(root):
    """(limits, rows, problems). rows: one dict per listed entry and per unlisted file or function over its limit, with `kind`
    (file or function), `name` (path, or path:function), `lines` (None when it no longer exists) and `ceiling` (None when
    unlisted). problems: files that cannot be read or parsed."""
    limits, files, functions = module_ceilings(root)
    rows, problems, seen_files, seen_functions = [], [], set(), {}
    for rel in module_files(root):
        try:
            text = read(os.path.join(root, rel))
            sizes = function_sizes(text)
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
            problems.append((rel, "cannot parse: %s" % exc))
            continue
        n = len(text.splitlines())
        seen_files.add(rel)
        if rel in files or n > limits["file_lines"]:
            rows.append({"kind": "file", "name": rel, "lines": n, "ceiling": files.get(rel)})
        for fname, fn in sizes:
            key = "%s:%s" % (rel, fname)
            seen_functions[key] = max(fn, seen_functions.get(key, 0))      # a name defined twice: the larger one counts
        for key in sorted(k for k in seen_functions if k.startswith(rel + ":")):
            fn = seen_functions[key]
            if key in functions or fn > limits["function_lines"]:
                rows.append({"kind": "function", "name": key, "lines": fn, "ceiling": functions.get(key)})
    rows += [{"kind": "file", "name": k, "lines": None, "ceiling": v} for k, v in sorted(files.items()) if k not in seen_files]
    rows += [{"kind": "function", "name": k, "lines": None, "ceiling": v} for k, v in sorted(functions.items()) if k not in seen_functions]
    return limits, rows, problems


def check_module_sizes(root, rep):
    """Rule `module-size`: the long skill scripts and functions are held at their ceilings in tools/module_sizes.json."""
    try:
        limits, rows, problems = module_size_facts(root)
    except (OSError, ValueError) as exc:
        rep.error("module-size", MODULE_SIZES, "cannot read: %s" % exc)
        return
    for rel, msg in problems:
        rep.error("module-size", rel, msg)
    for r in rows:
        what = "file" if r["kind"] == "file" else "function"
        limit = limits["file_lines" if r["kind"] == "file" else "function_lines"]
        if r["lines"] is None:
            rep.error("module-size", MODULE_SIZES, "%s is listed but no longer exists. Fix: remove its entry." % r["name"])
        elif r["ceiling"] is None:
            rep.error("module-size", r["name"], "the %s has {:,} lines, above the limit of {:,}. Fix: split it; a long one is listed in "
                                                "%s only with the owner's yes.".format(r["lines"], limit) % (what, MODULE_SIZES))
        elif r["lines"] > r["ceiling"]:
            rep.error("module-size", r["name"], "the %s grew to {:,} lines, above its ceiling of {:,} in %s. Fix: move code out; never "
                                                "raise a ceiling to get green.".format(r["lines"], r["ceiling"]) % (what, MODULE_SIZES))


def module_size_report_text(root):
    limits, rows, problems = module_size_facts(root)
    width = max([len(r["name"]) for r in rows] + [len("file or function")])
    out = ["%-*s %8s %8s %6s" % (width, "file or function", "ceiling", "now", "slack")]
    for r in sorted(rows, key=lambda x: (x["kind"] != "file", x["name"])):
        now = "gone" if r["lines"] is None else "{:,}".format(r["lines"])
        ceiling = "-" if r["ceiling"] is None else "{:,}".format(r["ceiling"])
        slack = "-" if r["lines"] is None or r["ceiling"] is None else str(r["ceiling"] - r["lines"])
        out.append("%-*s %8s %8s %6s" % (width, r["name"], ceiling, now, slack))
    out += ["%s: %s" % p for p in problems]
    out.append("limits: a file above {:,} lines, a function above {:,} lines, unless listed in {} (and then no larger than its "
               "entry)".format(limits["file_lines"], limits["function_lines"], MODULE_SIZES))
    return "\n".join(out)


def size_limits():
    return {"skill_warn_bytes": SKILL_WARN_BYTES, "skill_max_bytes": SKILL_MAX_BYTES,
            "ref_contents_lines": REF_CONTENTS_LINES, "ref_contents_head": REF_CONTENTS_HEAD}


def size_report_text(root):
    skills, references = size_facts(root)
    out = ["%-30s %8s %6s %8s  %s" % ("SKILL.md", "bytes", "lines", "~tokens", "state")]
    for r in skills:
        out.append("%-30s %8s %6d %8s  %s" % (r["skill"], "{:,}".format(r["bytes"]), r["lines"], "{:,}".format(r["tokens_estimate"]), r["state"]))
    width = max([len(r["path"]) for r in references] + [len("references over %d lines" % REF_CONTENTS_LINES)])
    out.append("%-*s %6s %8s  %-8s  %s" % (width, "references over %d lines" % REF_CONTENTS_LINES, "lines", "bytes", "contents", "copies"))
    for r in references:
        out.append("%-*s %6d %8s  %-8s  %s" % (width, r["path"], r["lines"], "{:,}".format(r["bytes"]), "yes" if r["contents"] else "no",
                                               "-" if r["copies"] is None else r["copies"]))
    out.append("limits: SKILL.md warning above {:,} bytes, error above {:,}; a reference over {} lines needs a contents list in its "
               "first {} lines".format(SKILL_WARN_BYTES, SKILL_MAX_BYTES, REF_CONTENTS_LINES, REF_CONTENTS_HEAD))
    return "\n".join(out)


def lint(root, write_lines=False):
    rep = Report()
    try:
        cat = load_catalog(root)
    except (OSError, ValueError) as exc:
        rep.error("catalog", "skills/catalog.json", "cannot read: %s" % exc)
        return rep, None
    skills_dir = os.path.join(root, "skills")
    dirs = sorted(d for d in os.listdir(skills_dir) if os.path.isdir(os.path.join(skills_dir, d)))
    check_catalog_shape(cat, rep)
    check_generated_inputs(cat, rep)
    check_journey(cat, rep)
    names = [s["name"] for s in cat["skills"]]
    for d in dirs:
        if d not in names:
            rep.error("catalog", d, "skill directory is not in skills/catalog.json")
        if not NAME_RX.match(d):
            rep.error("naming", d, "directory name does not match the grammar")
    all_names = set(names)
    not_tokens = set(cat.get("not_skill_tokens", []))
    if write_lines:
        for s in cat["skills"]:
            md = os.path.join(skills_dir, s["name"], "SKILL.md")
            if os.path.isfile(md):
                rewrite_lines(md, s, is_staged(cat))
    total = 0
    for s in cat["skills"]:
        desc = check_skill(root, cat, s, rep, all_names, not_tokens)
        total += len(desc or "")
    if "router" in cat and "states" in cat:          # the lifecycle model: a catalog without `states` skips both rules
        check_states(cat, rep)
        check_reachability(cat, rep)
    check_concerns(root, cat, rep)
    check_script_flags(root, rep)
    check_bytecode(root, rep)
    check_exec_bits(root, rep)
    check_tests_layout(root, rep)
    check_no_tests_in_skill(root, rep)
    check_shell_runners(root, rep)
    check_fixtures_tracked(root, rep)
    check_mcp_tools(root, cat, rep)
    check_sizes(root, rep)
    check_module_sizes(root, rep)
    check_readme(root, cat, rep)
    if total > 24000:
        rep.warn("budget", "skills/", "descriptions total %d characters (warn above 24000)" % total)
    return rep, {"skills": len(cat["skills"]), "description_chars": total}


def render_lines(text, entry, staged=True):
    """Return `text` with the status line (after the H1) and the Next line (before `## Files`) set from the catalog. The status
    line is `Stage: ... | Mode: ... | Needs: ...` when `staged` (the catalog has `states`), else `Mode: ... | Needs: ...`; either
    form found in the text is replaced by the one wanted."""
    stage = expected_line(entry, staged)
    nxt = expected_next(entry)
    if STAGE_LINE_RX.search(text):
        text = STAGE_LINE_RX.sub(lambda m: stage, text, count=1)
    elif MODE_LINE_RX.search(text):
        text = MODE_LINE_RX.sub(lambda m: stage, text, count=1)
    else:
        m = re.search(r"^# .*$", text, re.M)
        pos = m.end() if m else (text.find("\n---", 4) + 4)
        text = text[:pos] + "\n\n" + stage + text[pos:]
    lines = text.split("\n")
    out, fence, seen = [], False, False
    for line in lines:
        if line.startswith("```"):
            fence = not fence
        if not fence and line.startswith("Next: "):
            if not seen:
                out.append(nxt)
                seen = True
            continue
        out.append(line)
    text = "\n".join(out)
    if not seen:
        m = re.search(r"^## Files\b", text, re.M)
        if m:
            text = text[:m.start()] + nxt + "\n\n" + text[m.start():]
        else:
            text = text.rstrip("\n") + "\n\n" + nxt + "\n"
    return text


def rewrite_lines(md, entry, staged=True):
    """Set the status and Next lines of one SKILL.md from the catalog (see render_lines)."""
    text = read(md)
    new = render_lines(text, entry, staged)
    if new != text:
        with open(md, "w", encoding="utf-8") as fh:
            fh.write(new)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    ap.add_argument("--strict", action="store_true", help="warnings also fail")
    ap.add_argument("--strict-except", action="append", default=[], choices=WARNING_RULES, metavar="RULE",
                    help="with --strict: the warnings of this rule are printed but do not fail (repeatable; one of %s)" % ", ".join(WARNING_RULES))
    ap.add_argument("--write-lines", action="store_true", help="rewrite the status (Stage: or Mode:) and Next: lines from the catalog first")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--quiet", action="store_true", help="print errors and the summary only (and the warnings that --strict-except "
                                                         "exempts or that --strict makes fail)")
    ap.add_argument("--report", choices=("sizes", "module-sizes"),
                    help="sizes: print the size table (SKILL.md bytes, lines, ~tokens as an estimate of bytes / 4; long references and "
                         "their contents list); module-sizes: the module and function ceilings of tools/module_sizes.json with the "
                         "size now and the slack. Exit 0; no other rule runs")
    a = ap.parse_args(argv)
    if a.strict_except and not a.strict:
        print("error: --strict-except needs --strict", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(a.root, "skills")):
        print("error: no skills/ folder under %s" % a.root, file=sys.stderr)
        return 2
    if a.report == "module-sizes":
        try:
            if a.format == "json":
                limits, rows, problems = module_size_facts(a.root)
                print(json.dumps({"limits": limits, "rows": rows, "problems": [{"path": p, "message": m} for p, m in problems]}, indent=2))
            else:
                print(module_size_report_text(a.root))
        except (OSError, ValueError) as exc:
            print("error: cannot read %s: %s" % (MODULE_SIZES, exc), file=sys.stderr)
            return 2
        return 0
    if a.report == "sizes":
        if a.format == "json":
            skills, references = size_facts(a.root)
            print(json.dumps({"limits": size_limits(), "skills": skills, "references": references}, indent=2))
        else:
            print(size_report_text(a.root))
        return 0
    rep, info = lint(a.root, a.write_lines)
    exempt = set(a.strict_except)
    failing = [w for w in rep.warnings if w["rule"] not in exempt] if a.strict else []
    if a.format == "json":
        print(json.dumps({"errors": rep.errors, "warnings": rep.warnings, "info": info}, indent=2))
    else:
        for e in rep.errors:
            print("ERROR %-12s %s: %s" % (e["rule"], e["where"], e["message"]))
        for w in rep.warnings:
            if not a.quiet or w["rule"] in exempt or (a.strict and w["rule"] not in exempt):
                print("warn  %-12s %s: %s" % (w["rule"], w["where"], w["message"]))
        print("lint_skillset: %d skills, %d errors, %d warnings" % (info["skills"] if info else 0, len(rep.errors), len(rep.warnings)))
    return 1 if rep.errors or failing else 0


if __name__ == "__main__":
    sys.exit(main())
