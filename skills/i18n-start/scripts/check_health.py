#!/usr/bin/env python3
"""Where a repository's localization stands, offline and read-only: the scopes (packages), the state of each, a health check
of eight concerns, Do first with ready commands for the other i18n skills, and a one-page summary.

Usage:
  check_health.py [PATH] [--format json|text|md] [--source-lang CODE] [--max-files N] [--no-root-lookup]
                  [--skills-dir DIR] [--dump-routes]

A scope is a package (the nearest folder with a package manifest, else the repository root) that holds catalogs, an i18n
library or UI code. Its state, from evidence: nothing-to-classify, not-internationalized (UI code, no library, no catalog),
source-only (a library or a source catalog, no target catalog), translated (at least one target catalog). A catalog outranks
a library and a library outranks UI code. A scan that stopped at --max-files marks the states that rest on something not
being found `incomplete evidence`. The source language: --source-lang, a code hint (fallbackLocale, defaultLocale,
fallbackLng, sourceLocale), a catalog named en or en-*, the largest file; two candidates without a hint are `ambiguous`.

Ready commands: the first step of each owner skill, printed only when the skill is installed beside this one (in the folder
that holds this skill's folder, or --skills-dir), its script has every flag, the inputs fit, every path argument may be
printed and nothing the command would walk is a translation-tool file; else the owner's fixed manual step. Commands name
the skills folder "$I18N_SKILLS" (JSON `argv`: {skills}); they run from the repository root, so a sub-folder run below a found
root prints none (the fixed "rerun from the root" step instead). Nothing is started.

Translation-tool files (crowdin.yml, .phrase.yml, .tx/config, localazy.json, .weblate and the like) are recognised by name
and never opened. The output holds counts, states, locale codes and repository-relative paths whose every part is a
conventional name (anything else is printed as <dir> or <file>): never a key, a string value, a code literal, an absolute
path, a URL or a host. --format md prints the one-page summary skeleton (check it with check_summary.py); the tool accuracy
notes follow after a marker line and belong in a separate file.

Exit codes: 0 the state of every scope was found, 2 usage error, 3 cannot tell (nothing to classify; the questions are
printed). It never writes, runs nothing and uses no network.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
import os
import re
import shlex
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I (isolated mode) does not add the script folder
import repo_scan  # noqa: E402
import routes  # noqa: E402
import sweep  # noqa: E402

SCHEMA = 1
PYTHON_FLOOR = (3, 9)
MAX_SETS = 3                  # catalog sets expanded into lint commands; the rest are counted
MAX_PATHS = 8                 # scan paths per scope
CANNOT_TELL_OFFLINE = ("What a translation tool holds: which languages it serves, translation progress and review state, and "
                       "the notes, glossary and screenshots kept there.")
LINT_FLAGS = ("--no-config", "--source", "--source-lang", "--targets", "--unused", "--missing-keys", "--format")
GLOSSARY_EXT = (".arb", ".json", ".po", ".pot", ".properties", ".strings", ".xlf", ".xliff", ".xml", ".yaml", ".yml")
SUMMARY_MARKER = ("<!-- tool-accuracy-notes: save everything below as a separate file (tool-accuracy-notes.md); it is not part "
                  "of the one-page summary -->")


class QuietParser(argparse.ArgumentParser):
    """A usage error prints one fixed sentence and never echoes an argument."""

    def error(self, message):
        sys.stderr.write("check_health.py: bad option (see --help)\n")
        sys.exit(2)


def build_parser():
    ap = QuietParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default=".", help="the repository root (default: the current folder)")
    ap.add_argument("--format", choices=("json", "text", "md"), default="text",
                    help="md: the one-page summary skeleton, pre-filled; the tool accuracy notes follow after a marker line")
    ap.add_argument("--source-lang", metavar="CODE", help="the source language of every catalog group that has it")
    ap.add_argument("--max-files", type=int, default=60000, help="stop the scan after this many files (default 60000)")
    ap.add_argument("--no-root-lookup", action="store_true",
                    help="do not look above PATH for the repository root (by default a sub-folder run says so on its first line)")
    ap.add_argument("--skills-dir", metavar="DIR", help="the folder that holds the skills (default: the folder that holds this "
                                                         "skill's folder, as you see it; a link is not resolved)")
    ap.add_argument("--dump-routes", action="store_true", help="print the routing tables as JSON and exit")
    return ap


def environment(version_info=None):
    vi = version_info if version_info is not None else sys.version_info
    ok = tuple(vi[:2]) >= PYTHON_FLOOR
    return {"python": {"version": "%d.%d" % (vi[0], vi[1]), "status": "ok" if ok else "too-old", "floor": "%d.%d" % PYTHON_FLOOR}}


# ---- the skills root and the siblings --------------------------------------------------------------------------------

def skills_root(arg):
    """--skills-dir, else the folder that holds this skill's folder as the path shows it: no realpath, so a lone link into a
    full checkout does not find skills that were never installed."""
    if arg:
        return os.path.abspath(arg)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def find_siblings(root):
    """{skill: its script path ('' for a skill without one)}: a sibling counts when <root>/<name>/SKILL.md and its script are files."""
    out = {}
    for name, script in sorted(routes.SCRIPTS.items()):
        path = os.path.join(root, name, "scripts", script) if script else ""
        if os.path.isfile(os.path.join(root, name, "SKILL.md")) and (not script or os.path.isfile(path)):
            out[name] = path
    return out


class Commands:
    """The first runnable step of each owner, per scope, as an argument list; or the owner's fixed manual step."""

    def __init__(self, raw, rows, siblings, levels_up=0):
        self.raw, self.scan, self.siblings, self.levels_up = raw, raw["scan"], siblings, levels_up
        self.root = self.scan.root
        self.c2_literal = any(r["id"] == "C2" and r["data"].get("hardcoded") for r in rows)
        self.cover, self.texts, self.entries, self.more = {}, {}, [], 0
        self.scope_dirs = [sc["dir"] for sc in raw["scopes"]]
        # The catalog set of C1's finding: its lint is chosen first, before the three-set limit (one set kept free for it)
        self.target = next((r.get("_target") for r in rows if r["id"] == "C1"), None)
        self.reserved = 1 if self.target else 0

    def has_flags(self, skill, flags):
        path = self.siblings.get(skill)
        if path not in self.texts:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    self.texts[path] = fh.read()
            except (OSError, TypeError):
                self.texts[path] = ""
        return all(f in self.texts[path] for f in flags)

    def add(self, skill, sc, argv=None, manual=None, group=None):
        e = {"skill": skill, "scope": sc["label"]}
        if group is not None:
            e["group"] = (sc["dir"], group)               # internal: which catalog set (dropped from the output)
        if skill not in self.siblings:
            e["not_installed"] = True
        elif argv is not None and self.levels_up:
            e["manual"] = routes.SUBFOLDER_STEP           # its paths would not fit the root it runs from
        elif argv is not None and all(routes.show_locale(v) == v for k, v in zip(argv, argv[1:]) if k == "--source-lang"):
            e["argv"] = ["python3", "-B", "{skills}/%s/scripts/%s" % (skill, routes.SCRIPTS[skill])] + argv
        else:
            e["manual"] = manual or routes.MANUAL[skill]
        self.entries.append(e)

    def screened_paths(self, sc):
        """The topmost folders and code files of the scope that a sibling may walk: the scope itself when its complete walk
        is clean, else its children one level down (other scopes, hidden and skipped folders left out), at most MAX_PATHS."""
        d = sc["dir"]
        nested = [x for x in self.scope_dirs if x != d and repo_scan.under(x, d)]
        whole = repo_scan.coverage(self.root, d, self.cover)
        if not nested and whole["complete"] and whole["clean"] and whole["code"] and routes.path_permitted(d or ".", is_file=False):
            return [d or "."]
        paths = []
        base = os.path.join(self.root, d) if d else self.root
        for name in sorted(os.listdir(base)):
            rel = "%s/%s" % (d, name) if d else name
            if name.startswith(".") or name in repo_scan.SKIP_DIRS or os.path.islink(os.path.join(self.root, rel)):
                continue
            if any(repo_scan.under(x, rel) for x in nested):
                continue
            if os.path.isdir(os.path.join(self.root, rel)):
                cov = repo_scan.coverage(self.root, rel, self.cover)
                ok = cov["complete"] and cov["clean"] and cov["code"]
            else:
                ext = os.path.splitext(name)[1].lower()
                ok = (ext in repo_scan.UI_EXT or ext in repo_scan.SCRIPT_EXT) and not routes.tool_file(rel)
            if ok and routes.path_permitted(rel, is_file=not os.path.isdir(os.path.join(self.root, rel))):
                paths.append(rel)
        return paths[:MAX_PATHS]

    def code_folder(self, sc):
        pre = sc["dir"] + "/" if sc["dir"] else ""
        return pre + "src" if any(f.startswith(pre + "src/") for f in self.scan.files) else (sc["dir"] or ".")

    def lint(self, sc):
        skill = "i18n-lint-catalogs"
        for gi, g in enumerate(sc["groups"]):
            if not g["targets"]:
                continue                            # a source-only set: no lint command, never an empty --targets
            if (sc["dir"], gi) == self.target:
                self.reserved = 0                   # C1's set: always taken, in its place
            elif self.sets + self.reserved >= MAX_SETS:
                self.more += 1
                continue
            self.sets += 1
            if skill in self.siblings and not self.has_flags(skill, LINT_FLAGS):
                self.add(skill, sc, manual="%s; %s" % (routes.LINT_UPDATE, routes.MANUAL[skill]), group=gi)
                continue
            targets = [rel for rel, lg, _ in g["items"] if lg != g["source_key"]]
            src = g["source_files"][0] if g["source_files"] else None
            if (g["source_lang"] is None or src is None or g["items"][0][2] == "xcstrings"
                    or not all(routes.path_permitted(p) for p in [src] + targets)):
                self.add(skill, sc, group=gi)
                continue
            if any(repo_scan.broken(self.scan, p) for p in [src] + targets):
                self.add(skill, sc, manual=routes.REPAIR_STEP, group=gi)
                continue
            argv = ["--no-config", "--source", src, "--source-lang", g["source_lang"], "--targets"] + targets
            code = self.code_folder(sc)
            if routes.path_permitted(code, is_file=False):
                argv += ["--unused", code]
            self.add(skill, sc, argv + ["--missing-keys", "--format", "text"], group=gi)

    def ancestors_clean(self, paths):
        """The scanner looks for a workspace root above its path itself (scan.py's monorepo_root: the path's folder and up to
        11 above it, each package.json opened): no package.json on that way may resolve to a translation-tool file."""
        for p in paths:
            d = os.path.abspath(os.path.join(self.root, p))
            d = d if os.path.isdir(d) else os.path.dirname(d)
            for _ in range(12):
                pj = os.path.join(d, "package.json")
                if os.path.lexists(pj) and routes.tool_file(os.path.realpath(pj)):
                    return False
                if os.path.dirname(d) == d:
                    break
                d = os.path.dirname(d)
        return True

    def code_skills(self, sc):
        paths = self.screened_paths(sc)
        lang = None
        if sc["groups"]:
            lang = sc["source_lang"]
        for skill, wanted in (("i18n-scan-patterns", True),
                              ("i18n-externalize-strings", sc["state"] == "not-internationalized" or self.c2_literal)):
            if not wanted:
                continue
            flags = ("--no-all-scopes", "--format") + (("--source-lang",) if lang else ()) if skill == "i18n-scan-patterns" else ("--format",)
            if (not paths or (sc["groups"] and lang is None) or (skill in self.siblings and not self.has_flags(skill, flags))
                    or (skill == "i18n-scan-patterns" and not self.ancestors_clean(paths))):
                self.add(skill, sc)
            elif skill == "i18n-scan-patterns":
                self.add(skill, sc, ["--no-all-scopes"] + paths + (["--source-lang", lang] if lang else []) + ["--format", "text"])
            else:
                self.add(skill, sc, paths + ["--format", "text"])

    def glossary(self, sc):
        skill = "i18n-extract-glossary"
        src = [g["source_files"][0] for g in sc["groups"] if g["source_files"] and g["source_lang"]
               and g["source_files"][0].lower().endswith(GLOSSARY_EXT)]
        src = [p for p in src if routes.path_permitted(p) and not repo_scan.link_to_tool_file(self.root, p)]
        if not src or not sc["source_lang"] or (skill in self.siblings and not self.has_flags(skill, ("--source-lang", "--format"))):
            self.add(skill, sc)
            return
        if any(repo_scan.broken(self.scan, p) for p in src):     # every source file the command takes, not only the first
            self.add(skill, sc, manual=routes.REPAIR_STEP)
            return
        project = glossary_project(os.path.join(self.root, src[0]))
        pkg = os.path.join(project, "package.json")    # read even without project signals
        if os.path.islink(pkg) and routes.tool_file(os.path.realpath(pkg)):
            self.add(skill, sc)
            return
        inside = os.path.commonpath([project, self.root]) == self.root
        rel = os.path.relpath(project, self.root).replace(os.sep, "/")
        cov = repo_scan.coverage(self.root, "" if rel == "." else rel, self.cover) if inside else None
        signals = [] if cov and cov["complete"] and cov["clean"] else ["--no-project-signals"]
        if signals and skill in self.siblings and not self.has_flags(skill, signals):
            self.add(skill, sc)
            return
        self.add(skill, sc, src + ["--source-lang", sc["source_lang"], "--format", "json"] + signals)

    def style(self, sc):
        skill = "i18n-write-style-guide"
        for g in sc["groups"]:
            m = re.match(r"^(.*)/\{lang\}(?:\.json|/[^/{}]+\.json)$", g["pattern"])
            if not m or not g["source_lang"] or g["source_key"] is None:
                continue
            folder = m.group(1)
            cov = repo_scan.coverage(self.root, folder, self.cover)
            if (cov["complete"] and cov["clean"] and routes.path_permitted(folder or ".", is_file=False)
                    and not (skill in self.siblings and not self.has_flags(skill, ("--source-lang",)))):
                pre = folder + "/" if folder else ""
                if any(repo_scan.broken(self.scan, f) for f in self.scan.files if f.startswith(pre) and f.endswith(".json")):
                    self.add(skill, sc, manual=routes.REPAIR_STEP)          # the evidence script reads every JSON file there
                else:
                    self.add(skill, sc, [folder or ".", "--source-lang", g["source_lang"]])
                return
        self.add(skill, sc)

    def build(self):
        self.sets = 0
        for sc in self.raw["scopes"]:
            if sc["state"] == "translated":
                self.lint(sc)
            if sc["state"] in ("source-only", "translated", "not-internationalized"):
                self.code_skills(sc)
            if sc["state"] in ("source-only", "translated"):
                self.glossary(sc)
                self.style(sc)
        return self.entries


