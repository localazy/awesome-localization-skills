#!/usr/bin/env python3
"""Scan code and source catalogs for patterns that break translation.

Rules (see rules.json and references/rules.md): R-CONCAT, R-FRAGMENT,
R-PLURAL-CONDITIONAL, R-PLURAL-MISSING, R-HARDCODED, R-FORMAT-CODE, R-FORMAT-CATALOG, R-ORDER,
R-FIXEDWIDTH, R-CASE, R-HTML, R-DYNAMIC-KEY, R-POSITIONAL, R-DATA-TABLE. Regex plus light
tokenizing, no parser: it favours candidates a reviewer can confirm over recall, and it
never rewrites files.

    scan.py PATH [PATH ...] [--diff GIT_RANGE] [--rules IDS] [--min-severity LEVEL]
            [--catalog GLOB] [--include-tests] [--all-scopes] [--format json|text]

Monorepos: every package that has its own localazy.json is a "scope"; findings carry their scope
and the summary / text output group by it. `--all-scopes` also scans the sibling scopes of the
monorepo that the given paths do not cover.

Suppress a finding with `i18n-scan-ignore` on the same line or on a comment-only previous line, or a
whole file with `i18n-scan-ignore-file` in its first 10 lines.

Exit codes: 0 no findings, 1 findings, 2 usage error (bad path, bad git range, unknown rule).
Standard library only (git is needed only for --diff).
"""
import argparse
import bisect
import collections
import fnmatch
import json
import os
import re
import subprocess
import sys
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from redact import redact_finding, text_free  # noqa: E402
from gitdiff import git_added_lines  # noqa: E402
SEV_RANK = {"warning": 0, "info": 1}
SEV_RANK_SORT = {"warning": 2, "info": 1}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".venv", "venv", "__pycache__", "target",
             ".next", ".nuxt", "coverage", ".gradle", "Pods", ".idea", ".svelte-kit", "out", "dev-dist", ".angular",
             ".output", ".turbo", ".cache", ".vercel", ".nx", "storybook-static", "bower_components"}
TEST_DIRS = {"test", "tests", "__tests__", "__mocks__", "e2e", "cypress", "spec", "specs", "stories", "__snapshots__",
             "mock", "mocks", "__fixtures__", "fixtures"}
MAX_BYTES = 1000000
SCRIPT_LITERAL_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs"}
DATA_TABLE_MIN = 60
SCRIPT_TABLE_MIN = 25

JS_EXT = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
TEMPLATE_EXT = {".vue", ".svelte", ".html", ".htm", ".erb", ".twig"}
CODE_EXT = JS_EXT | TEMPLATE_EXT | {".py", ".kt", ".kts", ".java", ".swift", ".php"}
CSS_EXT = {".css", ".scss", ".less"}
CATALOG_EXT = {".json", ".arb", ".properties", ".po", ".pot", ".yml", ".yaml", ".xml", ".strings"}
ISO_LANGS = set(("aa ab af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en eo "
                 "es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv "
                 "ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd "
                 "ne ng nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr "
                 "ss st su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu "
                 "fil yue ast ceb haw hmn").split())
LOCALE_DIRS = {"locales", "locale", "i18n", "l10n", "lang", "langs", "languages", "translations", "messages", "intl", "lproj"}

COUNT_NAME = (r"(?:[\w$.]*?(?:[cC]ount|[tT]otal|[nN]um|[nN]umber|[qQ]ty|[qQ]uantity|[aA]mount|[sS]ize|[lL]ength|[lL]en)"
              r"|n|cnt)")
STOPWORDS_AFTER_COUNT = {"of", "out", "and", "or", "more", "to", "per", "x", "from", "in", "on", "at", "min", "sec",
                         "ms", "s", "m", "h", "d", "mb", "kb", "gb", "px", "off", "new", "total", "left"}
INVARIANT_AFTER_COUNT = {"remaining", "pending", "running", "affected", "missing", "selected", "failed", "done", "left", "active",
                         "queued", "ready", "unused", "total", "free", "completed"}
# English-only word lists. Deliberately without in/on/at ("Sign in", "Turn on", "skin on" are complete labels).
# `this` is not a connector: "Use this", "Resolve this", "...translate this" are complete (object of a verb).
CONNECTORS = ("and", "or", "of", "the", "a", "an", "to", "for", "with", "by", "is", "are",
              "from", "your", "our", "that", "than", "as", "if", "but",
              "have", "has", "had", "will", "was", "were", "been", "can", "must")
LEADING_CONNECTORS = ("and", "or", "of", "with", "from", "than", "if", "but", "that", "which", "then")

CALL_RE = re.compile(r"(?<![\w$])((?:[\w$]+\.)*)(\$t|\$_|\$format|t|__|_e|_|gettext_lazy|gettext|ngettext|ugettext|trans|translate|"
                     r"\$translate|NSLocalizedString|getString|formatMessage|tr)\(")
SINK_RE = re.compile(r"(?<![\w$])(?:[\w$]+\.)*(alert|confirm|prompt|\$?toast\.(?:success|error|info|warning)|notify|"
                     r"message\.(?:success|error|info|warning)|showToast|showMessage|setText|setTitle|setMessage|"
                     r"setHint|setContentDescription|makeText)\(")
TEMPLATE_T_RE = re.compile(r"`(?:[^`\\]|\\.)*`")
ASSIGN_SINK_RE = re.compile(r"\.(textContent|innerText|innerHTML|placeholder)\s*=\s*(?!=)(.*)$")

DEV_LOG = re.compile(r"(?<![\w$])(?:console|logger|log|Log|Timber)\.\w+\(|\bchalk\b|(?<![\w$])pc\.\w+\(")
PRINTF_UNNAMED = re.compile(r"(?<![%\w])%(?![\d]+\$)[-+ 0#]*\d*(?:\.\d+)?(?:hh|h|ll|l)?[sdifuxXeEgGc@]")
COUNT_PLACEHOLDER = re.compile(
    r"(?:\{\{?\s*(?:count|n|num|number|total|quantity|qty|items|itemCount)\s*(?:,\s*number[^}]*)?\}?\}"
    r"|%(?:\d+\$)?[dil]|%l?l?d)\s+([A-Za-z\u00c0-\u024f]{2,})")


# ---------------------------------------------------------------- helpers

def load_rules():
    with open(os.path.join(HERE, "rules.json"), encoding="utf-8") as fh:
        return {r["id"]: r for r in json.load(fh)["rules"]}


def split_top(expr, sep):
    """Split on `sep` characters that are outside strings and brackets."""
    out, cur, depth, quote, i = [], [], 0, None, 0
    while i < len(expr):
        c = expr[i]
        if quote:
            cur.append(c)
            if c == "\\" and i + 1 < len(expr):
                cur.append(expr[i + 1])
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
            cur.append(c)
        elif c in "([{":
            depth += 1
            cur.append(c)
        elif c in ")]}":
            depth -= 1
            cur.append(c)
        elif c == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def call_args(line, open_idx):
    """Text of the argument list starting after line[open_idx] == '(' (None end if unclosed)."""
    depth, quote, i = 1, None, open_idx + 1
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return line[open_idx + 1:i], i
        i += 1
    return line[open_idx + 1:], None


def is_literal(op):
    op = op.strip()
    return len(op) >= 2 and op[0] in "\"'" and op[-1] == op[0]


def literal_body(op):
    return op.strip()[1:-1]


def sentence_like(body):
    letters = re.findall(r"[^\W\d_]", body)
    if len(letters) >= 2 and (body.startswith(" ") or body.endswith(" ")) and re.fullmatch(r"[^\W\d_][\w' ,.:;!?-]*|[ ,.:;!?-]+[^\W\d_][\w' ,.:;!?-]*", body):
        return True                        # "Hi " or " there": prose glued to a variable
    if len(letters) < 3:
        return False
    if re.fullmatch(r"[\w.:/-]+", body) and re.search(r"[._/:-]", body):
        return False                       # key prefix or path fragment such as 'errors.' or 'a/b'
    return " " in body.strip() or (body[:1].isupper() and len(letters) >= 4) or body.endswith((" ", ": "))


def is_fragment_concat(expr):
    ops = [o for o in split_top(expr, "+") if o.strip()]
    if len(ops) < 2:
        return False
    lits = [o for o in ops if is_literal(o)]
    others = [o for o in ops if not is_literal(o) and not re.fullmatch(r"\s*\d+(\.\d+)?\s*", o)]
    return bool(others) and any(sentence_like(literal_body(o)) for o in lits)


def looks_like_text(body):
    letters = re.findall(r"[^\W\d_]", body)
    if len(letters) < 2:
        return False
    if re.fullmatch(r"[\w.:/#@-]+", body) and (re.search(r"[._/:#@-]", body) or body.islower()):
        return False                       # identifiers, keys, paths, css classes
    return " " in body or body[:1].isupper()


PIPE_CONCAT = re.compile(
    r"\|\s*(?:translate|transloco|i18next|t|translocoPipe)\b[^'\"|]*?\)\s*\+\s*[\"'(\w]"          # (k | translate) + ' x'
    r"|[\"']\s*\+\s*\(\s*[\w.$\[\]'\"]+\s*\|\s*(?:translate|transloco|i18next|t|translocoPipe)\b")      # 'x' + (k | translate)
TRANS_WRAPPER = re.compile(r"<(?:Trans|Translation|FormattedMessage|i18n-t|i18n|Translate|I18nT)\b")
LABEL_TAGS = {"button", "a", "label", "legend", "option", "summary", "figcaption", "th", "dt", "p", "li", "h1", "h2", "h3", "h4", "h5", "h6"}


def strip_expressions(text):
    """Remove {{ ... }} and { ... } interpolations (nested braces handled by repetition)."""
    text = re.sub(r"\{\{.*?\}\}", " ", text)
    for _ in range(4):
        new = re.sub(r"\{[^{}]*\}", " ", text)
        if new == text:
            break
        text = new
    return text.strip()


def is_comment_line(stripped, ext):
    if ext in (".py", ".properties") and stripped.startswith("#"):
        return True
    return stripped.startswith(("//", "/*", "*", "<!--", "{/*", "--"))


# ---------------------------------------------------------------- catalog extraction

def is_catalog(path, ext, forced):
    if any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(os.path.basename(path), g) for g in forced):
        return True
    if ext not in CATALOG_EXT:
        return False
    parts = [p.lower() for p in path.replace("\\", "/").split("/")]
    stem = os.path.splitext(parts[-1])[0]
    if ext in (".po", ".pot", ".strings", ".arb"):
        return True
    if ext == ".xml":
        return parts[-1] == "strings.xml" or any(p.startswith("values") for p in parts[:-1])
    in_locale_dir = any(p in LOCALE_DIRS or p.endswith(".lproj") for p in parts[:-1])
    if ext == ".properties":
        return in_locale_dir or bool(re.match(r"^(messages|strings|translations|bundle)([_-][a-z]{2}.*)?$", stem))
    if ext in (".json", ".yml", ".yaml"):
        m = re.fullmatch(r"([a-z]{2,3})([_-][A-Za-z]{2,4})?", stem)
        return in_locale_dir or bool(m and m.group(1) in ISO_LANGS)
    return False