GLOSSARY_MARKERS = ("package.json", "pyproject.toml", "pom.xml", "build.gradle", "Cargo.toml", "go.mod", "composer.json", "pubspec.yaml")


def glossary_project(path):
    """The project folder extract_terms.py reads code and docs from: the nearest folder at or above the catalog's folder with a
    project marker or .git, at most six levels up and never above HOME, else the catalog's folder (its own rule, mirrored)."""
    home = os.path.expanduser("~")
    d = os.path.dirname(path)
    for _ in range(6):
        if any(os.path.exists(os.path.join(d, m)) for m in GLOSSARY_MARKERS) or os.path.isdir(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d or d == home:
            break
        d = parent
    return os.path.dirname(path)


def printed(argv):
    """The argument list as one shell line: the skills folder as "$I18N_SKILLS", every other argument quoted for the shell."""
    script = '"$I18N_SKILLS"/' + argv[2][len("{skills}/"):]
    return " ".join(argv[:2] + [script] + [shlex.quote(a) for a in argv[3:]])


def run_of(entry):
    if entry.get("not_installed"):
        return {"not_installed": entry["skill"]}
    return {"argv": entry["argv"]} if "argv" in entry else {"manual": entry["manual"]}


def run_text(run):
    if "not_installed" in run:
        return "not installed: %s" % run["not_installed"]
    return printed(run["argv"]) if "argv" in run else "manual: %s" % run["manual"]


# ---- the result and its three formats -----------------------------------------------------------------------------------

def scope_public(sc):
    return {"label": sc["label"], "state": sc["state"], "confidence": sc["confidence"], "incomplete_evidence": sc["incomplete"],
            "evidence": sc["evidence"], "source_language": routes.show_locale(sc["source_lang"]) if sc["source_lang"] else None,
            "source_reason": sc["source_reason"], "languages": [routes.show_locale(l) for l in sc["languages"]],
            "catalog_groups": len(sc["groups"]), "strings": sc["strings"], "libraries": sorted(sc["libraries"]),
            "ui_files": sc["ui_files"], "next": [n["skill"] for n in routes.STATE_NEXT[sc["state"]]]}


def scopes_line(res):
    parts = []
    for sc in res["scopes"]:
        parts.append("%s %s%s" % (sc["label"], sc["state"], " (incomplete evidence)" if sc["incomplete"] else ""))
    head = "Scopes"
    if res["levels_up"]:
        head += " (this folder only; the repository root is %d folder(s) up: run from the root to see every scope)" % res["levels_up"]
    return "%s: %s" % (head, "; ".join(parts))


def build_result(raw, levels_up, siblings):
    scan = raw["scan"]
    scopes = raw["scopes"]
    rows = sweep.run(raw)
    cmds = Commands(raw, rows, siblings, levels_up)
    entries = cmds.build()
    targets = {r["id"]: r.pop("_target") for r in rows if "_target" in r}
    do_first = sweep.do_first(rows, scopes)
    for d in do_first:
        mine = [e for e in entries if e["skill"] == d["skill"]] if d["skill"] else []
        if d["concern"] in targets and d["skill"] == "i18n-lint-catalogs":
            mine = [e for e in mine if e.get("group") == targets[d["concern"]]]    # the set the finding is in, or its manual step
        if d["skill"] and d["skill"] not in siblings:
            d["run"] = {"not_installed": d["skill"]}
        elif mine:
            d["run"] = run_of(next((e for e in mine if "argv" in e), mine[0]))
        elif d["skill"]:
            d["run"] = {"manual": routes.MANUAL[d["skill"]]}
    res = {"tool": "i18n-start", "schema": SCHEMA, "levels_up": levels_up, "scopes": scopes}
    out = {"tool": "i18n-start", "schema": SCHEMA,
           "scan": {"mode": "subfolder" if levels_up else "whole", "levels_up": levels_up, "files": len(scan.files) + len(scan.tool_files),
                    "truncated": scan.truncated},
           "scopes_line": scopes_line(res), "scopes": [scope_public(sc) for sc in scopes],
           "translation_tools": [{"file": routes.show_path(r), "tool": routes.TOOL_FILES[routes.tool_file(r)]} for r in scan.tool_files],
           "sweep": rows, "do_first": do_first, "no_skill_for": sweep.no_skill_for(rows),
           "commands": [dict({"skill": e["skill"], "scope": e["scope"]}, **run_of(e)) for e in entries], "more_catalog_sets": cmds.more,
           "siblings": {"installed": sorted(siblings), "not_installed": sorted(set(routes.SCRIPTS) - set(siblings))},
           "flags": raw["flags"], "not_checked": raw["not_checked"],
           "cannot_tell": raw["cannot_tell"] + [CANNOT_TELL_OFFLINE], "environment": environment()}
    if levels_up and rows:
        out["not_checked"].append("CI at the repository root: this run read only this folder (C8 sees its own CI files)")
    nothing = all(sc["state"] == "nothing-to-classify" for sc in scopes)
    out["questions"] = list(routes.QUESTIONS) if nothing else []
    out["exit"] = 3 if nothing else 0
    return out


def text_health(out, L):
    if out["sweep"]:
        L.append("Health check (the scopes in source-only or translated; offline counts, heuristics):")
        L.append("| Concern | Severity | Result | Owner |")
        L.append("|---|---|---|---|")
        for r in out["sweep"]:
            L.append("| %s %s | %s | %s | %s |" % (r["id"], r["name"], r["severity"], r["result"], ", ".join(r["owners"]) or "no skill in this set"))
    if out["no_skill_for"]:
        L.append("No skill in this set for:")
        L += ["  - %s: %s" % (x["concern"], x["advice"]) for x in out["no_skill_for"]]
    L.append("Do first:" if out["do_first"] else "Do first: " + routes.NOTHING_FIRST)
    if any("run" in d for d in out["do_first"]) or out["commands"]:
        L.append("  (%s)" % routes.PREREQUISITE)
    for i, d in enumerate(out["do_first"], 1):
        L.append("  %d. %s%s - %s" % (i, d["skill"] or "no skill in this set", " [%s %s]" % (d["concern"], d["severity"]) if d["concern"] else "",
                                      d.get("advice") or d["why"]))
        if "run" in d:
            L.append("       run: " + run_text(d["run"]))
    if out["commands"]:
        L.append("Ready commands (the first step of each owner, per scope):")
        L += ["  - %s, %s: %s" % (c["skill"], c["scope"], run_text(c)) for c in out["commands"]]
        if out["more_catalog_sets"]:
            L.append("  - and %d more catalog set(s): the same lint command for each" % out["more_catalog_sets"])
    sib = out["siblings"]
    L.append("Skills beside this one: %s; not installed: %s" % (", ".join(sib["installed"]) or "none", ", ".join(sib["not_installed"]) or "none"))


def format_text(out):
    L = [out["scopes_line"]]
    if out["exit"] == 3:
        L.append("Cannot tell: nothing to classify (no UI code, no i18n library, no catalog was found).")
        L.append("Ask:")
        L += ["  - " + q for q in out["questions"]]
    else:
        L.append("State per scope:")
        for sc in out["scopes"]:
            src = ("source %s [%s]" % (sc["source_language"], sc["source_reason"]) if sc["source_language"] else
                   "source language not named") if sc["catalog_groups"] else "no catalog"
            L.append("  - %s: %s (confidence %s%s); %s; %s; %d string(s); languages: %s" % (
                sc["label"], sc["state"], sc["confidence"], ", incomplete evidence" if sc["incomplete_evidence"] else "",
                "; ".join(sc["evidence"]) or "no evidence", src, sc["strings"], ", ".join(sc["languages"]) or "none"))
        text_health(out, L)
        L.append("Next:")
        for sc in out["scopes"]:
            for skill in sc["next"]:
                why = next(n["why"] for n in routes.STATE_NEXT[sc["state"]] if n["skill"] == skill)
                L.append("  - %s (%s): %s - %s" % (sc["label"], sc["state"], skill, why))
    for t in out["translation_tools"]:
        L.append("Translation tools seen: %s (%s)" % (t["file"], t["tool"]))
    L.append("Flags: " + ("; ".join("%s (%s)" % (k, "; ".join(v)) for k, v in sorted(out["flags"].items())) or "none"))
    if out["cannot_tell"]:
        L.append("Cannot tell offline:")
        L += ["  - " + c for c in out["cannot_tell"]]
    if out["not_checked"]:
        L.append("Not checked:")
        L += ["  - " + c for c in out["not_checked"]]
    py = out["environment"]["python"]
    L.append("Environment: Python %s %s (needs %s+)" % (py["version"], "OK" if py["status"] == "ok" else "TOO OLD", py["floor"]))
    return "\n".join(L) + "\n"


def short(r):
    """The counts of one concern for the one-page table: numbers and fixed words only."""
    d = r["data"]
    if r["id"] == "C1":
        return ("%d placeholder, %d tag (%d html, %d other), %d stale, %d missing, %d plural-literal-one" % (
            d["placeholder"], d["tag"], d["html_in_translation"], d["other_tag"], d["stale"], d["missing"], d["plural_literal_one"])
            if d["targets_read"] else "no catalog pair readable")
    if r["id"] == "C2":
        return "%d literal, %d concatenation, %d manual plural" % (d["hardcoded"], d["concat"], d["plural_cond"])
    if r["id"] == "C3":
        return "glossary file: %s; %d brand-like terms" % ("yes" if d["glossary_files"] else "no", d["terms"])
    if r["id"] == "C4":
        return "style-guide file: %s; %d target languages" % ("yes" if d["style_files"] else "no", d["target_languages"])
    if r["id"] == "C5":
        return ("%d of %d strings with a note in repo files" % (d["notes"], d["strings"]) if d["strings"]
                else "unknown in repo files: no format with note syntax")
    if r["id"] == "C6":
        return ("%d translation-tool files seen by name, never opened" % d["tool_files"] if d.get("tool_files")
                else "none found by name")
    if r["id"] == "C7":
        return "; ".join("%s: %s" % (s["scope"], ("ships %s (%s)" % (", ".join(s["production"]), ", ".join(s["production_at"][:1])))
                                     if s["production"] else "no production list") for s in d["scopes"][:3])
    return "%d CI files; catalog check: %s" % (d["ci_files"], "yes" if d["catalog_checks"] else "no")


def format_md(out):
    """The one-page summary skeleton, then the marker and the tool accuracy notes."""
    L = ["# Localization health", ""]
    if out["exit"] == 3:                                # a capped scan says so before the questions (its states are incomplete)
        warn = ["**Incomplete evidence:** %s." % n for n in out["not_checked"] if "--max-files" in n]
        return "\n".join(L + warn + ([""] if warn else []) + ["Nothing to classify: there is no summary to write. Ask:", ""] +
                         ["- " + q for q in out["questions"]]) + "\n"
    states = "; ".join("%s %s%s" % (sc["label"], sc["state"], " (incomplete evidence)" if sc["incomplete_evidence"] else "")
                       for sc in out["scopes"])
    sub = " (this folder only: run from the repository root)" if out["scan"]["levels_up"] else ""
    L += ["**State and scopes:** %s%s." % (states, sub), "", "## Do first", ""]
    if not out["do_first"]:
        L.append(routes.NOTHING_FIRST)
    else:
        if any("argv" in d.get("run", {}) for d in out["do_first"]):
            L += [routes.PREREQUISITE, ""]
        for i, d in enumerate(out["do_first"], 1):
            r = next((x for x in out["sweep"] if x["id"] == d["concern"]), None)
            why = ("%s %s: %s" % (r["id"], r["severity"], short(r))) if r else d["why"]
            run = d.get("run")
            form = ("`%s`" % printed(run["argv"]) if run and "argv" in run else run_text(run) if run
                    else "no skill in this set: %s" % d.get("advice", ""))
            L.append("%d. %s. %s" % (i, why, form))
    L += ["", "## By concern", "", "| Concern | Severity | Counts | Locations |", "|---|---|---|---|"]
    rows = {r["id"]: r for r in out["sweep"]}
    for c in routes.CONCERNS:
        r = rows.get(c["id"])
        if r is None:
            L.append("| %s %s | unknown | not checked: no scope in source-only or translated%s | - |" % (
                c["id"], c["name"], " (repo files)" if c["id"] == "C5" else ""))
        else:
            L.append("| %s %s | %s | %s | %s |" % (c["id"], c["name"], r["severity"], short(r).replace("|", "/"),
                                                  ", ".join(r["locations"][:2]) or "-"))
    L += ["", "## Not verifiable offline", "", "- " + CANNOT_TELL_OFFLINE]
    if (rows.get("C6") or {}).get("severity", "unknown") == "unknown":
        L.append("- Credentials inside translation-tool files: they are never opened.")
    L += ["", SUMMARY_MARKER, "", "# Tool accuracy notes", ""]
    sib = out["siblings"]
    L.append("- Skills beside this one: %s; not installed: %s." % (", ".join(sib["installed"]) or "none", ", ".join(sib["not_installed"]) or "none"))
    L.append("- html-in-translation follows the rule of i18n-lint-catalogs; missing keys are flat counts per file, so the lint can differ by a few.")
    L += ["- Not checked: " + n for n in out["not_checked"]] + ["- Cannot tell: " + c for c in out["cannot_tell"][:-1]]
    return "\n".join(L) + "\n"


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.dump_routes:
        print(json.dumps(routes.routes_dump(), indent=2, sort_keys=True))
        return 0
    if args.max_files < 1 or (args.source_lang is not None and not routes.lang_token(args.source_lang)):
        sys.stderr.write("check_health.py: bad option (see --help)\n")
        return 2
    if args.source_lang:
        args.source_lang = routes.lang_token(args.source_lang)
    if not os.path.isdir(args.path) or (args.skills_dir is not None and not os.path.isdir(args.skills_dir)):
        sys.stderr.write("check_health.py: unreadable: PATH or --skills-dir is not a folder\n")
        return 2
    root = os.path.abspath(args.path)
    levels_up = 0 if args.no_root_lookup else repo_scan.repo_root_above(root)
    raw = repo_scan.analyse(root, args)
    out = build_result(raw, levels_up, find_siblings(skills_root(args.skills_dir)))
    if args.format == "json":
        print(json.dumps(out, indent=2, sort_keys=True))
    elif args.format == "md":
        sys.stdout.write(format_md(out))
    else:
        sys.stdout.write(format_text(out))
    return out["exit"]


if __name__ == "__main__":
    sys.exit(main())