def catalog_entries(lines, ext, path):
    """[(lineno, key, raw_value)] for single-line entries."""
    out = []
    base = os.path.basename(path)
    for no, line in enumerate(lines, 1):
        if ext in (".json", ".arb"):
            m = re.match(r'^\s*"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$', line)
            if m:
                if not m.group(1).startswith("@"):
                    out.append((no, m.group(1), m.group(2)))
            else:               # several pairs on one line (minified or single-line catalog)
                for mm in re.finditer(r'"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"', line):
                    if not mm.group(1).startswith("@"):
                        out.append((no, mm.group(1), mm.group(2)))
        elif ext == ".properties":
            m = re.match(r"^\s*([^#!=:\s][^=:]*?)\s*[=:]\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith(("#", "!")):
                out.append((no, m.group(1), m.group(2)))
        elif ext in (".yml", ".yaml"):
            m = re.match(r"^\s*([^#\s\-][^:]*?):\s+(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|'')*)'|([^\"'|>&*#\s][^#]*?))\s*$", line)
            if m:
                val = next(g for g in m.groups()[1:] if g is not None)
                ind = len(line) - len(line.lstrip(" "))
                for nxt in lines[no:no + 8]:         # a plain scalar may continue on more-indented lines
                    if nxt.strip() and len(nxt) - len(nxt.lstrip(" ")) > ind:
                        val += " " + nxt.strip()
                    else:
                        break
                out.append((no, m.group(1), val))
        elif ext in (".po", ".pot"):
            m = re.match(r'^msgid\s+"((?:[^"\\]|\\.)+)"\s*$', line)
            if m:
                out.append((no, m.group(1), m.group(1)))
        elif ext == ".xml" and base == "strings.xml" or ext == ".xml":
            m = re.search(r'<string\b[^>]*\bname="([^"]*)"[^>]*>(.*?)</string>', line)
            if m:
                out.append((no, m.group(1), m.group(2)))
        elif ext == ".strings":
            m = re.match(r'^\s*"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', line)
            if m:
                out.append((no, m.group(1), m.group(2)))
    return out


# ---------------------------------------------------------------- the scanner

class Finding(dict):
    pass


class Scanner:
    def __init__(self, rules, enabled, catalogs, source_lang=None):
        self.rules, self.enabled, self.catalogs, self.source_lang = rules, enabled, catalogs, source_lang
        self.calls = {}                      # (scope, identifier) -> [call count, set(files)]: for helper call-site counts
        self.scope = None                    # scope of the file being scanned (set by main)
        self.helpers = []                    # (finding, helper name): locale-pinned helpers whose call sites get counted
        self.pointers = {}                   # id -> {"files": set, "values": n}: things another skill should look at
        self.dynamic = collections.Counter() # key prefix -> number of runtime-built key sites
        self._sib = {}

    def make(self, rid, path, line, snippet, message, severity=None):
        r = self.rules[rid]
        message, snippet = redact_finding(message, snippet)      # a credential line is never quoted (redact.py)
        return Finding(file=path, line=line, rule=rid, severity=severity or r["severity"], message=message, snippet=snippet[:160], fix_hint=r["fix_hint"], doc=r["doc"])

    def source_for(self, path):
        """Source language of the catalog directory: --source-lang, else a sibling `xxa` (Developer English) file, else en."""
        if self.source_lang is not None:
            return self.source_lang
        d = os.path.dirname(path) or "."
        if d not in self._sib:
            try:
                names = os.listdir(d)
            except OSError:
                names = []
            dev = sorted({os.path.splitext(n)[0] for n in names if re.fullmatch(r"xx[a-g]\.[A-Za-z]+", n)})
            self._sib[d] = dev[0] if dev else "en"
        return self._sib[d]

    def scan_file(self, path, text):
        ext = os.path.splitext(path)[1].lower()
        lines = text.split("\n")
        if any("i18n-scan-ignore-file" in l for l in lines[:10]):
            return []
        found = []
        if is_catalog(path, ext, self.catalogs):
            lang = self.catalog_lang(path)
            n_x = len(re.findall(r"<x\s+id=", text))
            if n_x:                                        # count VALUES (lines holding a marker), not the markers themselves
                ptr = self.pointers.setdefault("xliff-tag-leak", {"files": set(), "values": 0, "markers": 0})
                ptr["files"].add(path)
                ptr["values"] += sum(1 for l in lines if re.search(r"<x\s+id=", l))
                ptr["markers"] += n_x
            src = self.source_for(path)
            if src and lang and lang.lower() != src.lower().replace("_", "-"):
                return []                    # translated catalogs: findings belong to the source catalog
            found += self.catalog_rules(path, ext, lines)
            for f in found:
                f["kind"] = "catalog"
        elif ext in CODE_EXT:
            found += self.code_rules(path, ext, lines)
            for f in found:
                f["kind"] = "code"
            self.count_calls(path, text)
        elif ext in CSS_EXT and "R-FIXEDWIDTH" in self.enabled:
            found += self.css_rules(path, lines)
            for f in found:
                f["kind"] = "code"
        hard_lines = {f["line"] for f in found if f["rule"] in ("R-HARDCODED", "R-DATA-TABLE")}
        found = [f for f in found if not (f["rule"] == "R-DEFAULT-STRING" and f["line"] in hard_lines)]
        mail_text = {f["line"] for f in found if f["rule"] == "R-MAILTO" and "link text" in f["message"]}
        found = [f for f in found if not (f["rule"] == "R-HARDCODED" and f["line"] in mail_text)]      # the mailto message is the specific one
        out, seen = [], set()
        for f in found:
            no = f["line"]
            if (no, f["rule"]) in seen and f["rule"] == "R-CONCAT":
                continue                     # one R-CONCAT per line, whichever detector saw it first
            seen.add((no, f["rule"]))
            here = lines[no - 1] if 0 < no <= len(lines) else ""
            prev = lines[no - 2] if no >= 2 else ""
            # the previous-line marker counts only when that line is a comment of its own, so a marker at the end
            # of a code line does not hide the next line's finding
            if "i18n-scan-ignore" in here or ("i18n-scan-ignore" in prev and is_comment_line(prev.strip(), ext)):
                continue
            out.append(f)
        return self.merge_repeats(out)

    @staticmethod
    def merge_repeats(found):
        """One finding per file for repeats that are the same observation: the same default text or mailto address several
        times, and fragment-named keys used in code (counted, first line kept, keys listed)."""
        merged, res = {}, []
        for f in found:
            if f["rule"] in ("R-DEFAULT-STRING", "R-MAILTO") and f["severity"] == "info" or f["rule"] == "R-DEFAULT-STRING":
                k = (f["rule"], f["message"])
            elif f["rule"] == "R-FRAGMENT" and f.get("kind") == "code" and f["message"].startswith("key '"):
                k = ("R-FRAGMENT", "code-keys")
            else:
                res.append(f)
                continue
            if k in merged:
                merged[k]["count"] = merged[k].get("count", 1) + 1
                merged[k]["_merged"] = True
                merged[k].setdefault("_keys", []).append(f["message"].split("'")[1] if "'" in f["message"] else "")
            else:
                merged[k] = f
                f["_keys"] = [f["message"].split("'")[1] if "'" in f["message"] else ""]
                res.append(f)
        for f in res:
            keys = f.pop("_keys", None)
            n = f.get("count", 1) if f.pop("_merged", False) else 1
            if n > 1 and f["rule"] == "R-FRAGMENT":
                f["message"] = ("%d keys named as pieces of a sentence (%s%s): the sentences are assembled from fragments around these "
                                "calls; translate each as one message with placeholders" % (n, ", ".join(dict.fromkeys(keys))[:120], ", ..." if len(keys) > 5 else ""))
            elif n > 1:
                f["message"] += " (%d times in this file)" % n
        return res

    CALL_NAME = re.compile(r"(?<![\w$])([A-Za-z_$][\w$]*)\s*\(")

    def count_calls(self, path, text):
        seen = set()
        for m in self.CALL_NAME.finditer(text):
            name = m.group(1)
            if re.search(r"\bfunction\*?\s+$", text[max(0, m.start() - 12):m.start()]):
                continue                     # `function name(` defines, not calls
            ent = self.calls.setdefault((self.scope, name), [0, set()])
            ent[0] += 1
            if name not in seen:
                ent[1].add(path)
                seen.add(name)

    # ---- catalogs -----------------------------------------------------
    def catalog_rules(self, path, ext, lines):
        out = []
        entries = catalog_entries(lines, ext, path)
        keys = {k for _, k, _ in entries}
        for no, key, raw in entries:
            if not raw.strip():
                continue
            if "R-FRAGMENT" in self.enabled:
                lang = self.catalog_lang(path)
                msg = self.fragment_problem(raw, english=lang in (None, "en") or lang == self.source_for(path))
                if msg:
                    sev = "info" if msg.startswith("stray trailing space") else None
                    out.append(self.make("R-FRAGMENT", path, no, lines[no - 1], msg, sev))
            if "R-FRAGMENT" in self.enabled and self.FRAGMENT_KEY.search(key.split(".")[-1]) and not re.search(r"\b(?:suffix|prefix|part)\b", raw, re.I):
                out.append(self.make("R-FRAGMENT", path, no, lines[no - 1],
                                     "key '%s' is named as a piece of a sentence: assembled from fragments, so word order and grammar are fixed "
                                     "for every language; make it one message with a placeholder" % key.split(".")[-1], "info"))
            if "R-FORMAT-CATALOG" in self.enabled and ext in (".json", ".yml", ".yaml", ".arb"):
                fmt_msg = self.catalog_format_problem(raw)
                if fmt_msg:
                    out.append(self.make("R-FORMAT-CATALOG", path, no, lines[no - 1], fmt_msg, "info"))
            if "R-POSITIONAL" in self.enabled and ext in (".json", ".yml", ".yaml", ".arb") and self.positional(raw):
                out.append(self.make("R-POSITIONAL", path, no, lines[no - 1],
                                     "positional placeholder %s: it does not say what it stands for, translators rename it "
                                     "({0} became {guestName} in a translation) and the runtime then prints it raw; use a named placeholder" %
                                     self.positional(raw)[0]))
            if "R-PLURAL-MISSING" in self.enabled and self.plural_missing(key, raw, keys, lines, no, ext):
                out.append(self.make("R-PLURAL-MISSING", path, no, lines[no - 1],
                                     "message counts something (%s) but has no plural forms" %
                                     COUNT_PLACEHOLDER.search(raw).group(0).strip()))
            if "R-ORDER" in self.enabled and self.unnamed_count(raw) >= 2:
                out.append(self.make("R-ORDER", path, no, lines[no - 1],
                                     "%d unnamed positional placeholders; translators cannot reorder them"
                                     % self.unnamed_count(raw)))
            if "R-PLURAL-CONDITIONAL" in self.enabled and re.search(r"\b[A-Za-z]{3,}\(s\)", raw):
                out.append(self.make("R-PLURAL-CONDITIONAL", path, no, lines[no - 1],
                                     "'(s)' pseudo-plural cannot be translated"))
        return out

    @staticmethod
    def catalog_format_problem(raw):
        """Values that carry a number format, not words: a hard-coded currency amount, `{done} / {total}`, `{n}M`."""
        if re.search(r"\$\{[A-Za-z_]\w*\}", raw):
            return ("'$' directly before a placeholder (`${name}`): JavaScript template syntax that leaked into the catalog (the runtime "
                    "prints the dollar sign) or a hard-coded currency symbol; format currency with Intl.NumberFormat and pass the number")
        if re.search(r"(?<![\w{$])[$\u20ac\u00a3\u00a5]\s?\d", raw):
            return "currency amount written into the text: format it with Intl.NumberFormat (style 'currency') and pass the number"
        if re.search(r"\{\{?\s*[A-Za-z_]\w*\s*\}?\}[MKB]\s+[a-z]{3,}", raw):
            return "abbreviated number written into the text ('{n}M downloads'): format with Intl.NumberFormat notation 'compact' so languages choose their own abbreviation"
        stripped = re.sub(r"\{\{?[^{}]*\}?\}|%[sd@]|<[^>]*>", "", raw)
        if raw.count("{") >= 2 and not re.search(r"[^\W\d_]", stripped) and re.search(r"\S", stripped):
            return "string with no translatable words (placeholders and punctuation only): compose it in code, there is nothing for a translator to do"
        return None

    POSITIONAL = re.compile(r"(?<![\w\])*+?\\])\{\d+\}")

    @classmethod
    def positional(cls, value):
        """`{0}` style placeholders (not regex quantifiers such as `[a-z]{2}`)."""
        return cls.POSITIONAL.findall(value)

    @staticmethod
    def unnamed_count(value):
        v = value.replace("%%", "")
        n = len(PRINTF_UNNAMED.findall(v))
        if n < 2 and "{}" in v:
            n = max(n, v.count("{}"))
        return n

    @staticmethod
    def catalog_lang(path):
        norm = path.replace("\\", "/").split("/")
        # `en-gb.yaml`, `pt-br/messages.yaml`: a regional variant is a translation, not the source catalog
        for part in reversed(norm):
            stem = part.rsplit(".", 1)[0] if "." in part else part
            m = re.fullmatch(r"([a-z]{2,3})[_-]([A-Za-z]{2,4})", stem)
            if m and m.group(1) in ISO_LANGS and (norm[:-1] and (norm[-2].lower() in LOCALE_DIRS or part == norm[-1])):
                return stem.lower().replace("_", "-")
        # a language folder this table does not know (`i18n/diq/`, `i18n/skr-arab/`): its siblings are languages
        if len(norm) >= 3 and norm[-3].lower() in LOCALE_DIRS and re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", norm[-2]):
            try:
                sib = [d for d in os.listdir(os.path.dirname(os.path.dirname(path)) or ".") if d in ISO_LANGS]
            except OSError:
                sib = []
            if len(sib) >= 2:
                return norm[-2]
        for part in reversed(path.replace("\\", "/").split("/")):
            stem = part.rsplit(".", 1)[0] if "." in part else part
            m = re.fullmatch(r"(?:[\w-]*[._-])?([a-z]{2,3})(?:[-_][A-Za-z]{2,4})?", stem)
            if m and m.group(1) in ISO_LANGS:
                return m.group(1)
            if re.fullmatch(r"values-([a-z]{2,3})(?:-r[A-Z]{2})?", stem):
                return stem.split("-")[1]
        return None

    @staticmethod
    def fragment_problem(raw, english=True):
        v = raw
        if not re.search(r"[A-Za-z\u00c0-\u024f]{2}", v):
            return None
        if v != v.strip(" ") and v.strip(" "):
            t = v.strip(" ")
            if v == t + " " * (len(v) - len(t)) and re.match(r"^[A-Z\u00c0-\u00de]", t) and re.search(r"[.!?]$", t):
                return "stray trailing space on a complete sentence: trim it (if the UI really appends text after it, make that one message)"
            return "value has a leading or trailing space: it is meant to be joined to other text"
        words = re.findall(r"[A-Za-z\u00c0-\u024f']+", re.sub(r"\{[^}]*\}|%\w|<[^>]*>", " ", v))
        low = [w.lower() for w in words]
        tail = re.search(r"\b(%s)\s*$" % "|".join(CONNECTORS), v, re.I)
        if not english:
            return None
        short_label = len(low) <= 3 and tail and tail.group(1).lower() in ("by", "for", "with", "as", "to", "from", "in", "on", "at", "is", "are")
        if len(low) >= 2 and tail and not short_label:     # "Sort by", "Created By", "Known For" are complete labels
            return "value ends with the connector word '%s': the sentence continues elsewhere" % tail.group(1).lower()
        if re.match(r"^\s*[,;.)\]]", v) and not re.match(r"^\s*\.[A-Za-z0-9]{1,5}\b(?:[ ,/]|$)", v):    # `.csv, .xls files` lists extensions
            return "value starts with punctuation: it continues a sentence from elsewhere"
        if len(low) >= 3 and low[0] in LEADING_CONNECTORS and v[:1].islower():
            return "value starts mid-sentence with '%s'" % low[0]
        return None

    @staticmethod
    def plural_missing(key, raw, keys, lines, no, ext):
        last = re.split(r"[.]", key)[-1]
        if re.search(r"(_|\.)?(zero|one|two|few|many|other|plural|0|1)$", key) or last in ("zero", "one", "two", "few", "many", "other"):
            return False
        if key + "_one" in keys or key + "_other" in keys or key + "_plural" in keys:
            return False
        if re.search(r"plural\s*,|\{\s*\w+\s*,\s*select|\bone\s*\{|\|", raw):
            return False
        m = COUNT_PLACEHOLDER.search(raw)
        if not m or m.group(1).lower() in STOPWORDS_AFTER_COUNT:
            return False
        w = m.group(1).lower()
        if w in INVARIANT_AFTER_COUNT or (w.endswith("ed") and len(w) >= 5 and w not in ("speed", "breed")):
            # "{n} cancelled", "{count} remaining": a participle or adjective, not a counted noun, unless a noun follows
            if not re.match(r"\s+[A-Za-z\u00c0-\u024f]{3,}", raw[m.end():]) or re.match(r"\s+(?:and|or|to|from|in|on|at|by|of|with|for)\b", raw[m.end():]):
                return False
        if ext in (".po", ".pot"):
            for nxt in lines[no:no + 4]:
                if nxt.startswith("msgid_plural"):
                    return False
                if not nxt.strip():
                    break
        return True

    # ---- code ----------------------------------------------------------
    def code_rules(self, path, ext, lines):
        out = []
        template = ext in TEMPLATE_EXT
        in_vue_template = 0
        in_block = None
        in_ng_tpl = False                    # Angular `template: \`...\`` inside a .ts component
        lit_hits = []                        # script-literal labels (dropped when the file is a data table)
        dyn = collections.OrderedDict()      # (prefix) -> [finding, count]
        base = os.path.basename(path)
        script_lit = ("R-HARDCODED" in self.enabled and not base.endswith((".d.ts", ".config.ts", ".config.js"))
                      and (ext in SCRIPT_LITERAL_EXT or ext in (".vue", ".svelte")))
        for idx, line in enumerate(lines):
            no = idx + 1
            stripped = line.strip()
            if not stripped:
                continue
            low = stripped.lower()
            tpl_line = False
            if ext == ".ts":
                if not in_ng_tpl:
                    mt = re.search(r"\btemplate\s*:\s*`", line) if "template" in line else None
                    if mt:
                        tpl_line = True
                        in_ng_tpl = "`" not in line[mt.end():]
                else:
                    tpl_line = True
                    if "`" in line:
                        in_ng_tpl = False
            if template:
                if ext == ".vue":
                    if "template" in low:
                        in_vue_template += len(re.findall(r"<template\b", low)) - len(re.findall(r"</template>", low))
                m = re.search(r"<(script|style)\b", low) if "<s" in low else None
                if m and f"</{m.group(1)}>" not in low:
                    in_block = m.group(1)
                if in_block and "</" in low and re.search(r"</(script|style)>", low):
                    in_block = None
                    continue
            if is_comment_line(stripped, ext):
                continue
            in_markup = (template and in_block is None and (ext != ".vue" or in_vue_template > 0 or low.startswith("<template"))) or tpl_line
            if "R-CONCAT" in self.enabled:
                out += self.concat(path, no, line, ext, in_markup)
            dev_log = bool(DEV_LOG.search(line)) if ("." in line or "chalk" in line) else False
            if "R-PLURAL-CONDITIONAL" in self.enabled and not dev_log:
                out += self.plural_conditional(path, no, line, ext, in_markup or ext in (".jsx", ".tsx", ".js"))
            if "R-HARDCODED" in self.enabled:
                out += self.hardcoded(path, no, line, ext, lines, idx, in_markup)
            if "R-FORMAT-CODE" in self.enabled and not dev_log:
                out += self.format_rules(path, no, line, ext, lines, idx)
            if "R-ORDER" in self.enabled:
                out += self.order(path, no, line)
            if "R-POSITIONAL" in self.enabled:
                out += self.positional_code(path, no, line)
            if "R-FIXEDWIDTH" in self.enabled:
                out += self.fixedwidth_inline(path, no, line)
            if "R-CASE" in self.enabled and not dev_log:
                out += self.case_rule(path, no, line)
            if "R-HTML" in self.enabled and (in_markup or ext in (".jsx", ".tsx", ".js")):
                out += self.html_rule(path, no, line)
            if "R-DYNAMIC-KEY" in self.enabled and not dev_log:
                self.dynamic_key(path, no, line, dyn)
            if script_lit and not in_markup and not dev_log and (in_block == "script" or ext in SCRIPT_LITERAL_EXT) and not tpl_line:
                lit_hits += self.script_literal(path, no, line, ext, lines, idx)
            if "R-DEFAULT-STRING" in self.enabled and not in_markup and not dev_log and not tpl_line and ext in SCRIPT_LITERAL_EXT | {".vue", ".svelte"} \
                    and (in_block == "script" or ext in SCRIPT_LITERAL_EXT) and not base.endswith((".d.ts", ".config.ts", ".config.js")):
                out += self.default_string(path, no, line, lines, idx)
            if "R-MAILTO" in self.enabled and "mailto:" in line:
                out += self.mailto(path, no, line)
            if "R-FRAGMENT" in self.enabled and "_" in line and ext in JS_EXT | TEMPLATE_EXT:
                out += self.fragment_key_call(path, no, line)
        for f, n in dyn.values():
            if n > 1:
                f["message"] += " (%d sites in this file)" % n
            f["count"] = n
            out.append(f)
        out += self.file_level(path, ext, lines, lit_hits)
        return out

    # ---- file-level rules ------------------------------------------------
    DATA_LIT = re.compile(r"\b(?:name|label|title|text|description)\s*:\s*(['\"])[^'\"\n]{2,}\1")
    GLYPH_ROW = re.compile(r"['\"][^\x00-\x7f]{1,16}['\"]\s*[:,]\s*['\"][A-Za-z][^'\"\n]{2,}['\"]")      # '🍎': 'red apple', ['🍎', 'red apple']

    def file_level(self, path, ext, lines, lit_hits):
        out = []
        if ext in JS_EXT | {".vue", ".svelte"} and "R-DATA-TABLE" in self.enabled:
            n, first = 0, None
            for no, line in enumerate(lines, 1):
                m = self.DATA_LIT.search(line) if ":" in line else None
                if not m and not line.isascii() and self.GLYPH_ROW.search(line) and not line.lstrip().startswith(("//", "*", "/*")):
                    n += 1
                    first = first or no
                    continue
                if m and not line.lstrip().startswith(("//", "*", "/*")) and re.search(r"[A-Za-z]", m.group(0)):
                    val = re.search(r":\s*(['\"])(.*)\1", m.group(0)).group(2)
                    if re.search(r"\s", val) or val[:1].isupper():     # `name: 'my-route'` is an identifier, not text
                        n += 1
                        first = first or no
            if n >= DATA_TABLE_MIN:
                out.append(self.make("R-DATA-TABLE", path, first, lines[first - 1],
                                     "data table of %d entries with English name/label/title text in code: localise it as a catalog "
                                     "(one key per entry), not as %d findings" % (n, n)))
                out[-1]["count"] = n
                lit_hits = []
        if lit_hits:
            merged = collections.OrderedDict()
            for f in lit_hits:               # the same label repeated in one file is one finding with a count
                k = re.search(r"^\S+: '[^']*'|.*", f["message"]).group(0)   # the whole message when redaction masked the key
                if k in merged:
                    merged[k]["count"] = merged[k].get("count", 1) + 1
                else:
                    merged[k] = f
            lit_hits = list(merged.values())
            for f in lit_hits:
                if f.get("count", 1) > 1:
                    f["message"] += " (%d times in this file)" % f["count"]
            if len(lit_hits) >= SCRIPT_TABLE_MIN and "R-DATA-TABLE" in self.enabled:
                first = lit_hits[0]
                n = len(lit_hits)
                lit_hits = [self.make("R-DATA-TABLE", path, first["line"], first["snippet"],
                                      "%d distinct English labels assigned in code (label/title/text/message...): localise them as a catalog "
                                      "(one key per entry) instead of leaving English in code" % n)]
                lit_hits[0]["count"] = n
        out += lit_hits
        if ext in (".vue", ".svelte", ".html", ".htm") and "R-CONCAT" in self.enabled:
            out += self.multi_t_nodes(path, ext, lines)
        if ext in JS_EXT | {".vue"} and "R-FORMAT-CODE" in self.enabled:
            out += self.locale_table(path, lines)
        return out

    LANG_ROW = re.compile(r"^\s*['\"]?([a-z]{2,3}(?:-[A-Za-z]{2})?)['\"]?\s*:\s*[\w.$]+\s*,?\s*(?://.*)?$")
    LOCALE_TABLE_CONTEXT = re.compile(r"plural|TimeAgo|Intl\.|dateTimeFormats|numberFormats|relativeTime|dayjs|moment|date-fns|numeral", re.I)

    def locale_table(self, path, lines):
        """Three or more consecutive `cs: x,` rows next to formatting/plural code: a per-language table kept in code."""
        text = "\n".join(lines)
        if not self.LOCALE_TABLE_CONTEXT.search(text):
            return []
        run = []
        for no, line in enumerate(lines + [""], 1):
            m = self.LANG_ROW.match(line)
            if m and m.group(1).split("-")[0] in ISO_LANGS:
                run.append((no, m.group(1)))
                continue
            if len({c for _, c in run}) >= 3:
                names = sorted({c for _, c in run})
                return [self.make("R-FORMAT-CODE", path, run[0][0], lines[run[0][0] - 1],
                                  "hard-coded list of locales (%s) next to formatting or plural code: a new language needs a code change "
                                  "here; derive it from the i18n runtime" % ", ".join(names[:6]), "info")]
            run = []
        return []

    SVELTE_TAG_OR_BRACE = re.compile(r"(\{[^{}]*\})|(<[A-Za-z/!][^<>]*>)", re.S)
    TAG_OR_MUSTACHE = re.compile(r"(\{\{.*?\}\})|(<[A-Za-z/!][^<>]*>)", re.S)
    T_IN_EXPR = re.compile(r"(?<![\w$.])(?:\$tc?|\$_|\$format|t|tc|__|translate|\$translate)\(|\|\s*(?:translate|transloco)\b")

    def multi_t_nodes(self, path, ext, lines):
        """Two or more translated pieces in one text node of a Vue/Svelte/Angular template: one sentence assembled in markup."""
        region, depth, block = [], 0, None
        for no, line in enumerate(lines, 1):
            low = line.lower()
            if ext == ".vue":
                depth += len(re.findall(r"<template\b", low)) - len(re.findall(r"</template>", low))
                if depth <= 0 and not low.lstrip().startswith("<template") and "</template>" not in low:
                    continue
            else:
                m = re.search(r"<(script|style)\b", low)
                if m and "</%s>" % m.group(1) not in low:
                    block = m.group(1)
                if block:
                    if re.search(r"</(script|style)>", low):
                        block = None
                    continue
            region.append((no, line))
        if not region:
            return []
        text = "\n".join(l for _, l in region)
        starts, pos = [], 0
        for no, l in region:
            starts.append(pos)
            pos += len(l) + 1
        out, seg = [], []
        rx = self.SVELTE_TAG_OR_BRACE if ext == ".svelte" else self.TAG_OR_MUSTACHE
        prev_end = None
        for m in rx.finditer(text):
            if m.group(1):
                if self.T_IN_EXPR.search(m.group(1)):
                    if seg and re.fullmatch(r"\s*:\s*", text[prev_end:m.start()]):
                        seg = []             # `{{ $t('label') }}: {{ $t('value') }}` is a label and its value, not one sentence
                    seg.append(m.start())
                    prev_end = m.end()
            else:
                if len(seg) >= 2:
                    out.append(seg)
                seg = []
        if len(seg) >= 2:
            out.append(seg)
        found = []
        for seg in out:
            no = region[bisect.bisect_right(starts, seg[0]) - 1][0]
            found.append(self.make("R-CONCAT", path, no, lines[no - 1],
                                   "%d translated pieces in one text node: a sentence assembled in markup fixes word order and "
                                   "punctuation for every language; translate it as one message (i18n-t / Trans with slots)" % len(seg)))
        return found

    _calls_line, _calls_hits = None, ()

    def call_hits(self, line):
        """CALL_RE matches of one line, computed once: six rules ask for them on every line."""
        if line is not self._calls_line:
            self._calls_hits = tuple(CALL_RE.finditer(line)) if "(" in line else ()
            self._calls_line = line
        return self._calls_hits

    def concat(self, path, no, line, ext, in_markup=False):
        out = []
        seen = False
        for m in self.call_hits(line):
            args, end = call_args(line, m.end() - 1)
            first = split_top(args, ",")[0].strip() if args else ""
            start = m.start()
            if first:
                if ext == ".py":
                    if re.match(r"^f[\"']", first) and "{" in first:
                        out.append(self.make("R-CONCAT", path, no, line, "f-string passed to the translation function: the sentence is built before translation, so the msgid changes with the data"))
                        seen = True
                    elif re.match(r"^[\"'].*[\"']\s*%\s*\S", first) and not re.match(r"^[\"'].*[\"']\s*%\s*$", first):
                        out.append(self.make("R-CONCAT", path, no, line, "string formatted with % before translation: translate the template, then format"))
                        seen = True
                    elif re.match(r"^[\"'].*[\"']\s*\.format\(", first):
                        out.append(self.make("R-CONCAT", path, no, line, ".format() applied before translation: translate the template, then format"))
                        seen = True
                if not seen and is_fragment_concat(first):
                    out.append(self.make("R-CONCAT", path, no, line, "message built with + inside the translation call: the translator sees only fragments"))
                    seen = True
                if not seen and ext != ".py" and ext not in (".kt", ".kts", ".java") and re.match(r"^\s*[\"'`].*[\"'`]\s*\.format\(", first):
                    pass
            if end is not None:
                after = line[end + 1:]
                before = line[:start]
                nb, na = re.match(r"^\s*\+(?![+=])\s*(\S.*)$", after), re.search(r"(?<![+])\+\s*$", before)
                if na and re.search(r"(?:^|[{(=,:?]\s*)[\"'][ \t]*[\"']\s*\+\s*$", before):
                    na = None            # a lone leading space literal: ' ' + t('x')
                if nb and re.match(r"^\s*\+\s*[\"'][ \t]*[\"']\s*(?:[)};,]|$)", after):
                    nb = None            # a lone trailing space literal: t('x') + ' '
                if (nb and not re.match(r"^\s*\d+\s*[;,)]", nb.group(1))) or (na and not before.rstrip().endswith("+=")):
                    out.append(self.make("R-CONCAT", path, no, line, "translated text is joined with other text using +: translate whole sentences instead"))
                    seen = True
            if seen:
                break
        if not seen and "(" in line:
            for m in SINK_RE.finditer(line):
                args, end = call_args(line, m.end() - 1)
                first = split_top(args, ",")[0].strip() if args else ""
                if CALL_RE.match(first):
                    continue
                if self.sink_text(first):
                    out.append(self.make("R-CONCAT", path, no, line, "user-facing message assembled with + or interpolation: translate one whole sentence with placeholders"))
                    seen = True
                    break
        if not seen and in_markup and "|" in line and PIPE_CONCAT.search(line):
            out.append(self.make("R-CONCAT", path, no, line, "translated text (pipe) is joined with other text using +: translate whole sentences with placeholders"))
            seen = True
        if not seen and (in_markup or ext in (".jsx", ".tsx", ".js")):
            if self.markup_concat(line):
                out.append(self.make("R-CONCAT", path, no, line, "rendered text is built with + around a literal: translate one whole sentence with placeholders"))
                seen = True
            elif self.pieced_sentence(line):
                out.append(self.make("R-CONCAT", path, no, line, "sentence is assembled from several translated pieces and values: translate one whole sentence with placeholders (or <Trans>/i18n-t components)"))
                seen = True
        if not seen and "`" in line:
            m = TEMPLATE_T_RE.search(line)
            if m and self.template_with_t(m.group(0)):
                out.append(self.make("R-CONCAT", path, no, line, "template literal mixes translated text with other text or values: translate one whole sentence with placeholders"))
                seen = True
        if not seen and ext in (".kt", ".kts", ".java", ".swift"):
            if self.native_ui_text_built(line):
                out.append(self.make("R-CONCAT", path, no, line, "UI text assembled with + or string interpolation: use a string resource with placeholders (getString(R.string.x, a, b) / stringResource)"))
                seen = True
        if not seen and ext == ".py" and re.search(r"(?<![\w.])(?:flash|messages\.(?:error|success|info|warning))\(\s*(?:request\s*,\s*)?f[\"']", line):
            out.append(self.make("R-CONCAT", path, no, line, "f-string passed to a user-facing message: the sentence is built before translation"))
            seen = True
        if not seen and "=" in line:
            m = ASSIGN_SINK_RE.search(line)
            if m and self.sink_text(m.group(2).rstrip("; ")):
                out.append(self.make("R-CONCAT", path, no, line, "UI text assembled with + or interpolation: translate one whole sentence with placeholders"))
        return out

    NATIVE_PROP = re.compile(r"\.(?:text|title|hint|contentDescription|subtitle)\s*=\s*(.*)$")
    NATIVE_CALL = re.compile(r"(?<![\w.])(?:Text|Label)\(\s*(?:text\s*=\s*)?|"
                             r"\b(?:setText|setTitle|setHint|setMessage|setContentDescription)\(\s*|"
                             r"Toast\.makeText\([^,]+,\s*")

    @classmethod
    def native_ui_text_built(cls, line):
        exprs = [m.group(1).strip().rstrip("; ") for m in cls.NATIVE_PROP.finditer(line)]
        for m in cls.NATIVE_CALL.finditer(line):
            open_idx = line.index("(", m.start())
            args, _ = call_args(line, open_idx)
            parts = split_top(args, ",")
            idx = 1 if m.group(0).startswith("Toast") else 0
            if len(parts) > idx:
                exprs.append(re.sub(r"^\s*text\s*=\s*", "", parts[idx]))
        for expr in exprs:
            first = expr.strip()
            if re.match(r"^\"[^\"]*\$(?:\{|[A-Za-z_])[^\"]*\"$", first) and re.search(r"[A-Za-z]{2,}", re.sub(r"\$\{[^}]*\}|\$\w+", " ", first)):
                return True
            ops = [o for o in split_top(first, "+") if o.strip()]
            if len(ops) > 1 and any(is_literal(o) and sentence_like(literal_body(o)) for o in ops) and \
                    any(not is_literal(o) and not CALL_RE.match(o.strip()) for o in ops):
                return True
        return False

    @staticmethod
    def markup_concat(line):
        """{{ 'Error: ' + error }} or {'Total: ' + total} rendered as text (not inside a call or attribute)."""
        for m in re.finditer(r"(?<![=\w$])\{\{?\s*([^{}]*?)\s*\}\}?", line):
            inner = m.group(1)
            if "+" in inner and not CALL_RE.match(inner) and is_fragment_concat(inner):
                return True
        return False

    INLINE_TAGS = r"(?:b|i|u|em|strong|span|a|code|small|mark|kbd|sub|sup)"

    @classmethod
    def pieced_sentence(cls, line):
        calls = list(re.finditer(r"\{\{?\s*(?:[\w$]+\.)*(?:\$t|\$tc|\$_|\$format|t|tc|__|translate|formatMessage)\([^{}]*\)\s*\}\}?", line))
        for a, b in zip(calls, calls[1:]):
            between = line[a.end():b.start()]
            n_expr = len(re.findall(r"\{\{[^{}]*\}\}|\{[^{}]*\}", between))
            rest = re.sub(r"\{\{[^{}]*\}\}|\{[^{}]*\}", " ", between)
            has_tag = "<" in rest
            for _ in range(3):
                rest = re.sub(r"<(%s)\b[^>]*>(.*?)</\1>|<br\s*/?>" % cls.INLINE_TAGS, " \\2 ", rest)
            if "<" in rest or ">" in rest:
                continue
            if re.search(r"[A-Za-z\u00c0-\u024f]{2}", rest):
                continue
            if n_expr >= 1:
                return True
        return False

    @staticmethod
    def template_with_t(lit):
        body = lit[1:-1]
        if not re.search(r"\$\{\s*(?:[\w$]+\.)*(?:t|\$t|\$_|__|translate)\(", body):
            return False
        n_interp = len(re.findall(r"\$\{", body))
        residual = re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", " ", body)
        # `${t('loading')}...`: a hand-appended ellipsis is a fixed punctuation choice (French uses a single character)
        return n_interp >= 2 or bool(re.search(r"[A-Za-z\u00c0-\u024f]{2}", residual)) or bool(re.search(r"\.\.\.|\u2026", residual))

    @staticmethod
    def sink_text(expr):
        if is_fragment_concat(expr):
            return True
        m = re.match(r"^`([^`]*\$\{[^`]*)`$", expr.strip())
        return bool(m and re.search(r"[A-Za-z]{3,}\s+[A-Za-z]|\s[A-Za-z]{3,}", re.sub(r"\$\{[^}]*\}", " ", m.group(1))))

    PLURAL_SUFFIXES = ("s", "es")
    CSSISH_BEFORE = re.compile(r"(?:class(?:Name)?|cls|variant|kind|type|color|colou?r|size|mode|theme|style|status)\w*\s*[:=]\s*[{(\"']*\s*$", re.I)

    @classmethod
    def literal_ternary_is_plural(cls, a, b):
        a, b = a.strip(), b.strip()
        for x, y in ((a, b), (b, a)):
            if y.startswith(x) and y[len(x):] in cls.PLURAL_SUFFIXES and (x or y in cls.PLURAL_SUFFIXES) and \
                    re.fullmatch(r"[A-Za-z' ]*", y):
                return True
        return False

    COUNT_RX = re.compile(r"(?<![\w$])(?:[\w$]+\.)*%s(?:\(\))?\s*(?:===?|!==?|>=?)\s*1\b\s*\?" % COUNT_NAME)

    def plural_conditional(self, path, no, line, ext, in_markup=False):
        if "1" not in line and "(s)" not in line:
            return []                        # every pattern below needs the number 1 or "(s)"
        for m in re.finditer(r"(?<![\w$])[\w$.]+(?:\(\))?\s*(?:===?|!==?|>)\s*1\b\s*\?\s*([\"'`])([^\"'`$]*)\1\s*:\s*([\"'`])([^\"'`$]*)\3", line):
            if self.CSSISH_BEFORE.search(line[:m.start()]):
                continue
            if self.literal_ternary_is_plural(m.group(2), m.group(4)):
                return [self.make("R-PLURAL-CONDITIONAL", path, no, line,
                                  "count compared with 1 to pick a word form: only right for languages with exactly two forms")]
        if in_markup and re.search(r">[^<>]*\b[A-Za-z]{3,}\(s\)[^<>]*(?:<|$)", line):
            return [self.make("R-PLURAL-CONDITIONAL", path, no, line, "'(s)' pseudo-plural cannot be translated")]
        if in_markup:  # {seatsLeft === 1 ? <p>1 seat</p> : <p>{seatsLeft} seats</p>}: any name, element branches
            for m in re.finditer(r"(?<![\w$])([\w$.]+)\s*(?:===?|!==?)\s*1\b\s*\?\s*\(?\s*<[A-Za-z][^<>]*>\s*([^<>{}]*[A-Za-z][^<>{}]*)<", line):
                rest = line[m.end():]
                if not self.CSSISH_BEFORE.search(line[:m.start()]) and (
                        re.match(r"(?:1|one|a|an)\b", m.group(2).strip(), re.I) or ("{%s}" % m.group(1)) in rest):
                    return [self.make("R-PLURAL-CONDITIONAL", path, no, line,
                                      "count compared with 1 to pick a word form: only right for languages with exactly two forms")]
        m = self.COUNT_RX.search(line)
        if m and not self.CSSISH_BEFORE.search(line[:m.start()]) and (re.match(r"\s*([\"'`])[^\"'`$]*[A-Za-z][^\"'`$]*\1", line[m.end():]) or
                  re.match(r"\s*([\"'`])[^\"'`$]*\1\s*:\s*([\"'`])[^\"'`$]*[A-Za-z][^\"'`$]*\2", line[m.end():])):
            return [self.make("R-PLURAL-CONDITIONAL", path, no, line,
                              "count compared with 1 to pick a word form: only right for languages with exactly two forms")]
        if ext == ".py" and re.search(r"[\"'][^\"']*[\"']\s+if\s+(?:[\w.]+\.)?%s\s*(?:==|!=|>)\s*1\s+else" % COUNT_NAME, line):
            return [self.make("R-PLURAL-CONDITIONAL", path, no, line,
                              "count compared with 1 to pick a word form: only right for languages with exactly two forms")]
        if ext in (".kt", ".kts", ".java", ".swift") and re.search(r"\bif\s*\(\s*%s\s*(?:==|!=|>)\s*1\s*\)\s*\"" % COUNT_NAME, line):
            return [self.make("R-PLURAL-CONDITIONAL", path, no, line,
                              "count compared with 1 to pick a word form: use plurals resources / ICU plural")]
        if re.search(r"[\"'`][^\"'`]*\b[A-Za-z]{3,}\(s\)", line):
            return [self.make("R-PLURAL-CONDITIONAL", path, no, line, "'(s)' pseudo-plural cannot be translated")]
        return []

    @staticmethod
    def open_tag_text(lines, idx, line, pos):
        """Text of the opening tag that is still open at line[pos] (or at the start of the line when pos is None)."""
        before = line[:pos] if pos is not None else ""
        chunk = "\n".join(lines[max(0, idx - 6):idx] + [before]) if pos is None else "\n".join(lines[max(0, idx - 3):idx] + [before])
        tags = list(re.finditer(r"<[A-Za-z][\w.-]*", chunk))
        return chunk[tags[-1].start():] if tags else ""

    @staticmethod
    def in_i18n_parent(lines, idx, line, pos):
        """True when an element that is still open at line[pos] carries Angular's `i18n` attribute (a child such as
        `<a>` inside `<p i18n>` is part of the same message)."""
        before = line[:pos] if pos is not None else ""
        chunk = "\n".join(lines[max(0, idx - 8):idx] + [before])
        stack = []
        for m in re.finditer(r"<(/?)([A-Za-z][\w.-]*)((?:\"[^\"]*\"|'[^']*'|[^<>\"'])*)>", chunk):
            close, name, attrs = m.group(1), m.group(2).lower(), m.group(3)
            if close:
                while stack and stack[-1][0] != name:
                    stack.pop()
                if stack:
                    stack.pop()
            elif not attrs.rstrip().endswith("/") and name not in ("br", "hr", "img", "input", "wbr", "meta", "link"):
                stack.append((name, bool(re.search(r"\bi18n(?![-\w])", attrs))))
        return any(flag for _n, flag in stack)

    @staticmethod
    def inside_open_tag(lines, idx):
        """True when line idx sits between `<tag` and its closing `>` (attributes written one per line)."""
        for j in range(idx - 1, max(-1, idx - 15), -1):
            l = lines[j]
            if not l.strip():
                continue
            tags = list(re.finditer(r"<[A-Za-z][\w.-]*", l))
            if tags:
                rest = l[tags[-1].start():]
                return ">" not in rest.replace("=>", "")
            if ">" in l:
                return False
        return False

    def hardcoded(self, path, no, line, ext, lines, idx, in_markup):
        out = []
        jsx = ext in (".jsx", ".tsx", ".js")
        if (jsx or in_markup) and ext != ".py":
            for m in ([] if "</" not in line or TRANS_WRAPPER.search(line) else re.finditer(r">\s*([^<>]+?)\s*</([A-Za-z][\w.-]*)", line)):
                tag = m.group(2).lower()
                if tag in ("code", "pre", "style", "script", "kbd", "samp", "tt", "title"):
                    continue
                if re.search(r"\bi18n(?![-\w])", self.open_tag_text(lines, idx, line, m.start() + 1)) \
                        or self.in_i18n_parent(lines, idx, line, m.start() + 1):
                    continue                       # Angular i18n attribute: the text is marked for extraction
                text = strip_expressions(m.group(1))
                text = re.sub(r"&\w+;|&#\d+;", " ", text)
                text = re.sub(r"\((?:s|es)\)", "", text).strip()
                if (looks_like_text(text) or (tag in LABEL_TAGS and re.fullmatch(r"[a-z]{3,}", text))) \
                        and not re.search(r"[=;(){}]", text):
                    out.append(self.make("R-HARDCODED", path, no, line, "text node '%s' is not translated" % text[:50]))
                    break
            bare = line.strip()
            if "{{" in bare and re.fullmatch(r"(?:\{\{[^{}]*\}\}\s+[A-Za-z]{2,5}|[A-Za-z]{2,5}\s+\{\{[^{}]*\}\})", bare):
                bare = strip_expressions(bare)       # `{{ distance }} km`: a value glued to a hard-coded unit word
            if not out and in_markup and re.fullmatch(r"[A-Za-z\u00c0-\u024f][^<>{}=]*[A-Za-z.!?]", bare) and idx > 0:
                prev = next((l.strip() for l in reversed(lines[:idx]) if l.strip()), "")
                nxt = next((l.strip() for l in lines[idx + 1:] if l.strip()), "")
                if re.search(r"\bi18n(?![-\w])", self.open_tag_text(lines, idx, line, None)):
                    pass
                elif prev.endswith(">") and not prev.endswith("/>") and nxt.startswith("</") and looks_like_text(bare) \
                        and not re.match(r"<(text|tspan|title|desc|code|pre)\b", prev):
                    out.append(self.make("R-HARDCODED", path, no, line, "text node '%s' is not translated" % bare[:50]))
            if jsx or in_markup:
                own_line = "<" not in line and self.inside_open_tag(lines, idx)      # attribute on its own line
                for m in (re.finditer(r"(?<![:@\w.-])(aria-label|aria-placeholder|aria-description|title|placeholder|alt|label)\s*=\s*\"([^\"{}]*)\"", line) if "=" in line else ()):
                    tag_text = self.open_tag_text(lines, idx, line, m.start()) if own_line else line
                    if re.search(r"\bi18n-%s\b" % re.escape(m.group(1)), tag_text + "\n".join(lines[idx:idx + 4]) if own_line else line):
                        continue                   # Angular i18n-title / i18n-placeholder
                    plain = bool(re.fullmatch(r"[A-Za-z][A-Za-z' ]{3,}", m.group(2))) and m.group(1) in ("alt", "placeholder", "aria-label", "title")
                    if (looks_like_text(m.group(2)) or plain) and ("<" in line or own_line):
                        out.append(self.make("R-HARDCODED", path, no, line, "attribute %s=\"%s\" is user-visible but not translated" % (m.group(1), m.group(2)[:40])))
                        break
                # bound literals: title={'Text'}, title={`Remove ${n} items`}, :aria-label="'Text'"
                for m in (re.finditer(r"(?<![\w.-])(?::|v-bind:)?(aria-label|aria-placeholder|aria-description|title|placeholder|alt|label)\s*=\s*"
                                      r"(?:\{\s*([\"'`])((?:(?!\2).)*)\2\s*\}|\"\s*'([^']*)'\s*\")", line) if "=" in line else ()):
                    body = m.group(3) if m.group(3) is not None else m.group(4)
                    if body is None or ("<" not in line and not in_markup) or CALL_RE.search(body):
                        continue
                    if looks_like_text(strip_expressions(body.replace("${", "{"))):
                        out.append(self.make("R-HARDCODED", path, no, line, "attribute %s is user-visible but built from a literal, not translated" % m.group(1)))
                        break
                # literal text as a child expression: {'Text'} or {cond ? 'Loading...' : 'Done'}
                for m in (re.finditer(r"(?<![=\w$])\{\s*(?:[^{}?'\"`]*\?\s*)?([\"'])([^\"']*)\1\s*(?::\s*([\"'])([^\"']*)\3\s*)?\}", line) if "{" in line else ()):
                    bodies = [b for b in (m.group(2), m.group(4)) if b]
                    if bodies and any(looks_like_text(b) for b in bodies) and all(len(b) > 1 for b in bodies) \
                            and "className" not in line[max(0, m.start() - 12):m.start()]:
                        out.append(self.make("R-HARDCODED", path, no, line, "literal text '%s' in a rendered expression is not translated" % bodies[0][:40]))
                        break
        if ext in JS_EXT | {".vue", ".svelte", ".html"} and ("(" in line or "=" in line):
            for m in re.finditer(r"(?<![\w$])(?:window\.|this\.)?(?:alert|confirm|prompt|\$?toast\.(?:success|error|info|warning)|notify|message\.(?:success|error|info|warning)|showToast)\(\s*([\"'`])((?:(?!\1).)*)\1(?=\s*[,)])", line):
                body = m.group(2)
                if looks_like_text(body) and "${" not in body:
                    out.append(self.make("R-HARDCODED", path, no, line, "literal user message \"%s\" is not translated" % body[:50]))
                    break
            m = re.search(r"(?:document\.title|\.textContent|\.innerText|\.placeholder|\.ariaLabel)\s*=\s*([\"'])((?:(?!\1).)*)\1\s*;?\s*$", line)
            if m and looks_like_text(m.group(2)):
                out.append(self.make("R-HARDCODED", path, no, line, "literal UI text \"%s\" is assigned directly" % m.group(2)[:50]))
        if ext in (".kt", ".kts", ".java", ".swift"):
            m0 = re.search(r"(?:\.(?:text|title|hint|contentDescription|subtitle)|\bsupportActionBar\?*\.title|^\s*title)\s*=\s*\"([^\"$]*)\"\s*;?\s*$", line)
            if m0 and looks_like_text(m0.group(1)):
                out.append(self.make("R-HARDCODED", path, no, line, "literal UI string \"%s\" bypasses string resources" % m0.group(1)[:50]))
        if ext in (".kt", ".kts", ".java"):
            m = re.search(r"\b(?:setText|setTitle|setHint|setMessage|setContentDescription)\(\s*\"([^\"$]*)\"", line) or \
                re.search(r"(?<![\w.])Text\(\s*(?:text\s*=\s*)?\"([^\"$]*)\"", line) or \
                re.search(r"Toast\.makeText\([^,]+,\s*\"([^\"$]*)\"", line)
            if m and looks_like_text(m.group(1)):
                out.append(self.make("R-HARDCODED", path, no, line, "literal UI string \"%s\" bypasses string resources" % m.group(1)[:50]))
        if ext == ".py":
            m = re.search(r"(?<![\w.])(?:flash|messages\.(?:error|success|info|warning))\(\s*(?:request\s*,\s*)?[\"']([^\"']*)[\"']", line)
            if m and looks_like_text(m.group(1)):
                out.append(self.make("R-HARDCODED", path, no, line, "literal user message \"%s\" is not wrapped in gettext" % m.group(1)[:50]))
        if ext == ".php":
            m = re.search(r"\becho\s+[\"']([^\"'<$]*[A-Za-z]{3,}[^\"'<$]* [^\"'<$]*)[\"']\s*;", line)
            if m and looks_like_text(m.group(1)):
                out.append(self.make("R-HARDCODED", path, no, line, "echoed text \"%s\" is not translated" % m.group(1)[:50]))
        return out[:3]

    LOCALE_FN_DEF = re.compile(r"(?:\bfunction\s+([A-Za-z_$][\w$]*)|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*(?::[^=>]+)?=>)")

    @classmethod
    def enclosing_function(cls, lines, idx):
        """Name of the nearest function definition above lines[idx] (a locale helper such as formatAmount)."""
        ind = len(lines[idx]) - len(lines[idx].lstrip())
        for j in range(idx, max(-1, idx - 40), -1):
            l = lines[j]
            if j < idx and l.strip() and len(l) - len(l.lstrip()) > ind:
                continue
            m = cls.LOCALE_FN_DEF.search(l)
            if m:
                return m.group(1) or m.group(2)
        return None

    FORMAT_GATE = re.compile(r"toFixed|[$\u20ac\u00a3\u00a5]|get(?:Month|Date|FullYear)|toLocale|Intl\.|TimeAgo|NumberFormat|DateTimeFormat|"
                             r"[Ll]ocale|K[iI]?B|strftime|SimpleDateFormat|\\B\(\?=")

    def format_rules(self, path, no, line, ext, lines=None, idx=None):
        if not self.FORMAT_GATE.search(line):
            return []                        # a superset of the literals every pattern below needs
        hits, pinned = [], False
        if re.search(r"toFixed\([^)]*\)\s*\)?\s*\+\s*[\"'`]\s*[%€$£¥]", line) or \
           re.search(r"[\"'`]\s*[€$£¥]\s*[\"'`]\s*\+[^;\n]*toFixed", line) or \
           re.search(r"(?:[€£¥]|\$)\$\{[^}]*toFixed", line) or \
           re.search(r"toFixed\([^)]*\)\s*\}+\s*(?:%|[€£¥]|\$(?!\{))", line) or \
           self.jsx_dollar_tofixed(line):
            hits.append("number formatted by hand with toFixed plus a currency or percent symbol")
        if re.search(r"(?<![\w$])[\"'][$€£¥]\s*[\"']\s*\+|\+\s*[\"']\s*[€£¥][\"']", line):
            hits.append("currency symbol concatenated by hand")
        if re.search(r"[\"'`]\s*\+\s*\(?\s*[\w.]*getMonth\(\)\s*\+\s*1|getMonth\(\)\s*\+\s*1\)?\s*\+\s*[\"'`]|\$\{[^}]*getMonth\(\)\s*\+\s*1", line) or \
           re.search(r"get(?:Date|FullYear|Month)\(\)\s*\+\s*[\"'`][/.\-][\"'`]", line) or \
           re.search(r"[\"'`][/.\-][\"'`]\s*\+\s*[\w.()]*get(?:Month|Date|FullYear)\(", line):
            hits.append("date assembled from parts with a fixed order and separator")
        if re.search(r"toLocale(?:Date|Time)?String\(\s*[\"'][a-z]{2,3}(?:-[A-Za-z]{2,4})?[\"']", line) or \
           re.search(r"Intl\.(?:NumberFormat|DateTimeFormat|PluralRules|RelativeTimeFormat|ListFormat)\(\s*[\"'][a-z]{2}", line) or \
           re.search(r"new\s+(?:TimeAgo|Intl\.\w+|NumberFormat|DateTimeFormat)\(\s*[\"'][a-z]{2,3}-[A-Z]{2}[\"']", line):
            hits.append("hard-coded locale: use the user's locale")
            pinned = True
        elif re.search(r"(?:^\s*|[(,]\s*)locale\w*\s*(?::\s*string\s*)?=\s*[\"'][a-z]{2,3}(?:-[A-Z]{2})?[\"']\s*(?:,\s*$|\)|,\s*\w)", line):
            hits.append("default locale in a parameter: callers that omit it get English formats instead of the user's locale")
            pinned = True
        if re.search(r"\.toLocale(?:Date|Time)?String\(\s*(?:\)|undefined\b|\[\s*\]|\{)", line) or \
           re.search(r"Intl\.(?:NumberFormat|DateTimeFormat|RelativeTimeFormat|ListFormat)\(\s*(?:\)|undefined\b)", line):
            hits.append("no locale passed: formats with the browser's or server's locale, not the language the user picked in the app")
        if re.search(r"[\"']K[iI]?B[\"']\s*,\s*[\"']M[iI]?B[\"']", line):
            hits.append("unit names (KB, MB...) hard-coded: use Intl.NumberFormat with style 'unit' so languages can localise them")
        if ext == ".py" and re.search(r"strftime\(\s*[\"'][^\"']*%[mdyYbB][/.\-]%[mdyYbB]", line):
            hits.append("strftime with a fixed date order: use locale-aware formatting (babel / locale)")
        if ext == ".java" and re.search(r"new\s+SimpleDateFormat\(\s*\"[^\"]+\"\s*\)", line):
            hits.append("SimpleDateFormat without a Locale and with a fixed pattern")
        if re.search(r"\\B\(\?=\(\\d\{3\}\)\+", line):
            hits.append("thousands separator inserted with a regex")
        if re.search(r"toFixed\(\s*[0-4]\s*\)", line) and re.search(r"(?i)amount|price|cost|balance|discount|currency|revenue|/\s*100\b", line) \
                and not hits and not re.search(r"console\.|\bpx\b|%\s*[\"'`]", line):
            hits.append("money rounded with toFixed and passed on as text: no currency symbol position, separators or decimal sign for the "
                        "user's locale; format it with Intl.NumberFormat (style 'currency') and pass the number")
        if re.search(r"(?<![\w$\\])\$\$\{|`[^`]*\$\{[^`}]*\}\s?[\u20ac\u00a3\u00a5](?!\w)", line):
            hits.append("currency symbol written around an interpolated amount (`$${x}`, `${x}\u20ac`): its position and the separators differ per "
                        "language; format with Intl.NumberFormat (style 'currency')")
        if not hits:
            return []
        f = self.make("R-FORMAT-CODE", path, no, line, hits[0])
        if pinned and lines is not None and ext in JS_EXT | {".vue"}:
            name = self.enclosing_function(lines, idx)
            if name:
                f["helper"] = name
                self.helpers.append((f, name))
        return [f]

    @staticmethod
    def jsx_dollar_tofixed(line):
        """Text like `: ${total.toFixed(2)}` in JSX: a literal $ before {expr}, outside any template literal."""
        for m in re.finditer(r"(?<![$\w])[$€£¥]?\{[^}]*toFixed\([^)]*\)\s*\}", line):
            if not re.match(r"[$€£¥]", m.group(0)):
                continue
            if line[:m.start()].count("`") % 2 == 0:
                return True
        return False

    def order(self, path, no, line):
        out = []
        for m in self.call_hits(line):
            if m.group(2) in ("ngettext", "pgettext"):
                continue
            args, _ = call_args(line, m.end() - 1)
            first = split_top(args, ",")[0].strip() if args else ""
            if is_literal(first):
                body = literal_body(first)
                mm = COUNT_PLACEHOLDER.search(body)
                if mm and mm.group(1).lower() not in STOPWORDS_AFTER_COUNT and "plural" not in body and "|" not in body:
                    out.append(self.make("R-PLURAL-MISSING", path, no, line,
                                         "translated message counts something (%s) with a plain call: use ngettext / a plural message" % mm.group(0).strip()))
                    break
        if out:
            return out + self.order_unnamed(path, no, line)
        return self.order_unnamed(path, no, line)

    def order_unnamed(self, path, no, line):
        for m in self.call_hits(line):
            args, _ = call_args(line, m.end() - 1)
            first = split_top(args, ",")[0].strip() if args else ""
            if is_literal(first):
                body = literal_body(first)
                n = self.unnamed_count(body)
                if n >= 2:
                    return [self.make("R-ORDER", path, no, line, "%d unnamed positional placeholders; translators cannot reorder them" % n)]
        return []

    # ---- case, html, dynamic keys, script literals, positional ------------
    CASE_AFTER = re.compile(r"\s*\??\.(?:toLowerCase|toUpperCase)\(\s*\)")

    def case_rule(self, path, no, line):
        for m in self.call_hits(line):
            args, end = call_args(line, m.end() - 1)
            if end is not None and self.CASE_AFTER.match(line[end + 1:]):
                return [self.make("R-CASE", path, no, line,
                                  "case changed on translated text (.%s()): wrong for Turkish dotted/dotless i, German sharp s and "
                                  "scripts without case; use CSS text-transform (it follows the page language) or a separate key" %
                                  re.search(r"to(?:Lower|Upper)Case", line[end + 1:]).group(0))]
        return []

    HTML_SINK = re.compile(r"(?<![\w:@-])v-html\s*=\s*\"([^\"]*)\"|(?<![\w-])\[innerHTML\]\s*=\s*\"([^\"]*)\"|"
                           r"dangerouslySetInnerHTML\s*=\s*\{\{?\s*__html\s*:\s*([^}]*)\}|\{@html\s+([^}]*)\}")

    def html_rule(self, path, no, line):
        m = self.HTML_SINK.search(line)
        if not m:
            return []
        expr = next(g for g in m.groups() if g is not None).strip()
        if self.T_IN_EXPR.search(expr) or re.search(r"\b(?:i18n|translat\w*|messages?)\b", expr):
            return [self.make("R-HTML", path, no, line, "translated text is rendered as HTML (%s): a translator can add or break tags, and "
                              "any placeholder value is injected unescaped; use <i18n-t>/<Trans> slots instead" % expr[:40])]
        return [self.make("R-HTML", path, no, line, "HTML rendered from `%s`: if it carries catalog text, translators can break the "
                          "markup and placeholder values are injected unescaped; check what reaches it" % expr[:40], "info")]

    KEYISH = re.compile(r"^[\w$.:/-]*[._:/][\w$.:/-]*$|^[\w$]+\.$")
    DYN_CALLS = ("t", "$t", "$tc", "tc", "translate", "$translate", "$_", "$format")

    def dynamic_key(self, path, no, line, dyn):
        for m in self.call_hits(line):
            if m.group(2) not in self.DYN_CALLS:
                continue
            args, _ = call_args(line, m.end() - 1)
            first = split_top(args, ",")[0].strip() if args else ""
            prefix = None
            if first.startswith("`") and "${" in first and first.endswith("`"):
                body = first[1:-1]
                head = body.split("${", 1)[0]
                if re.search(r"\s", re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", "", body)):
                    continue                 # prose in a template literal: not a key
                prefix = head or "(runtime prefix)"
            else:
                ops = [o for o in split_top(first, "+") if o.strip()]
                lits = [literal_body(o) for o in ops if is_literal(o)]
                if len(ops) > 1 and lits and not any(not is_literal(o) for o in ops[:1]) and self.KEYISH.match(lits[0]) \
                        and any(not is_literal(o) for o in ops[1:]):
                    prefix = lits[0]
            if prefix is None:
                continue
            ent = dyn.get(prefix)
            if ent is None:
                f = self.make("R-DYNAMIC-KEY", path, no, line,
                              "key built at runtime (prefix %r): cannot be checked statically; unused-key and missing-key checks "
                              "cannot see it, so list the keys it can produce next to the call" % prefix)
                dyn[prefix] = [f, 1]
                self.dynamic[prefix] += 1
            else:
                ent[1] += 1
                self.dynamic[prefix] += 1
            return

    SCRIPT_LIT = re.compile(r"(?<![\w$.\"'])(label|title|text|message|placeholder|description|tooltip|caption|hint|subtitle|heading|header|"
                            r"buttonLabel|buttonText|emptyText|errorMessage|successMessage|helperText|confirmText|cancelText)\s*:\s*"
                            r"(['\"`])((?:(?!\2).)*)\2")

    ANALYTICS_CTX = re.compile(r"\b(?:category|trackEvent|analytics|track[A-Z]\w*|posthog|rudder\w*|gtag|dataLayer|logEvent|sendEvent)\b|\btrack\("
                               r"|MODE\s*===?\s*['\"]development|NODE_ENV|__DEV__|import\.meta\.env\.DEV\b")
    PLAIN_TS_SKIP = {"description", "header", "heading", "hint", "caption"}    # too often docs/data in plain .ts files

    @staticmethod
    def object_block(lines, idx):
        """The lines of the object literal that holds lines[idx] (same or deeper indentation) plus its opening line."""
        def ind(l):
            return len(l) - len(l.lstrip())
        base, out = ind(lines[idx]), [lines[idx]]
        for rng in (range(idx - 1, max(-1, idx - 12), -1), range(idx + 1, min(len(lines), idx + 12))):
            for j in rng:
                l = lines[j]
                if not l.strip():
                    continue
                out.append(l)
                if ind(l) < base:
                    break
        return "\n".join(out)

    def script_literal(self, path, no, line, ext, lines, idx):
        out = []
        if not self.SCRIPT_LIT.search(line):
            return out                       # no label-like key on this line: nothing to report (and no block to read)
        block = self.object_block(lines, idx)
        if self.ANALYTICS_CTX.search(block):
            return out                       # an analytics payload (`label: 'Added tag'`) or a development-only branch: developer data
        for m in self.SCRIPT_LIT.finditer(line):
            body = m.group(3)
            if ext in SCRIPT_LITERAL_EXT and m.group(1) in self.PLAIN_TS_SKIP:
                continue
            if not re.search(r"\s", body.replace("${", "")) and re.search(r"[{}/]", body):
                continue                     # a path or pattern template such as '{folder}/{locale}/{name}.json'
            if re.search(r"[%'=<>]", body):
                continue                     # an SQL/operator label (`LIKE '%s%'`), not prose
            if re.search(r"\b(?:value|code|locale|lang|id)\s*:\s*[\"'][a-z]{2,3}(?:-[A-Za-z]{2,4})?[\"']|LanguageEnum|locale", block):
                continue                     # a language picker: endonyms (`Deutsch`, `English`) are meant to stay untranslated
            plain = strip_expressions(body.replace("${", "{"))
            if not re.search(r"[a-z]", plain) or not looks_like_text(plain) or re.match(r"(?:https?:|/|#|\.|@)", body):
                continue
            if re.search(r"(?<![\w$])(?:\$t|t|i18n\.t)\(", line[:m.start()]):
                continue                     # an option inside a translation call, not a label
            out.append(self.make("R-HARDCODED", path, no, line,
                                 "%s: '%s' is a literal in code, shown to users but never reaches a translator" % (m.group(1), body[:40])))
            break
        return out

    # ---- R-DEFAULT-STRING: default/placeholder text in services, stores, composables
    DEFAULT_KEYS = ("name", "displayName", "fallback", "defaultValue", "defaultText", "defaultLabel", "unknown", "emptyLabel", "emptyValue")
    DEFAULT_CTX = re.compile(
        r"(?:(?<![\w$.])return\s+(?:[^'\"`;]*\?\s*)?|\?\?\s*|\|\|\s*|(?<![\w$.])(?:const|let|var)\s+[\w$]+(?:\s*:\s*string)?\s*=\s*"
        r"|(?<![\w$.\"'])(?:%s)\s*[:=]\s*)(['\"])((?:(?!\1)[^\\\n]|\\.)+)\1" % "|".join(DEFAULT_KEYS))
    DEFAULT_WORDS = {"Unknown", "N/A", "Untitled", "Anonymous", "Unnamed", "None", "Never", "Deleted", "Not available", "No data",
                     "Not set", "No name", "Unknown user"}
    DEFAULT_SKIP_LINE = re.compile(r"(?<![\w$])(?:t|\$t|i18n\.t|translate|tc|\$tc)\(|\bthrow\b|new\s+\w*Error\(|\brequire\(|\bimport\b|"
                                   r"\b(?:describe|it|test|expect)\(|\bstatus(?:Message|Text)\b|\bclass(?:Name)?\s*=|\bquerySelector|\bregex\b|\bRegExp\(|"
                                   r"\.(?:startsWith|endsWith|includes|indexOf|match|replace|split|join|test)\(|\btype\s*[:=]")

    @classmethod
    def default_text(cls, body, ctx_word):
        """True when `body` reads like text a user would see: bracketed (`[Account removed]`), a known placeholder word in a
        return/default position, or a sentence with at least one lowercase word."""
        b = body.strip()
        if not b or len(b) > 70 or re.search(r"[<>{}$=\\/@#%_]|https?:|\.\w{2,4}$|\d{3,}", b):
            return False
        if re.fullmatch(r"\[[A-Za-z][A-Za-z ]{3,40}\]|\([A-Za-z][A-Za-z ]{3,40}\)", b):
            return True
        if b in cls.DEFAULT_WORDS:
            return ctx_word in ("return", "??", "||", "default")
        words = b.rstrip(".!?").split()
        if len(words) < 2 or not re.fullmatch(r"[A-Z][A-Za-z' ,.!?:-]*", b):
            return False
        if not any(re.fullmatch(r"[a-z]{2,}", w) for w in words[1:]):
            return False                     # Title Case Name / identifier-like: `Developer English`, `Pro Plan`
        return len(words) <= 10

    DEFAULT_SKIP_PATH = re.compile(r"(?:^|/)(?:[\w-]*scripts?|bin|tools|commands|migrations|seeds?|cli|dev|qa|ci)/")
    DEFAULT_SKIP_NAME = re.compile(r"(?:const|let|var)\s+[A-Z0-9_]*(?:SEED|KEY|SALT|ID|PATH|URL|REGEX|PATTERN|FORMAT|SECRET|TOKEN|HEADER|PREFIX_|CLASS)[A-Z0-9_]*\b")

    def default_string(self, path, no, line, lines, idx):
        if "'" not in line and '"' not in line:
            return []                        # the rule needs a quoted literal
        hits = list(self.DEFAULT_CTX.finditer(line))
        if not hits:
            return []
        if self.DEFAULT_SKIP_LINE.search(line) or self.DEFAULT_SKIP_NAME.search(line) or self.DEFAULT_SKIP_PATH.search(path.replace(os.sep, "/")):
            return []
        for m in hits:
            body = m.group(2)
            head = line[max(0, m.start()):m.start(2)]
            ctx_word = "return" if "return" in head else ("??" if "??" in head else ("||" if "||" in head else "default"))
            if not self.default_text(body, ctx_word):
                continue
            if self.ANALYTICS_CTX.search(self.object_block(lines, idx)):
                return []
            return [self.make("R-DEFAULT-STRING", path, no, line,
                              "default text '%s' returned or assigned in code: it reaches the UI without passing a translator (services and stores "
                              "have no i18n context; return a key or a code and translate where it is rendered)" % body[:40])]
        return []

    # ---- R-MAILTO
    MAILTO_Q = re.compile(r"mailto:[^\"'`\s>]*?[?&](subject|body)=([^\"'`&\s>]*)", re.I)
    MAILTO_A = re.compile(r"<a\b[^>]*mailto:[^>]*>\s*([^<>]+?)\s*</a>", re.I)

    def mailto(self, path, no, line):
        for m in self.MAILTO_Q.finditer(line):
            raw = re.sub(r"%20|\+", " ", m.group(2))
            if re.search(r"\$\{|\{\{|encodeURI|\bt\(", raw):
                continue
            if len(re.findall(r"[A-Za-z]{3,}", raw)) >= 1 and re.search(r"[A-Za-z]{3,}", raw):
                return [self.make("R-MAILTO", path, no, line,
                                  "mailto link with an English %s ('%s'): the text opens in the user's mail client in English; take it "
                                  "from the catalog and encode it" % (m.group(1).lower(), raw[:40]))]
        m = self.MAILTO_A.search(line)
        if m:
            text = strip_expressions(m.group(1)).strip()
            if re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
                return [self.make("R-MAILTO", path, no, line,
                                  "email address typed as link text next to its mailto href: the address is a second copy in markup "
                                  "(and often in a catalog too); build the link from one value", "info")]
            if looks_like_text(text) and re.search(r"[A-Za-z]{3,}", text) and not self.T_IN_EXPR.search(m.group(1)):
                return [self.make("R-MAILTO", path, no, line, "link text '%s' next to a mailto href is not translated" % text[:40])]
        return []

    # ---- sentence pieces whose key name says so: `button.archive_item_suffix`
    FRAGMENT_KEY = re.compile(r"_(?:suffix|prefix|part|part_(?:one|two|three|\d+)|fragment)$")
    FRAGMENT_KEY_CALL = re.compile(r"(?<![\w$])(?:\$t|\$tc|t|tc|\$_)\(\s*([\"'])([\w.:-]+)\1")

    def fragment_key_call(self, path, no, line):
        for m in self.FRAGMENT_KEY_CALL.finditer(line):
            if self.FRAGMENT_KEY.search(m.group(2)):
                return [self.make("R-FRAGMENT", path, no, line,
                                  "key '%s' is named as a piece of a sentence: the sentence is assembled from fragments around this call "
                                  "(for example a CSS-hidden noun); translate it as one message with a placeholder" % m.group(2).split(".")[-1], "info")]
        return []

    def positional_code(self, path, no, line):
        for m in self.call_hits(line):
            if m.group(2) in ("ngettext", "pgettext", "getString", "NSLocalizedString", "formatMessage", "tr"):
                continue
            args, _ = call_args(line, m.end() - 1)
            parts = split_top(args, ",") if args else []
            if not parts:
                continue
            first = parts[0].strip()
            if is_literal(first) and self.positional(literal_body(first)) and ext_ok(path):
                return [self.make("R-POSITIONAL", path, no, line,
                                  "positional placeholder %s in a literal message: use a named placeholder" % self.positional(literal_body(first))[0])]
            if len(parts) >= 2 and is_literal(first) and re.match(r"^\s*\[", parts[1]) and m.group(2) in ("t", "$t", "$tc", "tc", "$_"):
                return [self.make("R-POSITIONAL", path, no, line,
                                  "list interpolation (t(key, [a, b])): the message uses {0}/{1}, which no translator can tell apart; "
                                  "pass named values ({ count, total })")]
        return []

    def fixedwidth_inline(self, path, no, line):
        if re.search(r"<button\b[^>]*style\s*=\s*(?:\"[^\"]*|\{\{[^}]*)\bwidth\s*:\s*['\"]?\d{1,3}(?:px)?", line):
            return [self.make("R-FIXEDWIDTH", path, no, line, "button with a fixed pixel width")]
        return []

    def css_rules(self, path, lines):
        out, selector = [], ""
        pat = re.compile(r"(?:^|[.\-_#\s>])(btn|button|badge|chip|tab|label|tag|pill)(?:$|[.\-_:\s,>{\[])")
        for no, line in enumerate(lines, 1):
            if "{" in line:
                selector = line.split("{")[0]
            m = re.match(r"^\s*(?:\{\s*)?width\s*:\s*(\d{1,3})px\s*;?", line.split("{")[-1] if "{" in line else line)
            if m and int(m.group(1)) <= 240 and pat.search(selector.lower()):
                out.append(self.make("R-FIXEDWIDTH", path, no, line, "fixed width %spx on '%s'" % (m.group(1), selector.strip()[:40])))
        return out


def ext_ok(path):
    return os.path.splitext(path)[1].lower() not in (".py", ".java", ".kt", ".kts", ".swift", ".php")


# ---------------------------------------------------------------- driver

def skip_vendor(root, d):
    """`vendor/` is third-party code next to composer.json / Gemfile / go.mod; `components/vendor/` in an app is its own code."""
    return d == "vendor" and any(os.path.exists(os.path.join(root, m)) for m in ("composer.json", "Gemfile", "go.mod", "go.sum"))


def iter_files(paths, include_tests):
    for p in paths:
        if os.path.isfile(p):
            yield p
            continue
        for root, dirs, files in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") and not skip_vendor(root, d)
                             and (include_tests or d.lower() not in TEST_DIRS))
            for f in sorted(files):
                if not include_tests and re.search(r"\.(test|spec|stories|story)\.", f):
                    continue
                if f.endswith(".min.js") or re.match(r"^(workbox|sw)[-.\w]*\.js$", f) and "dev-dist" in root:
                    continue
                yield os.path.join(root, f)


DYNAMIC_CONTEXT = "whole-scan context, not filtered by --rules, --exclude-rules or --min-severity"
WORKSPACE_MARKERS = ("pnpm-workspace.yaml", "lerna.json", "nx.json", "rush.json")     # turbo.json also exists per package


def is_workspace_root(d):
    if any(os.path.exists(os.path.join(d, m)) for m in WORKSPACE_MARKERS):
        return True
    pj = os.path.join(d, "package.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as fh:
                data = json.load(fh)
            return isinstance(data, dict) and "workspaces" in data
        except (OSError, ValueError):
            return False
    return False


def monorepo_root(start):
    """Nearest ancestor of `start` that is a workspace root (pnpm-workspace.yaml, lerna, nx, rush, package.json
    `workspaces`), else the nearest with turbo.json or .git; None when there is none."""
    d = os.path.abspath(start if os.path.isdir(start) else os.path.dirname(start))
    weak = None
    for _ in range(12):
        if is_workspace_root(d):
            return d
        if weak is None and (os.path.exists(os.path.join(d, "turbo.json")) or os.path.exists(os.path.join(d, ".git"))):
            weak = d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return weak


def discover_scopes(root):
    """Directories under `root` that hold their own localazy.json (each is one Localazy project: a scope)."""
    out = []
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") and not skip_vendor(dp, d))
        if "localazy.json" in files:
            out.append(os.path.abspath(dp))
    return out


UNMANAGED_SUFFIX = " (not in Localazy)"


class ScopeIndex:
    """Scope of a file = nearest ancestor directory with a localazy.json (None: no Localazy project known)."""

    def __init__(self, base):
        self.base, self.cache, self.pkg_cache = base, {}, {}

    def of(self, path):
        d = os.path.dirname(os.path.abspath(path))
        chain = []
        found = None
        for _ in range(30):
            if d in self.cache:
                found = self.cache[d]
                break
            chain.append(d)
            if os.path.isfile(os.path.join(d, "localazy.json")):
                found = d
                break
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        for c in chain:
            self.cache[c] = found
        return found

    PKG_MARKERS = ("package.json", "pyproject.toml", "build.gradle", "build.gradle.kts", "pom.xml", "composer.json",
                   "pubspec.yaml", "Cargo.toml", "go.mod", "Gemfile")

    def package_of(self, path):
        """Nearest package folder strictly below the scan base for a file no localazy.json covers (apps/web)."""
        d = os.path.dirname(os.path.abspath(path))
        base = os.path.abspath(self.base)
        chain = []
        while d != base and d.startswith(base + os.sep):
            if d in self.pkg_cache:
                found = self.pkg_cache[d]
                break
            chain.append(d)
            if any(os.path.exists(os.path.join(d, m)) for m in self.PKG_MARKERS):
                found = d
                break
            d = os.path.dirname(d)
        else:
            found = None
        for c in chain:
            self.pkg_cache[c] = found
        return found

    def label(self, d, path=None):
        """Scope label; a file in no Localazy project is named by its package: `apps/web (not in Localazy)`."""
        if d is None:
            pkg = self.package_of(path) if path else None
            if pkg:
                return os.path.relpath(pkg, self.base).replace(os.sep, "/") + UNMANAGED_SUFFIX
            return "(no localazy.json)"
        rel = os.path.relpath(d, self.base)
        return "." if rel == "." else rel.replace(os.sep, "/")


def build_parser():
    ap = argparse.ArgumentParser(
        description="Scan code and source catalogs for patterns that break translation. Reports file:line, rule, the rule's "
                    "fixed reason and a fix hint, and no text of the scanned files unless --show-text; never rewrites files.",
        epilog="Exit codes: 0 no findings, 1 findings, 2 usage error. Rules: R-CONCAT, R-FRAGMENT, R-PLURAL-CONDITIONAL, "
               "R-PLURAL-MISSING, R-HARDCODED, R-FORMAT-CODE, R-FORMAT-CATALOG, R-ORDER, R-FIXEDWIDTH, R-CASE, R-HTML, R-DYNAMIC-KEY, R-POSITIONAL, "
               "R-DATA-TABLE. Suppress with an `i18n-scan-ignore` comment.")
    ap.add_argument("paths", nargs="+", metavar="PATH", help="files or directories to scan")
    ap.add_argument("--diff", metavar="GIT_RANGE", help="only report findings on lines added in this git range (e.g. origin/main...HEAD)")
    ap.add_argument("--rules", help="comma-separated rule ids to report (default: all); the summary's dynamic_keys inventory is whole-scan context and stays unfiltered")
    ap.add_argument("--exclude-rules", help="comma-separated rule ids to skip")
    ap.add_argument("--min-severity", choices=["info", "warning"], default="info", help="drop findings below this level")
    ap.add_argument("--catalog", action="append", default=[], metavar="GLOB", help="treat files matching GLOB as source catalogs (repeatable)")
    ap.add_argument("--source-lang", default=None, metavar="CODE", help="catalog files whose language (from the path) differs from CODE are skipped; findings "
                    "belong to the source catalog (default: `xxa` where a catalog folder holds a Developer English `xxa` file, else en; pass '' to scan every language)")
    ap.add_argument("--all-scopes", dest="all_scopes", action="store_true", default=None,
                    help="also scan every other package of the monorepo that has its own localazy.json (each is a separate "
                         "Localazy project); on by default when a PATH is itself the monorepo root, where the whole tree is scanned anyway")
    ap.add_argument("--no-all-scopes", dest="all_scopes", action="store_false", help="scan only the given paths")
    ap.add_argument("--include-tests", action="store_true", help="also scan test/spec/stories files and directories")
    ap.add_argument("--format", choices=["json", "text"], default="json")
    ap.add_argument("--details", action="store_true", help="text output: print every finding of the listed packages with its fix; with --include-unmanaged, "
                    "every finding (default for a small run; a big run prints the per-scope table, the named formatting helpers and the first findings "
                    "of each rule). JSON is always complete")
    ap.add_argument("--show-text", action="store_true", help="also print snippets, literals, keys and helper names from the scanned files, with best-effort masking of "
                    "credentials. Such output MAY CONTAIN SECRETS: review it before sharing, never paste it publicly. Default: no scanned text at all")
    ap.add_argument("--include-unmanaged", action="store_true",
                    help="text output: also list the findings of packages that have strings but no localazy.json (collapsed to one "
                         "line each by default; JSON always has them)")
    return ap



def also_run_lines(root, scope_dirs, diff):
    """The offline checks a scan does not do: another skill's, so each runs only when that skill is installed (from its folder)."""
    if scope_dirs:
        cfg = os.path.relpath(root).replace(os.sep, "/") if len(scope_dirs) > 1 and root else os.path.relpath(scope_dirs[0]).replace(os.sep, "/") + "/localazy.json"
        lint = "its scripts/lint_catalog.py --config %s --all --unused auto" % cfg
    else:
        lint = "its scripts/lint_catalog.py --source SOURCE_CATALOG --targets 'LOCALES_DIR/*.json' --unused SRC_DIR"
    return ["only if the i18n-lint-catalogs skill is installed, %s    # translated catalogs vs source (placeholders, tags, plurals, parity), unused keys; names plural-literal-one and tag leaks" % lint]


def is_managed(label):
    return not (label.endswith(UNMANAGED_SUFFIX) or label == "(no localazy.json)")


def count_helper_calls(sc):
    """Call-site counts of locale-pinned helpers: one of a package with a localazy.json counts the calls by its name in every such
    package (an app may import a shared package's helpers); one of another package counts its own package only."""
    done = {}
    for f, name in sc.helpers:
        managed = is_managed(f.get("scope", ""))
        ents = [e for (scope, n), e in sc.calls.items() if n == name and ((is_managed(scope or "")) if managed else scope == f.get("scope"))]
        n_calls = sum(e[0] for e in ents)
        files = sum(len(e[1]) for e in ents)
        f["call_sites"], f["call_files"] = n_calls, files
        f["message"] += (" [helper `%s`: ~%d call sites in %d file(s) %s bypass the user's locale; counted by name, so same-named calls are included]"
                         % (name, n_calls, files, "across the packages with a localazy.json" if managed else "of this package"))
        done[(f.get("scope"), name)] = (n_calls, files)
    return done


def format_summary(findings):
    """R-FORMAT-CODE as named things (a report quotes these, not dozens of lines): locale-pinned helpers, locale lists, locale-less calls."""
    helpers, lists, nolocale, other = [], [], 0, 0
    for f in findings:
        if f["rule"] != "R-FORMAT-CODE":
            continue
        if f.get("helper"):
            cause = "default locale in a parameter" if f["message"].startswith("default locale") else "hard-coded locale"
            helpers.append({"helper": f["helper"], "scope": f["scope"], "file": f["file"], "line": f["line"], "cause": cause,
                            "call_sites": f.get("call_sites", 0), "call_files": f.get("call_files", 0)})
        elif f["message"].startswith("hard-coded list of locales"):
            lists.append({"scope": f["scope"], "file": f["file"], "line": f["line"], "message": f["message"].split(":")[0]})
        elif f["message"].startswith("no locale passed"):
            nolocale += 1
        else:
            other += 1
    helpers.sort(key=lambda h: (not is_managed(h["scope"]), -h["call_sites"], h["helper"], h["scope"]))
    names = collections.OrderedDict()                      # the same helper name defined in two packages is one helper to fix
    for h in helpers:
        if not is_managed(h["scope"]):
            continue
        d = names.setdefault(h["helper"], {"helper": h["helper"], "call_sites": h["call_sites"], "call_files": h["call_files"], "defined_in": []})
        d["defined_in"].append({"file": h["file"], "line": h["line"], "cause": h["cause"], "scope": h["scope"]})
    managed = sum(d["call_sites"] for d in names.values())   # same-named helpers of packages with a localazy.json count once
    return {"helpers": helpers, "helpers_by_name": list(names.values()), "helper_call_sites": managed, "locale_lists": lists,
            "helper_call_sites_counted_in": "packages with a localazy.json", "helper_call_sites_all_scopes":
            managed + sum(h["call_sites"] for h in helpers if not is_managed(h["scope"])), "no_locale_sites": nolocale, "other_code_sites": other,
            "catalog_findings": sum(1 for f in findings if f["rule"] == "R-FORMAT-CATALOG"),
            "note": "call sites are counted by name inside the package (callers of a same-named function are included)"}


def print_format_block(fmt):
    if not (fmt["helpers"] or fmt["locale_lists"]):
        return
    print("NAME THESE (R-FORMAT-CODE: formatting that ignores the user's locale):")
    for d in fmt["helpers_by_name"]:
        print("  helper %s: %d call site(s) in %d file(s); pinned at %s" % (
            d["helper"], d["call_sites"], d["call_files"],
            ", ".join("%s:%d (%s)" % (x["file"], x["line"], x["cause"]) for x in d["defined_in"])))
    if fmt["helpers_by_name"]:
        print("  = %d locale-pinned helper(s), %d call sites (by name, in the packages with a localazy.json; %d in all scanned scopes)" % (
            len(fmt["helpers_by_name"]), fmt["helper_call_sites"], fmt["helper_call_sites_all_scopes"]))
    other = [h for h in fmt["helpers"] if not is_managed(h["scope"])]
    if other:
        print("  (also in packages outside Localazy: %s)" % ", ".join("%s in %s, %d call site(s)" % (h["helper"], h["scope"], h["call_sites"]) for h in other))
    for l in fmt["locale_lists"]:
        print("  hard-coded locale list (%s): %s:%d %s" % (l["scope"], l["file"], l["line"], l["message"]))
    if fmt["no_locale_sites"]:
        print("  %d call(s) format with no locale passed (browser or server locale, not the user's language)" % fmt["no_locale_sites"])


def print_scope_table(by_scope, collapsed):
    rows = sorted(by_scope.items(), key=lambda kv: (not kv[1]["managed"], kv[0]))
    quiet = [(k, d) for k, d in rows if not d["managed"] and not d["findings"]]          # nothing to say about these
    rows = [(k, d) for k, d in rows if (k, d) not in quiet]
    width = max(len(k) for k, _ in rows) + 2
    print("%-*s %6s %9s %8s %5s  %s" % (width, "scope", "files", "findings", "warning", "info", "top rules"))
    for k, d in rows:
        sev = d.get("by_severity", {})
        top = ", ".join("%s %d" % (r, n) for r, n in sorted(d["by_rule"].items(), key=lambda x: (-x[1], x[0]))[:4])
        print("%-*s %6d %9d %8d %5d  %s%s" % (width, k, d.get("files_scanned", 0), d["findings"], sev.get("warning", 0), sev.get("info", 0), top,
                                             "  [collapsed]" if k in collapsed else ""))
    if quiet:
        print("%-*s %6d %9d  (%d more package(s) outside Localazy with no findings)" % (
            width, "(others)", sum(d.get("files_scanned", 0) for _, d in quiet), 0, len(quiet)))


LIST_ALL_RULES = {"R-HARDCODED", "R-DEFAULT-STRING", "R-DATA-TABLE", "R-MAILTO", "R-CASE"}     # never reaches a translator: a short table, not a sample


def print_rule_summary(findings, rules, top=5, table_cap=25):
    """Per rule: count, one fix line, and the first findings as `file:line message | snippet` lines (all of them for the
    rules whose findings are text that never reached a translator, up to `table_cap`)."""
    groups = collections.OrderedDict()
    for f in sorted(findings, key=lambda f: (-SEV_RANK_SORT.get(f["severity"], 0), f["rule"], f["scope"], f["file"], f["line"])):
        groups.setdefault(f["rule"], []).append(f)
    print("findings by rule (first %d each; every one for R-HARDCODED, R-DEFAULT-STRING, R-DATA-TABLE, R-MAILTO, R-CASE; `--details` lists all):" % top)
    for rid, fs in sorted(groups.items(), key=lambda kv: (-SEV_RANK_SORT.get(kv[1][0]["severity"], 0), -len(kv[1]), kv[0])):
        by_scope = collections.Counter(f["scope"] for f in fs)
        units = sum(f.get("count", 1) for f in fs)
        head = "  [%s] %s: %d finding(s)%s; %s" % (rid, fs[0]["severity"], len(fs), (", %d item(s)" % units) if units != len(fs) else "",
                                                  ", ".join("%s %d" % (k, v) for k, v in by_scope.most_common(4)))
        print(head)
        print("    fix: %s" % rules[rid]["fix_hint"][:170])
        n = table_cap if rid in LIST_ALL_RULES else top
        for f in fs[:n]:
            line = "    %s:%d %s%s" % (f["file"], f["line"], f["message"][:150], (" | " + f["snippet"][:70]) if f["snippet"] else "")
            print(line)
        if len(fs) > n:
            print("    ... %d more" % (len(fs) - n))


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    rules = load_rules()

    def rule_ids(text):
        out = []
        for r in (text or "").split(","):
            r = r.strip()
            out += ["R-FORMAT-CODE", "R-FORMAT-CATALOG"] if r == "R-FORMAT" else ([r] if r else [])   # R-FORMAT: the old id, both halves
        return out
    enabled = set(rules)
    if args.rules:
        enabled = set(rule_ids(args.rules))
    if args.exclude_rules:
        enabled -= set(rule_ids(args.exclude_rules))
    unknown = [r for r in rule_ids(args.rules) + rule_ids(args.exclude_rules) if r not in rules]
    if unknown:
        print("error: unknown rule id(s): %s (known: %s)" % (", ".join(unknown), ", ".join(rules)), file=sys.stderr)
        return 2
    for p in args.paths:
        if not os.path.exists(p):
            print("error: no such path: %s" % p, file=sys.stderr)
            return 2
    added = None
    if args.diff:
        try:
            added = git_added_lines(args.diff, args.paths, args.show_text)
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return 2
    # ---- scopes (monorepo): every package with its own localazy.json
    paths = list(args.paths)
    notes, scopes_added = [], []
    root = monorepo_root(paths[0])
    at_root = any(is_workspace_root(os.path.abspath(p)) for p in paths if os.path.isdir(p))
    all_scope_dirs = discover_scopes(root) if root and not args.diff else []
    # several localazy.json (a monorepo) and the path is the root, a package, or a package's top folder (`src`): scan every scope
    package_level = any(os.path.isdir(p) and (os.path.abspath(p) in all_scope_dirs or os.path.dirname(os.path.abspath(p)) in all_scope_dirs)
                        for p in paths)
    default_all = len(all_scope_dirs) > 1 and (at_root or package_level)
    want_all = args.all_scopes if args.all_scopes is not None else default_all
    if root and not args.diff:
        covered = [os.path.abspath(p) for p in paths]
        extra = [d for d in all_scope_dirs
                 if not any(d == c or d.startswith(c.rstrip(os.sep) + os.sep) or c.startswith(d.rstrip(os.sep) + os.sep) for c in covered)]
        if extra and want_all:
            for d in extra:
                rel = os.path.relpath(d)
                paths.append(rel)
                scopes_added.append(rel.replace(os.sep, "/"))
        elif extra:
            notes.append("%d other localazy.json scope(s) in this monorepo were not scanned: %s; pass --all-scopes to include them"
                         % (len(extra), ", ".join(os.path.relpath(d).replace(os.sep, "/") for d in extra[:6]) + (", ..." if len(extra) > 6 else "")))
    scope_index = ScopeIndex(root or os.getcwd())
    sc = Scanner(rules, set(rules), args.catalog, args.source_lang)   # every detector runs; --rules/--exclude-rules filter below
    findings, nfiles, skipped = [], 0, []
    files_by_scope = collections.Counter()
    for path in iter_files(paths, args.include_tests):
        real = os.path.realpath(path)
        if added is not None and real not in added:
            continue
        try:
            if os.path.getsize(path) > MAX_BYTES:
                skipped.append((path, "larger than %d bytes" % MAX_BYTES))
                continue
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except UnicodeDecodeError:
            if os.path.splitext(path)[1].lower() in CODE_EXT | CATALOG_EXT | CSS_EXT:
                skipped.append((path, "not UTF-8 text"))
            continue
        except OSError:
            continue
        nfiles += 1
        rel = os.path.normpath(path)
        scope = scope_index.label(scope_index.of(rel), rel)
        files_by_scope[scope] += 1
        sc.scope = scope
        for f in sc.scan_file(rel, text):
            f["scope"] = scope
            findings.append(f)
    count_helper_calls(sc)
    kept = []
    for f in findings:
        if added is not None and f["line"] not in added[os.path.realpath(f["file"])]:
            continue
        if SEV_RANK[f["severity"]] > SEV_RANK[args.min_severity] or f["rule"] not in enabled:
            continue
        kept.append(f)
    findings = sorted(kept, key=lambda f: (f["scope"], f["file"], f["line"], f["rule"]))
    by_rule, by_kind, by_scope = {}, {}, {}
    for f in findings:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
        by_kind[f["kind"]] = by_kind.get(f["kind"], 0) + 1
        d = by_scope.setdefault(f["scope"], {"findings": 0, "by_rule": {}})
        d["findings"] += 1
        d["by_rule"][f["rule"]] = d["by_rule"].get(f["rule"], 0) + 1
        d.setdefault("by_severity", {})
        d["by_severity"][f["severity"]] = d["by_severity"].get(f["severity"], 0) + 1
    for name in files_by_scope:
        by_scope.setdefault(name, {"findings": 0, "by_rule": {}})["files_scanned"] = files_by_scope[name]
    for name, d in by_scope.items():
        d.setdefault("by_severity", {})
        d["managed"] = not (name.endswith(UNMANAGED_SUFFIX) or name == "(no localazy.json)")
    # R-FORMAT-CODE, named: the locale-pinned helpers with their call sites, the hard-coded locale lists, the no-locale sites
    fmt = format_summary(findings)
    findings, fmt, sc.dynamic = (findings, fmt, sc.dynamic) if args.show_text else text_free(findings, fmt, sc.dynamic, notes, rules)
    pointers = []
    for pid, ent in sorted(sc.pointers.items()):
        pointers.append({"id": pid, "files": len(ent["files"]), "values": ent["values"], "markers": ent["markers"],
                         "hint": "catalog values contain `<x id=...>` inline-tag markers leaked by a translation tool: run "
                                 "i18n-lint-catalogs: its NAME THESE block lists the keys and languages"})
    dyn_sites = sum(sc.dynamic.values())
    scanned_scopes = sorted(k for k in files_by_scope if files_by_scope[k])
    scope_line = "scopes scanned: %s%s" % (
        ", ".join("%s (%d files)" % (k, files_by_scope[k]) for k in scanned_scopes) or "none",
        ("; not scanned: %s (pass --all-scopes)" % ", ".join(os.path.relpath(d).replace(os.sep, "/") for d in extra)) if root and not args.diff and extra and not want_all else "")
    also = also_run_lines(root, all_scope_dirs, bool(args.diff))
    summary = {"files_scanned": nfiles, "findings": len(findings), "by_rule": dict(sorted(by_rule.items())),
               "files_skipped": [{"file": f, "reason": r} for f, r in skipped]}
    extras = {"format": fmt, "by_kind": dict(sorted(by_kind.items())), "by_scope": {k: by_scope[k] for k in sorted(by_scope)},
              "scopes_added": scopes_added, "dynamic_keys": {"sites": dyn_sites, "prefixes": dict(sc.dynamic.most_common(20)), "context": DYNAMIC_CONTEXT},
              "pointers": pointers, "notes": notes, "scopes_scanned": scanned_scopes, "also_run": also}
    if args.format == "json":
        summary.update(extras)
        print(json.dumps({"tool": "i18n-scan-patterns", "version": 1, "diff": args.diff, "summary": summary,
                          "findings": findings}, indent=2, ensure_ascii=False))
    else:
        grouped = len([k for k in by_scope if by_scope[k].get("files_scanned")]) > 1
        managed_scanned = [k for k in by_scope if by_scope[k]["managed"] and by_scope[k].get("files_scanned")]
        # a package in no Localazy project is collapsed to its table row, unless there is nothing else to show
        collapsed = {k for k in by_scope if not by_scope[k]["managed"]} if (managed_scanned and not args.include_unmanaged) else set()
        shown = [f for f in findings if f["scope"] not in collapsed]
        print(scope_line)
        if grouped:
            print_scope_table(by_scope, collapsed)
        print_format_block(fmt)
        full = args.details or len(shown) <= 40            # a small run prints every finding in full
        if full:
            cur = object()
            for f in shown:
                if grouped and f["scope"] != cur:
                    cur = f["scope"]
                    print("== scope %s (%d finding(s))" % (cur, by_scope[cur]["findings"]))
                print("%s:%d: %s [%s] %s%s\n    fix: %s" % (f["file"], f["line"], f["severity"], f["rule"], f["message"], ("\n    " + f["snippet"]) if f["snippet"] else "", f["fix_hint"]))
        else:
            print_rule_summary(shown, rules)
        print("%d finding(s) in %d file(s) with findings (%d file(s) scanned)" % (
            len(findings), len({f["file"] for f in findings}), nfiles))
        if collapsed:
            hidden = sum(by_scope[k]["findings"] for k in collapsed)
            named = sorted(k for k in collapsed if by_scope[k]["findings"])
            print("not listed: %d finding(s) in %d package(s) outside Localazy (%s); `--include-unmanaged` lists them, JSON has them" % (
                hidden, len(named), ", ".join(named)))
        if not full:
            print("(summary; `--details --include-unmanaged` prints every finding with its fix; JSON has everything)")
        if by_kind.get("catalog") or by_kind.get("code"):
            print("catalog findings: %d (strings in the source catalog that cannot stand alone or carry English assumptions); code findings: %d "
                  "(places in code that assemble sentences or format by hand): different units, do not compare the two counts" %
                  (by_kind.get("catalog", 0), by_kind.get("code", 0)))
        if dyn_sites:
            print("dynamic keys (" + DYNAMIC_CONTEXT + "): %d site(s) build keys at runtime; they cannot be checked statically (prefixes: %s)" %
                  (dyn_sites, ", ".join(sorted(sc.dynamic)[:8])))
        for ptr in pointers:
            print("pointer: %s: %d value(s)%s in %d catalog file(s): %s" % (
                ptr["id"], ptr["values"], (" (%d markers)" % ptr["markers"]) if ptr["markers"] != ptr["values"] else "", ptr["files"], ptr["hint"]))
        for n in notes:
            print("note: " + n)
        for f, r in skipped:
            print("skipped %s (%s): not checked" % (f, r))
        if not findings:
            print("0 findings is not a clean bill of health: the scan is line-based and favours precision "
                  "(see references/known-misses.md)")
        print("also run (otherwise this scan is the result):")
        for c in also:
            print("  " + c)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
