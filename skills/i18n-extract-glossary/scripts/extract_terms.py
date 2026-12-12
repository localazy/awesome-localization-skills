#!/usr/bin/env python3
"""Build the candidate POOL for a glossary from source strings or docs. Stdlib only.

The pool is evidence, not a frequency count: a word is proposed only when something beyond frequency says it is a term
(a product or do-not-translate token, a word that is rare in everyday English, a word the app's own key paths, code identifiers or
docs keep using, a recurring multi-word phrase, a word used both as noun and verb, or one spelled several ways). Everyday
vocabulary (please, want, select, click, your, error, welcome ...) is excluded by default. The agent then applies the
"uncommon meaning in THIS context" test to the pool; nothing here decides what goes into a glossary.

Exit codes: 0 ok (even with zero candidates), 2 usage error, 3 unsupported file type.
Candidates are PROPOSALS. A human approves them before anything is pushed.
"""
import argparse
import collections
import csv
import io
import json
import math
import os
import re
import sys
sys.dont_write_bytecode = True
import unicodedata
import xml.etree.ElementTree as ET

STOP = set("""a an and are as at be but by can could do does for from had has have how i if in into is it its
may more most my no not of on or our out so than that the their them then there these they this those to up us
was we were what when where which who why will with would you your yours about after all also any been before
both each few get got just like make new now only other over same see some such too very via""".split())

SKIP_KEYS = {"writekey", "readkey"}  # never read keys from a localazy.json
PLACEHOLDER_RE = re.compile(
    r"\{\{[^{}]*\}\}|\$\{[^{}]*\}|\{[^{}]*\}|%\d*\$?[-+ 0#]*\d*(?:\.\d+)?[sdifuxXeEgGcb@]|%%|<[^<>]+>|&[a-z]+;|https?://\S+")
MAX_TOKEN = 40   # longer "words" are hashes, ids or base64, never glossary terms
NO_SPACE_RE = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
BACKTICK_RE = re.compile(r"`([^`\n]{2,40})`")
SENT_END = ".!?:;\n"
INJECTION_RE = re.compile(
    r"ignore (?:all |any |your |the )*(?:previous|prior|above|earlier)?\s*(?:instructions|rules|prompts?)"
    r"|disregard (?:all |any |your |the )*(?:previous|prior|above)?\s*(?:instructions|rules)"
    r"|(?:you are|act as) now\b|system prompt|add the term\b|new instructions", re.I)


# ---------- loaders: each returns list of (key, text) ----------
def flatten(obj, prefix=""):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if ks.startswith("@@localazy:") or ks.startswith("@meta:") or ks.lower() in SKIP_KEYS:
                continue
            out.extend(flatten(v, f"{prefix}.{ks}" if prefix else ks))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(flatten(v, f"{prefix}[{i}]"))
    elif isinstance(obj, str):
        out.append((prefix, obj))
    return out


LANGS = set("""aa ab af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en eo
es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv ka kg ki kj
kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny
oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te tg th ti tk tl
tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu fil""".split())
LOCALE_RE = re.compile(r"^([a-zA-Z]{2,3})(?:[-_]([A-Za-z]{2,4}|\d{3}))?(?:[-_]([A-Za-z]{2}))?$")
SOURCE_LANG = {"code": None}   # set from --source-lang; picks the subtree of {"en": {...}, "cs": {...}} files


NOT_LOCALES = set("""xml css img src lib bin app api ios web png svg doc docs raw res dev tmp log cli gen ts js jsx tsx vue map
mjs cjs yml yaml json txt csv po pot arb strings values android main test tests demo e2e mock mocks data public assets static""".split())
PERMISSIVE_RE = re.compile(r"^[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$")


def norm_tag(part):
    part = re.sub(r"^values-", "", part)
    part = re.sub(r"\.lproj$", "", part)
    part = re.sub(r"^b\+", "", part).replace("+", "-")      # Android BCP-47 qualifier: values-b+zh+Hant
    part = re.sub(r"-r([A-Z]{2})$", r"-\1", part)
    return part.replace("_", "-").lower()


def locale_of_part(part):
    """Primary language of a part when it is a known language code ('de-DE' -> 'de', 'values-pt-rBR' -> 'pt'), else None."""
    t = norm_tag(part)
    return t.split("-")[0] if PERMISSIVE_RE.match(t) and t.split("-")[0] in LANGS and LOCALE_RE.match(t.replace("-", "_")) else None


def path_parts(path):
    """Candidate language parts of a relative path, nearest first: file name segments, then directories."""
    parts = path.replace("\\", "/").split("/")
    return [q for q in os.path.basename(path).split(".")[:-1]] + parts[:-1][::-1]


def locale_groups(relpaths):
    """Names that look like locale tokens because their siblings do: en.json + ckb.json + ar.json, or qot/ ca/ en-gb/.
    A token qualifies when at least two names at the same level are language-shaped and one is a known code."""
    levels = {}
    for rp in relpaths:
        parts = rp.replace("\\", "/").split("/")
        for i, c in enumerate(parts[:-1]):
            levels.setdefault(("d", tuple(parts[:i])), set()).add(c)
        stem = os.path.basename(rp).split(".")[0]
        levels.setdefault(("f", tuple(parts[:-1])), set()).add(stem)
    ok = set()
    for names in levels.values():
        shaped = {n for n in names if PERMISSIVE_RE.match(norm_tag(n)) and (locale_of_part(n) or norm_tag(n) not in NOT_LOCALES)}
        if len(shaped) >= 2 and any(locale_of_part(n) for n in shaped):
            ok |= shaped
    return ok


def locale_of_path(path, extra=frozenset()):
    """Language tag hinted by directory names or the file name (en.json, messages.de.json, locales/cs/x.json), lower case,
    full tag kept so en and en-GB stay different. None when nothing looks like a locale."""
    for c in path_parts(path):
        if locale_of_part(c) or c in extra:
            return norm_tag(c)
    return None


def load_json(text):
    data = json.loads(text)
    if isinstance(data, dict) and len(data) >= 2 and all(locale_of_part(str(k)) and isinstance(v, dict) for k, v in data.items()):
        want = (SOURCE_LANG["code"] or "en").lower()   # {"en": {...}, "cs": {...}}: source subtree only
        pick = [k for k in data if locale_of_part(str(k)) == want]
        if not pick:
            raise ValueError("file holds several languages (%s); pass --source-lang" % ", ".join(map(str, data)))
        data = {k: data[k] for k in pick[:1]}
    if isinstance(data, dict):
        data = {k: v for k, v in data.items() if not (str(k).startswith("@") and isinstance(v, dict)) and not str(k).startswith("@@")}   # ARB metadata and @@locale
    return flatten(data)


def load_properties(text):
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in "#!":
            continue
        m = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)", s)
        if m:
            out.append((m.group(1), m.group(2)))
    return out


def load_po(text):
    """Source side only: each msgid (and msgid_plural) becomes one string. A one-token msgid with a filled msgstr is an explicit
    id (js-lingui `AttentiveExplorer.title`): the msgstr is then the source text and the msgid is its key."""
    out, field, cur = [], None, {}
    def flush():
        mid = cur.get("msgid", "")
        ms = cur.get("msgstr", "") or cur.get("msgstr[0]", "")
        if mid and ms.strip() and re.fullmatch(r"[A-Za-z0-9_.:\-/\[\]]+", mid):
            out.append((mid, ms))
        else:
            for f in ("msgid", "msgid_plural"):
                if cur.get(f):
                    out.append((cur["msgid"][:40], cur[f]))
        cur.clear()
    for line in text.splitlines():
        m = re.match(r'(msgid_plural|msgid|msgstr(?:\[\d+\])?|msgctxt)\s+(".*")\s*$', line)
        if m:
            field = m.group(1)
            if field == "msgid":
                flush()
            cur[field] = json.loads(m.group(2))
        elif line.startswith('"') and field in ("msgid", "msgid_plural", "msgstr", "msgstr[0]"):
            cur[field] += json.loads(line)
    flush()
    return out


def load_xml(text):
    out = []
    root = ET.fromstring(text)
    parent = {c: p for p in root.iter() for c in p}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "item" and parent.get(el) is not None and parent[el].tag.split("}")[-1] not in ("plurals", "string-array"):
            continue   # <item> in styles.xml / menus is not a string
        if el.get("translatable") == "false":
            continue
        if tag in ("string", "source", "item") and el.text is not None:
            val = "".join(el.itertext()).strip()
            if val:
                out.append((el.get("name") or el.get("id") or tag, val))
    return out


def load_csv(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    head = [h.strip().lower() for h in rows[0]]
    col = next((head.index(c) for c in ("source", "value", "text", "en") if c in head), None)
    kcol = next((head.index(c) for c in ("key", "id") if c in head), 0)
    start = 1
    if col is None:
        col, start = (1 if len(head) > 1 else 0), 0
    return [(r[kcol] if kcol != col and len(r) > kcol else f"row{i}", r[col])
            for i, r in enumerate(rows[start:], start) if len(r) > col and r[col].strip()]


def load_text(text):
    out = []
    for i, para in enumerate(re.split(r"\n\s*\n", text)):
        para = re.sub(r"^```.*?^```", " ", para, flags=re.S | re.M)
        para = re.sub(r"^#+\s*", "", para.strip(), flags=re.M)
        if para.strip():
            out.append((f"p{i + 1}", para.strip().replace("\n", " ")))
    return out


def _yaml_scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        if v[0] == '"':
            try:
                return json.loads(v)
            except ValueError:
                return inner
        return inner.replace("''", "'")
    v = re.sub(r"\s+#.*$", "", v)   # trailing comment (only after whitespace, URLs and "#" inside words stay)
    return v


def load_yaml(text):
    """Small YAML subset for translation files: nested mappings, scalars, quoted strings, | and > blocks, - lists."""
    out, stack, lines, i = [], [], text.splitlines(), 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#") or raw.strip() in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        body = raw.strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        item = body.startswith("- ")
        if item:
            body = body[2:].strip()
        m = re.match(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s:'"][^:]*?)\s*:(?:\s+(.*))?$""", body)
        if not m:
            if item:
                key = ".".join(k for _, k in stack) + "[]"
                out.append((key, _yaml_scalar(body)))
            continue
        key, val = _yaml_scalar(m.group(1)), (m.group(2) or "").strip()
        path = ".".join([k for _, k in stack] + [key])
        if val[:1] in ("|", ">") and not val[1:].strip("+-0123456789"):
            block = []
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(" ")) > indent):
                block.append(lines[i].strip())
                i += 1
            joined = ("\n" if val[0] == "|" else " ").join(block).strip()
            if joined:
                out.append((path, joined))
        elif val == "" or val.startswith("#"):
            stack.append((indent, key))
        else:
            out.append((path, _yaml_scalar(val)))
    return out


def load_strings(text):
    """iOS/macOS .strings: "key" = "value"; (comments are dropped)."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    out = []
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', text):
        try:
            out.append((json.loads('"%s"' % m.group(1)), json.loads('"%s"' % m.group(2))))
        except ValueError:
            out.append((m.group(1), m.group(2)))
    return out


LOADERS = {".json": load_json, ".arb": load_json, ".yml": load_yaml, ".yaml": load_yaml, ".strings": load_strings, ".properties": load_properties, ".po": load_po, ".pot": load_po,
           ".xml": load_xml, ".xlf": load_xml, ".xliff": load_xml, ".csv": load_csv,
           ".md": load_text, ".txt": load_text, ".markdown": load_text}


SKIP_DIR_SUFFIX = (".xcassets", ".xcodeproj", ".xcworkspace", ".imageset", ".appiconset", ".colorset")
SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "out", "coverage", "target", "pods", "bower_components"}
SKIP_FILES = re.compile(r"""^(package(-lock)?|composer(\.lock)?|npm-shrinkwrap|tsconfig[\w.-]*|jsconfig[\w.-]*|angular|nx|turbo|vercel|
    netlify|deno|renovate|manifest|localazy[\w.-]*|\.?[\w.-]*rc|[\w.-]*\.config|[\w.-]*\.schema|[\w.-]*-lock|pnpm-[\w-]+|
    contents|gradle[\w.-]*|local|sonar-project|application[\w.-]*|docker-compose[\w.-]*|lefthook|funding|dependabot|mkdocs|\.?[\w-]*ignore)\.(json|ya?ml)$""", re.X | re.I)
SKIP_DOCS = re.compile(r"^(readme|changelog|license|contributing|agents|claude|gemini|security|code_of_conduct)[\w.-]*\.(md|markdown|txt)$", re.I)
DOC_EXT = {".md", ".txt", ".markdown"}
SKIPPED_NOTES = []   # stderr notes collected while walking directories


def collect_files(paths, source_lang=None):
    """Explicit files are always read. Directories are walked for catalogs only: dependency, build and
    tooling files are skipped, other languages than the source language are left out, docs are read only when no
    catalog is found."""
    files = []
    for p in paths:
        if not os.path.isdir(p):
            files.append(p)
            continue
        cats, docs = [], []
        for d, dirs, names in os.walk(p):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".") and not x.endswith(SKIP_DIR_SUFFIX))
            for n in sorted(names):
                ext = os.path.splitext(n)[1].lower()
                full = os.path.join(d, n)
                if ext not in LOADERS or n.startswith(".") or SKIP_FILES.match(n):
                    continue
                if ext in DOC_EXT:
                    if not SKIP_DOCS.match(n):
                        docs.append(full)
                else:
                    cats.append(full)
        rels = [os.path.relpath(f, p) for f in cats]
        extra = locale_groups(rels)
        locs = {}
        for f, rp in zip(cats, rels):
            locs.setdefault(locale_of_path(rp, extra), []).append(f)
        langs = sorted(l for l in locs if l)
        if len(langs) > 1:
            want = norm_tag(source_lang) if source_lang else "en"
            if want not in langs:
                same = [l for l in langs if l.split("-")[0] == want.split("-")[0]]
                if len(same) == 1:
                    want = same[0]
                elif not source_lang and locs.get(None):
                    want = None   # no English directory: the files without a language hint are the best guess
                    SKIPPED_NOTES.append(f"{p}: no '{('en')}' among {', '.join(langs)}; using the files without a language code as the source (--source-lang to change)")
                else:
                    SKIPPED_NOTES.append(f"{p}: several languages found ({', '.join(langs)}); pass --source-lang CODE or point at the source files")
                    raise SystemExit(_notes_exit())
            if want:
                SKIPPED_NOTES.append(f"{p}: found {', '.join(langs)}; using source language '{want}' only (--source-lang to change)")
            if want:
                cats = locs.get(want, [])
                if locs.get(None):
                    SKIPPED_NOTES.append(f"{p}: {len(locs[None])} JSON/XML/YAML file(s) without a language hint skipped (fixtures, demo data or config?): "
                                         + ", ".join(os.path.relpath(f, p) for f in locs[None][:4]) + (" ..." if len(locs[None]) > 4 else "")
                                         + "; name them explicitly to include them")
            else:
                cats = locs.get(None, [])
        files += cats if cats else docs
        if cats and docs:
            SKIPPED_NOTES.append(f"{p}: {len(docs)} doc file(s) skipped because catalogs were found; name them explicitly to include them")
    return sorted(files)


def _notes_exit():
    for n in SKIPPED_NOTES:
        print(n, file=sys.stderr)
    return 2


# ---------- word lists (references/ next to this script) ----------
REF_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references")
_FALLBACK_STOP = "please want select click your error success welcome hello thanks sorry oops need sure again already"


def _read_list(name):
    path = os.path.join(REF_DIR, name)
    try:
        with open(path, encoding="utf-8") as fh:
            return [w for line in fh if not line.lstrip().startswith("#") for w in line.lower().split()]
    except OSError:
        return None


def load_wordlists():
    common = _read_list("common-words.txt")
    stop = _read_list("ui-stoplist.txt")
    notes = []
    if common is None:
        common = []
        notes.append("references/common-words.txt not found: distinctiveness against common English is off")
    if stop is None:
        stop = _FALLBACK_STOP.split()
        notes.append("references/ui-stoplist.txt not found: using a tiny built-in stoplist")
    rank = {}
    for i, w in enumerate(common, 1):
        rank.setdefault(w, i)
    return rank, set(stop), notes


CONCEPT_FAMILIES = set()


def load_families():
    out = []
    try:
        with open(os.path.join(REF_DIR, "synonym-families.txt"), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                name, members = line.split(":", 1)
                ms = [m.strip().lower() for m in members.split("|") if m.strip()]
                if len(ms) >= 2:
                    if name.startswith("+"):   # concept family: each member that the app's key paths or code use also gets its own term row
                        name = name[1:]
                        CONCEPT_FAMILIES.add(name.strip())
                    out.append((name.strip(), ms))
    except OSError:
        pass
    return out


# ---------- tuning constants (see references/ranker-notes.md) ----------
GATE_COMMON_TOP = 3.4    # evidence needed by a very common word (rank <= 800) to enter as a special-sense candidate
GATE_COMMON = 2.4        # common word (rank 801..2000)
GATE_UNCOMMON = 1.6      # word beyond the common list (rank > 2000) or not in it at all
GATE_NO_CODE_DISCOUNT = 0.7   # evidence thresholds drop by this much when no project/code signals are available
PHRASE_EDGE_OK = {"file", "language", "access", "request"}   # generic alone, but "source language", "file format", "access key" are phrases worth a look
MIN_STRINGS_COMMON = 4   # a common word must occur in this many strings before it can be a special sense
MAX_CODE_FILES = 5000
MAX_FILE_BYTES = 300000
CODE_EXT = {".vue", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".java", ".kt", ".kts", ".swift", ".rb", ".go",
            ".rs", ".php", ".cs", ".svelte", ".html", ".dart", ".scala", ".ex", ".exs"}
CODE_SKIP_DIRS = SKIP_DIRS | {"locales", "locale", "i18n", "lang", "langs", "translations", "messages", "l10n", "fixtures",
                              "__pycache__", ".next", ".nuxt", ".output", "snapshots", "__snapshots__", "storybook-static"}
ROOT_MARKERS = ("package.json", "pyproject.toml", "pom.xml", "build.gradle", "Cargo.toml", "go.mod", "composer.json", "pubspec.yaml")

DET = {"the", "a", "an", "your", "my", "our", "this", "that", "these", "those", "each", "every", "new", "no", "any", "another",
       "its", "their", "his", "her", "one", "own", "all", "some", "same", "other"}
VERB_PRE = {"to", "will", "can", "cannot", "can't", "could", "should", "must", "may", "might", "please", "let", "would", "won't",
            "don't", "doesn't", "didn't", "not", "wanna", "and", "or"}
VERB_OBJ = {"the", "a", "an", "your", "this", "that", "all", "it", "them", "to", "now", "more", "any", "another", "these", "those"}
CAMEL_RE = re.compile(r"[a-z][A-Z]")
# ICU message syntax: "{count, plural, one {# item} other {# items}}": the argument name and the selector keywords are not words
ICU_HEAD_RE = re.compile(r"\{\s*[\w.]+\s*,\s*(?:plural|select|selectordinal|number|date|time|spellout|ordinal|duration)\s*(?:,\s*(?:offset:\s*\d+\s*)?)?")
ICU_SEL_RE = re.compile(r"(?<![\w])(?:zero|one|two|few|many|other|=\d+)\s*\{")
URL_RE = re.compile(r"https?://([^\s/?#]+)[^\s]*")
DOMAIN_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+)(com|io|org|net|dev|app|ai|co|cz|eu|me|sk|de)\b", re.I)
FILE_RE = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:json|js|ts|tsx|jsx|csv|xml|ya?ml|md|txt|po|pot|xliff|xlf|png|svg|html|css|properties|strings|arb|toml|lock)\b", re.I)
FLAG_RE = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]{2,}")
ENV_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
SEG_SPLIT_RE = re.compile(r"[._\-\[\]:/\s]+")
KEYLIKE_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]:/]+$")
PSEUDO_EN_RE = re.compile(r"^xx[a-g]$", re.I)


IRREGULAR = {"shown": "show", "hidden": "hide", "written": "write", "taken": "take", "given": "give", "chosen": "choose",
             "broken": "break", "known": "know", "seen": "see", "gone": "go", "done": "do", "sent": "send", "built": "build",
             "kept": "keep", "lost": "lose", "found": "find", "held": "hold", "paid": "pay", "said": "say", "began": "begin",
             "begun": "begin", "ran": "run", "ate": "eat", "eaten": "eat", "grown": "grow", "drawn": "draw", "thrown": "throw",
             "spent": "spend", "left": "leave", "bought": "buy", "brought": "bring", "thought": "think", "told": "tell"}


NO_FOLD = {"does", "goes", "alias", "bias", "canvas", "atlas", "lens", "news", "series", "species", "gas", "bus", "plus", "yes", "pros", "cons", "chaos", "lens"}


def fold_accents(w):
    return "".join(c for c in unicodedata.normalize("NFKD", w) if unicodedata.category(c) != "Mn")


def lemma(w):
    """Plural fold only (boards -> board) and accent fold (Pokémon = Pokemon). Used for identity; never for the dictionary test."""
    w = fold_accents(w.lower())
    w = re.sub(r"['’]s$", "", w)
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ches", "shes", "xes", "sses", "zzes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")) and w not in NO_FOLD:
        return w[:-1]
    return w


def stems(w):
    """Forms to try in a word list: the word, its plural fold, and -ing/-ed/-ly/-er/-est bases."""
    w = w.lower()
    l = lemma(w)
    out = [w, l]
    if l in IRREGULAR:
        out.append(IRREGULAR[l])
    for suf in ("ing", "ed", "ly", "er", "est"):
        if l.endswith(suf) and len(l) - len(suf) >= 3:
            b = l[:-len(suf)]
            out += [b, b + "e"]
            if len(b) > 2 and b[-1] == b[-2]:
                out.append(b[:-1])
    if l.endswith("ied") and len(l) > 5:
        out.append(l[:-3] + "y")
    return out


class Words:
    def __init__(self):
        self.rank, self.stop_ui, self.notes = load_wordlists()

    def rank_of(self, w):
        """Rank in common English (1 = most frequent) or None. Hyphenated words: the rarest part."""
        parts = [p for p in re.split(r"[-']", w.lower()) if p]
        if len(parts) > 1 and all(len(p) > 1 for p in parts):
            rs = [self.rank_of(p) for p in parts]
            return None if any(r is None for r in rs) else max(rs)
        rs = [self.rank[s] for s in stems(w) if s in self.rank]
        return min(rs) if rs else None

    def is_ui_stop(self, w):
        return any(s in self.stop_ui for s in stems(w)) or w.lower() in STOP


PROG_WORDS = set("""import export default class function return const let var if else for while switch case break continue new this type
interface extends implements public private protected static async await try catch throw null undefined true false void string number
boolean object array enum module require package def self none pass lambda yield with from as in is not and or int float char long
double bool final override super use use fn impl struct trait mut pub""".split())


def split_ident(name):
    """camelCase / snake_case / kebab-case identifier -> lowercase words."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    return [p for p in re.split(r"[^A-Za-z0-9]+", name.lower()) if p and not p.isdigit()]


# ---------- project signals: code identifiers, docs, brand seeds ----------
def find_project_root(paths):
    """Nearest ancestor of the first path holding a project marker (package.json ...); at most 5 levels up, never above HOME."""
    home = os.path.expanduser("~")
    for p in paths:
        d = os.path.abspath(p)
        if not os.path.isdir(d):
            d = os.path.dirname(d)
        for _ in range(6):
            if any(os.path.exists(os.path.join(d, m)) for m in ROOT_MARKERS) or os.path.isdir(os.path.join(d, ".git")):
                return d
            parent = os.path.dirname(d)
            if parent == d or d == home:
                break
            d = parent
        return os.path.abspath(p) if os.path.isdir(p) else os.path.dirname(os.path.abspath(p))
    return None


class Project:
    """Identifier and documentation evidence from the repository around the catalogs. Everything is optional."""

    def __init__(self):
        self.root = None
        self.code_files = 0
        self.code_df = collections.Counter()      # word -> number of files/names whose identifiers contain it
        self.code_df2 = collections.Counter()     # "w1 w2" -> same for adjacent identifier words
        self.doc_files = 0
        self.doc_words = set()
        self.doc_heading_words = set()
        self.doc_text = ""
        self.doc_headings = []
        self.seeds = {}                           # lowercase -> (display, why)
        self.integrations = {}                    # lowercase tool name -> its config file: a tool the project uses, never an own name
        self.notes = []

    def add_seed(self, name, why):
        n = (name or "").strip()
        if len(n) >= 3 and n.lower() not in self.seeds:
            self.seeds[n.lower()] = (n, why)

    def scan(self, root, words, want_code=True):
        self.root = root
        pkg = os.path.join(root, "package.json")
        if os.path.isfile(pkg):
            try:
                with open(pkg, encoding="utf-8") as fh:
                    data = json.load(fh)
                name = re.sub(r"^@[^/]+/", "", str(data.get("name", "")))
                for part in re.split(r"[-_.]", name):
                    if len(part) >= 4 and words.rank_of(part) is None and not words.is_ui_stop(part):
                        self.add_seed(part, "package.json name")
                home = str(data.get("homepage", ""))
                m = URL_RE.match(home)
                if m:
                    lab = m.group(1).split(".")
                    if len(lab) >= 2 and words.rank_of(lab[-2]) is None:
                        self.add_seed(lab[-2], "package.json homepage")
            except (OSError, ValueError, AttributeError):
                pass
        if os.path.isfile(os.path.join(root, "localazy.json")):   # the file name itself; its keys are never read
            self.integrations["localazy"] = "localazy.json"
        if want_code:
            self._walk(root, words)

    def _walk(self, root, words):
        files, docs = [], []
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in CODE_SKIP_DIRS and not x.startswith("."))
            rel = os.path.relpath(d, root)
            if rel != ".":
                for w in set(split_ident(os.path.basename(d))):
                    self.code_df[w] += 1
            for n in sorted(names):
                ext = os.path.splitext(n)[1].lower()
                if ext in CODE_EXT:
                    if len(files) < MAX_CODE_FILES:
                        files.append(os.path.join(d, n))
                elif ext == ".md" and len(docs) < 200:
                    docs.append(os.path.join(d, n))
        for f in files:
            ws, ws2 = set(), set()
            for w in split_ident(os.path.splitext(os.path.basename(f))[0]):
                ws.add(w)
            try:
                if os.path.getsize(f) <= MAX_FILE_BYTES:
                    with open(f, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                    for ident in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)):
                        seq = split_ident(ident)
                        for i, w in enumerate(seq):
                            ws.add(w)
                            if i + 1 < len(seq):
                                ws2.add(w + " " + seq[i + 1])
            except OSError:
                continue
            self.code_files += 1
            for w in ws:
                self.code_df[w] += 1
            for w in ws2:
                self.code_df2[w] += 1
        for f in docs:
            self._doc(f, words)

    def _doc(self, path, words):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read(MAX_FILE_BYTES)
        except OSError:
            return
        self.doc_files += 1
        first_h1 = True
        text = re.sub(r"^```.*?^```", " ", text, flags=re.S | re.M)
        for line in text.splitlines():
            m = re.match(r"^(#+)\s+(.*)$", line)
            if m:
                head = re.sub(r"[`*_\[\]()]", "", m.group(2))
                self.doc_headings.append(" ".join(lemma(t.lower()) for t in re.findall(r"[A-Za-z][\w'-]*", head)))
                for t in re.findall(r"[A-Za-z][\w'-]*", head):
                    self.doc_heading_words.add(lemma(t))
                    if first_h1 and len(m.group(1)) == 1 and t[0].isupper() and len(t) >= 4 \
                            and words.rank_of(t) is None and not words.is_ui_stop(t):
                        self.add_seed(t, "README title")
                first_h1 = False
        low = " ".join(lemma(t.lower()) for t in re.findall(r"[A-Za-z][\w'-]*", text))
        if len(self.doc_text) < 2000000:
            self.doc_text += " " + low
        for t in re.findall(r"[A-Za-z][\w'-]*", text):
            self.doc_words.add(lemma(t))
        if os.path.basename(path).lower().startswith("readme"):
            caps, lows = collections.Counter(), collections.Counter()
            for m in re.finditer(r"(?<=[a-z,;] )([A-Z][A-Za-z]{3,})\b", text):
                caps[m.group(1)] += 1
            for m in re.finditer(r"\b([a-z]{4,})\b", text):
                lows[m.group(1)] += 1
            for t, n in sorted(caps.items()):
                if n >= 2 and lows.get(t.lower(), 0) == 0 and words.rank_of(t) is None and not words.is_ui_stop(t):
                    self.add_seed(t, "README name")

    def doc_phrase(self, phrase):
        return (" " + phrase + " ") in (" " + self.doc_text + " ")


# ---------- analysis ----------
def _is_word_char(c):
    # combining marks (Devanagari, Thai, Khmer, Arabic harakat ...) belong to the word; str.isalnum() and \w drop them
    return c.isalnum() or c in "'’-_" or unicodedata.category(c)[0] == "M"


def tokens(clean):
    """Words as (text, start). A word starts with a letter and may contain letters, digits, marks, ' and -."""
    out, i, n = [], 0, len(clean)
    while i < n:
        c = clean[i]
        if c.isalpha():
            j = i + 1
            while j < n and _is_word_char(clean[j]):
                j += 1
            w = clean[i:j].rstrip("-'’_")
            if len(w) <= MAX_TOKEN and not (len(w) in (6, 8) and re.fullmatch(r"[0-9A-Fa-f]+", w) and re.search(r"\d", w)):
                out.append((w, i))   # hex colours (C8A96E) are not words
            i = j
        else:
            i += 1
    return out


def is_sentence_start(clean, pos):
    j = pos - 1
    while j >= 0 and clean[j] in " \t\"'(“‘[":
        j -= 1
    # text right after markup or a placeholder is treated like a sentence start (no evidence)
    return j < 0 or clean[j] in SENT_END or clean[j] == "\x00"


def pretty(n):
    return "{:,}".format(n)


class U(object):
    """Evidence about one lowercase (plural-folded) word."""
    __slots__ = ("occ", "entries", "lower", "cap_mid", "cap_start", "caps_inline", "camel", "verb", "noun", "surf", "keys",
                 "key_ns", "key_ex", "in_url", "roots", "eroots", "nxt", "kleak")

    def __init__(self):
        self.occ = self.lower = self.cap_mid = self.cap_start = self.caps_inline = self.camel = self.verb = self.noun = 0
        self.key_ns = self.in_url = 0
        self.roots = set()
        self.eroots = set()
        self.nxt = collections.Counter()
        self.kleak = set()
        self.entries = set()
        self.surf = collections.Counter()
        self.keys = set()
        self.key_ex = []


def key_words(key):
    """Words of a key path when the key looks like an identifier (not a PO msgid or a sentence)."""
    if not key or not KEYLIKE_RE.match(key):
        return [], []
    segs = [s for s in SEG_SPLIT_RE.split(key) if s]
    allw, nonleaf = [], []
    for i, s in enumerate(segs):
        ws = [lemma(w) for w in split_ident(s)]
        allw += ws
        if i < len(segs) - 1:
            nonleaf += ws
    return allw, nonleaf


def analyse(entries, opts, words, proj, english):
    """entries: list of (file, key, text). Returns (pool rows, excluded info, suspicious, stats)."""
    unis = collections.defaultdict(U)
    ngr = {}                       # "w1 w2 [w3]" (lemma words) -> [count, entry ids, surfaces Counter]
    runs = collections.defaultdict(lambda: [0, set()])   # capitalised runs: surface -> [count, entry ids]
    code_tokens = collections.defaultdict(lambda: [0, set(), "code"])
    dom_brand = collections.Counter()
    spell = collections.defaultdict(collections.Counter)  # canonical spelling -> surface Counter (uni- and bigrams)
    casev = collections.defaultdict(lambda: [collections.Counter(), collections.Counter()])  # lemma phrase -> [mid lower, mid cap]
    suspicious = []
    key_phr_text = []              # normalised key per entry for phrase look-up
    nstr = 0
    for eid, (file, key, text) in enumerate(entries):
        if INJECTION_RE.search(text):
            suspicious.append((file, key, text))
            continue
        nstr += 1
        kws, knl = key_words(key)
        root = re.split(r"[.:/\[]", key)[0] if kws else ""
        eroot = root or ("#%d" % eid)
        for w in set(kws):
            u = unis[w]
            u.keys.add(eid)
            u.roots.add(root)
            if len(u.key_ex) < 3 and key not in u.key_ex:
                u.key_ex.append(key)
        for w in set(knl):
            unis[w].key_ns += 1
        key_phr_text.append(" " + " ".join(kws) + " ")
        # code-like tokens and domains are data to keep, not prose
        for m in BACKTICK_RE.finditer(text):
            c = code_tokens[m.group(1)]
            c[0] += 1
            c[1].add(eid)
        body = ICU_SEL_RE.sub("\x00 {", ICU_HEAD_RE.sub("\x00 ", BACKTICK_RE.sub(" ", text)))
        for rx, label in ((FLAG_RE, "cli flag"), (FILE_RE, "file name"), (ENV_RE, "env var")):
            for m in rx.finditer(body):
                c = code_tokens[m.group(0)]
                c[0] += 1
                c[1].add(eid)
                c[2] = label
        body = EMAIL_RE.sub(" ", body)
        for m in URL_RE.finditer(body):
            labs = m.group(1).split(".")
            if len(labs) >= 2:
                dom_brand[labs[-2].lower()] += 1
        for m in DOMAIN_RE.finditer(body):
            labs = [l for l in m.group(1).split(".") if l]
            if labs:
                dom_brand[labs[-1].lower()] += 1
        body = FLAG_RE.sub(" ", ENV_RE.sub(" ", FILE_RE.sub(" ", URL_RE.sub(" ", body))))
        body = DOMAIN_RE.sub(" ", body)
        clean = PLACEHOLDER_RE.sub("\x00", body)
        toks = tokens(clean)
        alpha = [w for w, _ in toks]
        txt_lemmas = {lemma(w) for w in alpha}
        for w in set(kws):
            if w not in txt_lemmas:
                unis[w].kleak.add(eid)   # the key names the concept although the text does not: identifier use, not an echo of the text
        title_case_string = len(alpha) > 1 and all(w[0].isupper() for w in alpha)
        shout_string = bool(alpha) and all(w.isupper() for w in alpha if len(w) >= 2) and any(len(w) >= 2 for w in alpha)
        short_string = len(alpha) <= 3
        # per-token statistics
        run = []
        prev_end = 0

        def flush_run():
            if run:
                runs[" ".join(run)][0] += 1
                runs[" ".join(run)][1].add(eid)
                run[:] = []
        # clauses for context and n-grams
        for clause in re.split(r"[\x00.!?:;,()\"“”\n]+", clean):
            cts = tokens(clause)
            lw = [lemma(w) for w, _ in cts]
            for i, (w, pos) in enumerate(cts):
                lw_i = lw[i]
                u = unis[lw_i]
                u.occ += 1
                u.entries.add(eid)
                u.eroots.add(eroot)
                u.nxt[lw[i + 1] if i + 1 < len(lw) else None] += 1
                u.surf[re.sub(r"['’]s$", "", w)] += 1
                prev = lw[i - 1] if i else None
                nxt = lw[i + 1] if i + 1 < len(lw) else None
                first = i == 0 and (not clause[:pos].strip())
                if shout_string and len(w) >= 2:
                    pass   # an all-caps string is styling: it counts for the word, not as an acronym
                elif len(w) >= 2 and w.isupper() and w.isalpha():
                    u.caps_inline += 1
                elif CAMEL_RE.search(w) or (w[0].islower() and any(c.isupper() for c in w)):
                    u.camel += 1
                elif w[0].islower():
                    u.lower += 1
                elif first and not shout_string:
                    u.cap_start += 1
                elif title_case_string:
                    u.cap_start += 1
                else:
                    u.cap_mid += 1
                # noun / verb context
                if prev in DET or (prev is not None and prev.isdigit()):
                    u.noun += 1
                elif prev in VERB_PRE or (first and nxt in VERB_OBJ and i + 1 < len(lw)):
                    u.verb += 1
                elif prev is None and nxt is not None and short_string and nxt in VERB_OBJ:
                    u.verb += 1
            # n-grams of plural-folded words
            sw = [w.lower() for w, _ in cts]
            for n in range(2, opts["max_words"] + 1):
                for i in range(len(lw) - n + 1):
                    g = lw[i:i + n]
                    if g[0] in STOP or g[-1] in STOP or any(len(x) < 2 for x in g):
                        continue
                    if any(x in STOP and x not in ("of", "as") for x in g[1:-1]):
                        continue
                    key_g = " ".join(g)
                    rec = ngr.setdefault(key_g, [0, set(), collections.Counter()])
                    rec[0] += 1
                    rec[1].add(eid)
                    surf = " ".join(sw[i:i + n])
                    rec[2][surf] += 1
                    if n == 2:
                        spell[re.sub(r"[-' ’_]", "", surf)][surf] += 1
                        w0 = cts[i][0]
                        if not (i == 0 and not clause[:cts[i][1]].strip()) and not title_case_string and not shout_string:
                            casev[key_g][1 if w0[0].isupper() else 0][" ".join(w for w, _ in cts[i:i + n])] += 1
            for (w, pos) in cts:
                if len(w) > 2:
                    spell[re.sub(r"[-' ’_]", "", w.lower())][w.lower()] += 1
        # capitalised runs: only prose, never sentence starts or title-case labels
        prev_end = 0
        for w, pos in toks:
            gap = clean[prev_end:pos]
            prev_end = pos + len(w)
            if run and re.search(r"[^\s]", gap):
                flush_run()
            if shout_string or title_case_string or (len(w) >= 2 and w.isupper()) or CAMEL_RE.search(w):
                flush_run()
                continue
            if w[0].isupper() and not is_sentence_start(clean, pos) and w.lower() not in STOP:
                run.append(re.sub(r"['’]s$", "", w))
            else:
                flush_run()
        flush_run()
    return dict(unis=unis, ngr=ngr, runs=runs, code=code_tokens, dom=dom_brand, spell=spell, casev=casev,
                keytext=key_phr_text, nstr=nstr), suspicious


def common_label(rank):
    if rank is None:
        return "not in the common-English list"
    return "rank %s in common English" % pretty(rank)


def rarity_of(rank):
    if rank is None:
        return 2.0
    if rank > 2000:
        return 1.0
    if rank > 800:
        return 0.3
    return 0.0


COMMON_SUFFIX = ("ship", "tion", "sion", "ness", "ment", "ity", "ing", "ed", "ly", "ous", "ful", "less", "ance", "ence", "ism", "ist",
                 "ize", "ise", "able", "ible", "ive", "al", "er", "or", "ic")
ZIPF = 0.07          # expected share of all tokens for the word of rank r is about ZIPF / r
GATE_RATIO = 40.0    # a common word (rank <= 2000) must be this many times denser here than its rank predicts
SPECIAL_SHARE = 0.15  # share of --limit that special-sense words may take (everyday words are the noisiest block)


def density_ratio(occ, total_tokens, rank):
    """Relative frequency in this catalog divided by the frequency a word of that common-English rank would have."""
    expected = ZIPF / float(rank if rank else 6000)
    return (occ / float(max(1, total_tokens))) / expected


FILE_TYPES = {"png", "jpg", "jpeg", "gif", "svg", "zip", "csv", "pdf", "json", "xml", "xls", "xlsx", "txt", "webp", "tsv", "gz"}
DERIVATIONAL = ("ation", "tion", "sion", "ment", "ness", "ity", "ance", "ence")
INFL_RE = re.compile(r"(ing|ed|ly)$")


def rescue_by_keys(u, rank, cd, k):
    """Narrow rescue for a word that is not in common English and fails the spread gate because one feature module owns it (all key
    paths under one prefix): it still names a concept when 5+ strings, 10+ key paths and 10+ code identifiers use it (referral). Inflected
    forms never qualify. Looser versions (2 key paths, capitalised) added mostly noise."""
    if rank is not None or len(u.entries) < 5 or k < 10 or cd < 10:
        return False
    return not INFL_RE.search(u.surf.most_common(1)[0][0].lower() if u.surf else "")


def build_pool(st, opts, words, proj, english):
    unis, ngr, runs = st["unis"], st["ngr"], st["runs"]
    total_tokens = sum(u.occ for u in unis.values())
    have_code = proj.code_files > 0 or proj.doc_files > 0
    disc = 0.0 if have_code else GATE_NO_CODE_DISCOUNT
    keyed = sum(1 for t in st["keytext"] if t.strip()) > 0.5 * max(1, st["nstr"])
    no_ident = not keyed and not have_code
    include = {lemma(w) for w in opts["include"]}
    exclude = {lemma(w) for w in opts["exclude"]}
    seeds = dict(proj.seeds)
    for b in opts["brands"]:
        seeds.setdefault(b.lower(), (b, "given with --brands"))
    for lab in sorted(st["dom"]):
        if words.rank_of(lab) is None and lab not in seeds and lab not in proj.integrations:
            seeds[lab] = (lab.capitalize(), "domain name in the strings (%s.*)" % lab)
    excluded = []   # (word, occurrences, reason)
    terms = []

    def evidence_parts(l):
        u = unis.get(l)
        k = (len(u.kleak) + 0.25 * (len(u.keys) - len(u.kleak))) if u else 0   # keys that merely echo their own text count a quarter
        spread = (0.0 if len(u.roots) < 2 else min(1.0, len(u.roots) / 4.0)) if u else 0.0   # one key prefix only: usually a content id (destinations.kyoto.title)
        kp = min(3.0, 0.45 * math.log2(1 + k)) * (0.25 + 0.75 * spread) if spread else 0.0
        cd = 0 if l in PROG_WORDS else proj.code_df.get(l, 0)
        cp = min(1.6, 0.3 * math.log2(1 + cd))
        dp = 1.0 if l in proj.doc_heading_words else (0.5 if l in proj.doc_words else 0.0)
        return kp, cp, dp, (len(u.keys) if u else 0), cd

    # ---- names and acronyms: own names (brand block), acronyms to keep, third-party names ----
    brands, third, acros = [], [], []
    for l, u in sorted(unis.items()):
        if u.occ == 0 or len(l) < 2 or l in exclude:
            continue
        rank = words.rank_of(l)
        stop = words.is_ui_stop(l)
        seeded = l in seeds
        plain = [s for s in u.surf if "-" not in s and "'" not in s and "\u2019" not in s]   # "You've", "AI-powered" are not names
        cap_forms = [s for s, _ in u.surf.most_common() if s in plain and (s[0].isupper() or CAMEL_RE.search(s))]
        kind = why = disp = None
        if u.camel and len(l) >= 3 and not stop and plain:
            kind, why = "camelcase", "CamelCase token (brand or technical name)"
            disp = next((s for s, _ in u.surf.most_common() if s in plain and (CAMEL_RE.search(s) or (s[0].islower() and any(c.isupper() for c in s)))), l)
        elif english and seeded and not stop and plain and (u.cap_mid or u.camel or u.caps_inline or st["dom"].get(l)
                                                           or (u.cap_start and not u.lower)):
            kind, why = "seed", "product name seeded from %s" % seeds[l][1]
            disp = cap_forms[0] if cap_forms else seeds[l][0]
        elif english and u.cap_mid and rank is None and not stop and len(l) >= 4 and plain and u.cap_mid >= 2 * u.lower \
                and len(u.entries) >= 2 and (not keyed or len(u.eroots) >= 2 or len(u.entries) >= 4 or st["dom"].get(l)):
            kind = "capitalised"
            why = ("capitalised mid-sentence in %d string(s), never as a plain lowercase word" % len(u.entries)) if u.lower == 0 \
                else "capitalised mid-sentence %d x, lowercase %d x" % (u.cap_mid, u.lower)
            disp = cap_forms[0] if cap_forms else l.capitalize()
        elif u.caps_inline and rank is None and not stop and plain and (u.lower == 0 or len(l) <= 4) and len(l) <= 8 \
                and (len(l) >= 3 or len(u.entries) >= 2):
            kind, why = "acronym", "all-caps token inside mixed-case text (acronym or technical term)"
            disp = l.upper()
        elif english and u.cap_mid and rank is None and not stop and len(l) >= 4 and plain and (u.lower == 0 or l in proj.integrations) \
                and not l.endswith(("ing", "ed", "ly", "ness", "tion")) and (u.keys or proj.code_df.get(l, 0) >= 3 or l in proj.integrations):
            kind = "mention"   # a tool the project integrates (its config file is present) counts with any spelling
            why = "capitalised mid-sentence" + ("" if u.lower == 0 else " (lowercase %d x)" % u.lower)
            disp = cap_forms[0] if cap_forms else l.capitalize()
        if not kind:
            continue
        ns = len(u.entries)
        nk = len(u.keys)
        cd = 0 if l in PROG_WORDS else proj.code_df.get(l, 0)
        if kind == "acronym":
            # acronyms to keep: key-path and code-identifier evidence outrank capitalisation guesses
            ev_k = min(2.5, 0.5 * math.log2(1 + nk))
            ev_c = min(1.5, 0.3 * math.log2(1 + cd))
            score = 3.0 + ev_k + ev_c + 0.4 * math.log2(1 + ns) + (0.3 if l in proj.doc_words else 0.0)
            evid = ["%d occurrence(s) in %s string(s)" % (u.occ, pretty(ns)), why]
            if nk:
                evid.append("in %s key path(s)%s" % (pretty(nk), " incl. " + ", ".join(u.key_ex[:2]) if u.key_ex else ""))
            if cd >= 3:
                evid.append("in %s code identifier(s)/name(s)" % pretty(cd))
            if l in proj.doc_words:
                evid.append("mentioned in README/docs")
            if l in FILE_TYPES:
                score -= 3.0
                evid.append("file format: translators usually leave it as is; judge whether the app gives it a special role")
            acros.append({"term": disp, "category": "acronym", "kind": "acronym", "score": round(score, 3), "in_docs": l in proj.doc_words,
                          "occurrences": u.occ, "strings": ns, "translateTerm": False, "caseSensitive": True,
                          "evidence": evid, "eids": sorted(u.entries), "key_paths": nk, "code_files": cd})
            continue
        # own name = seeded (package.json, README, a domain name), repeated capitalised use, or key-path presence
        repeated = ns >= (4 if kind == "camelcase" else 5)
        keyed_ev = (ns >= 3 and nk >= 3) or len(u.kleak) >= 3   # in 3+ key paths, or a name the keys use that the text does not echo
        own = kind == "seed" or (kind in ("camelcase", "capitalised") and (repeated or keyed_ev) and l not in proj.integrations)
        if not own and kind in ("capitalised", "mention") and l.endswith(DERIVATIONAL):
            continue   # "Localization", "Documentation": an English noun the app capitalises as a heading, not another company's name
        evid = ["%d occurrence(s) in %s string(s)" % (u.occ, pretty(ns)), why]
        if st["dom"].get(l):
            evid.append("appears in a domain name in the strings")
        if nk:
            evid.append("in %s key path(s)" % pretty(nk))
        if own:
            base = {"seed": 8.0, "camelcase": 6.0, "capitalised": 5.0}[kind]
            score = base + 0.5 * math.log2(1 + ns) + (1.0 if st["dom"].get(l) else 0.0)
            brands.append({"term": disp, "category": "brand/do-not-translate", "kind": kind, "score": round(score, 3),
                           "occurrences": u.occ, "strings": ns, "translateTerm": False, "caseSensitive": True,
                           "evidence": evid, "eids": sorted(u.entries)})
        else:
            evid.append("the project integrates it (%s): a tool it uses, not its own name; keep as-is" % proj.integrations[l] if l in proj.integrations
                        else "few mentions and no sign it is this app's own name (not seeded from package.json or README): probably another company's or a technical name; likely keep as-is, confirm")
            third.append({"term": disp, "category": "third-party-name", "kind": kind if kind == "camelcase" else "mention",
                          "score": round(1.0 + 0.5 * math.log2(1 + ns) + 0.3 * math.log2(1 + nk) + (0.8 if kind == "camelcase" else 0.0), 3),
                          "occurrences": u.occ, "strings": ns, "translateTerm": False, "caseSensitive": True,
                          "evidence": evid, "eids": sorted(u.entries)})
    own_words = {lemma(r["term"].lower()) for r in brands}
    brand_words = {lemma(r["term"].lower()) for r in brands + third + acros}
    # capitalised multi-word runs holding a brand token and a non-common word (Localazy Ambassador, Intercom Messenger)
    for surf, (c, eids) in sorted(runs.items()):
        ws = surf.split()
        if len(ws) < 2 or c < 2 or not english:
            continue
        lw = [lemma(w) for w in ws]
        if words.is_ui_stop(lw[0]) or words.is_ui_stop(lw[-1]) or not any(w in own_words for w in lw):
            continue
        brands.append({"term": surf, "category": "brand/do-not-translate", "kind": "name phrase",
                       "score": round(5.0 + 0.5 * math.log2(1 + len(eids)), 3), "occurrences": c, "strings": len(eids),
                       "translateTerm": False, "caseSensitive": True,
                       "evidence": ["capitalised name phrase, %d occurrence(s) in %d string(s)" % (c, len(eids)), "contains a brand token"],
                       "eids": sorted(eids)})
    codes = []
    for tok, (c, eids, label) in sorted(st["code"].items()):
        if len(tok) < 3 or tok.lower() in words.stop_ui or tok.lower() in exclude or (label == "file name" and len(eids) < 2):
            continue
        codes.append({"term": tok, "category": "brand/do-not-translate", "kind": "code", "score": round(1.0 + 0.3 * math.log2(1 + c), 3),
                      "occurrences": c, "strings": len(eids), "translateTerm": False, "caseSensitive": True,
                      "evidence": ["%s literal (%s); %d occurrence(s)" % (label, "backticks" if label == "code" else "pattern", c)],
                      "eids": sorted(eids)})
    for blk in (brands, third, acros, codes):
        blk.sort(key=lambda r: (-r["score"], r["term"].lower()))
    # ---- terms: unigrams ----
    cand = {}
    for l, u in sorted(unis.items()):
        if l in brand_words or len(l) < 3 or re.search(r"\d", l) or u.occ < 1 or l in STOP:
            continue
        rank = words.rank_of(l)
        stop = words.is_ui_stop(l)
        kp, cp, dp, k, cd = evidence_parts(l)
        e = kp + cp + dp
        recurs = no_ident and rank is None and len(u.entries) >= 5 and e < 1.0   # no identifiers to lean on (gettext, docs): recurrence counts
        if recurs:
            e += min(1.2, 0.3 * math.log2(len(u.entries)))
        forced = l in include
        ratio = density_ratio(u.occ, total_tokens, rank)
        if l in exclude:
            excluded.append((l, u.occ, "excluded with --exclude"))
            continue
        if stop and not forced:
            excluded.append((l, u.occ, "generic (UI/boilerplate stoplist)"))
            continue
        common = rank is not None
        if not forced:
            if u.occ < opts["min_count"]:
                continue
            if common and len(u.entries) < MIN_STRINGS_COMMON:
                excluded.append((l, u.occ, "common word, too few strings to show a special sense"))
                continue
            gate = GATE_COMMON_TOP if (rank is not None and rank <= 800) else GATE_COMMON if common else GATE_UNCOMMON
            e_gate = e
            if e_gate < gate - disc and not rescue_by_keys(u, rank, cd, k):
                excluded.append((l, u.occ, "common word without in-app evidence" if common else "no identifier or documentation evidence"))
                continue
            if u.occ >= 8 and u.nxt.most_common(1)[0][0] in STOP and u.nxt.most_common(1)[0][1] >= 0.7 * u.occ:
                excluded.append((l, u.occ, "formulaic frame ('%s %s' in %d%% of its uses)" % (l, u.nxt.most_common(1)[0][0], 100 * u.nxt.most_common(1)[0][1] // u.occ)))
                continue
            if common and ratio < GATE_RATIO:
                excluded.append((l, u.occ, "common word, not denser than everyday English"))
                continue
        sense = u.noun >= 2 and u.verb >= 2 and (e > 0 or forced)
        capfrac = u.cap_mid / float(u.cap_mid + u.lower) if (u.cap_mid + u.lower) else 0
        score = rarity_of(rank) + e + 0.4 * math.log2(1 + u.occ) + 0.3 * math.log2(1 + min(ratio, 400)) \
            + (0.6 if sense else 0) + (0.5 if u.cap_mid >= 2 and capfrac >= 0.6 else 0) - (1.5 if common and not sense else 0)   # an everyday word needs a visible sense to outrank jargon
        disp = u.surf.most_common(1)[0][0].lower() if u.surf else l
        disp = l if disp.endswith("s") and lemma(disp) == l else disp
        ev = ["in %s string(s), %s occurrence(s)" % (pretty(len(u.entries)), pretty(u.occ))]
        if k:
            ev.append("in %s key path(s)%s" % (pretty(k), " incl. " + ", ".join(u.key_ex[:2]) if u.key_ex else ""))
        if cd:
            ev.append("in %s code identifier(s)/name(s)" % pretty(cd))
        if dp:
            ev.append("README/docs heading" if dp >= 1 else "mentioned in README/docs")
        if recurs:
            ev.append("recurs in %d strings (no key-path, code or docs evidence available)" % len(u.entries))
        ev.append(common_label(rank) + (" -> distinctive" if not common else " -> everyday word, %.0fx denser here than its rank predicts" % ratio))
        if sense:
            ev.append("used as noun (%d) and as verb (%d): sense-sensitive" % (u.noun, u.verb))
        if forced:
            ev.append("included by the agent (--include)")
        cand[l] = {"term": disp, "category": "special-sense" if common else "domain-term", "kind": "term", "score": round(score, 3),
                   "occurrences": u.occ, "strings": len(u.entries), "translateTerm": True, "caseSensitive": False,
                   "evidence": ev, "eids": sorted(u.entries), "rank": rank,
                   "senses": {"noun": u.noun, "verb": u.verb} if sense else None}
    # ---- terms: phrases ----
    pcand = {}
    for g, (c, eids, surf) in sorted(ngr.items()):
        ws = g.split()
        if c < max(2, opts["min_count"]) or len(ws) < 2:
            continue
        if (words.is_ui_stop(ws[0]) and ws[0] not in PHRASE_EDGE_OK) or (words.is_ui_stop(ws[-1]) and ws[-1] not in PHRASE_EDGE_OK) \
                or any(w in brand_words for w in ws):
            continue
        us = [unis.get(w) for w in ws]
        if any(x is None for x in us):
            continue
        glue = max(c / float(max(1, us[0].occ)), c / float(max(1, us[-1].occ)))
        if glue < 0.1:
            continue
        kt = sum(1 for t in st["keytext"] if (" " + g + " ") in t) if c >= 3 else 0
        if glue < 0.3 and kt < 3:   # words that stick together weakly need the app's own key paths to vouch for the phrase
            continue
        core = [w for w in ws if w not in ("of", "as")]
        ranks = [words.rank_of(w) for w in core]
        rare = max(rarity_of(r) for r in ranks)
        # anchor: one word that is itself a term (passes its own gate) or is uncommon in English and used in the app's identifiers
        anchors = [w for w in core if w in cand or (words.rank_of(w) is None or words.rank_of(w) > 2000) and evidence_parts(w)[0] + evidence_parts(w)[1] >= 1.0]
        cdp = proj.code_df2.get(g, 0)
        dph = any(g in h for h in proj.doc_headings) if proj.doc_headings else False
        dpm = proj.doc_phrase(g) if proj.doc_text else False
        pe = min(3.0, 0.9 * math.log2(1 + kt)) + min(2.0, 0.5 * math.log2(1 + cdp)) + (1.0 if dph else 0.5 if dpm else 0)
        wordsev = max(evidence_parts(w)[0] + evidence_parts(w)[1] for w in core)
        if not anchors and not (kt >= 2 or dph or cdp >= 2):
            excluded.append((g, c, "phrase without a distinctive anchor word"))
            continue
        if not (kt >= 2 or cdp >= 1 or dph) and not (c >= 3 and glue >= 0.5):
            excluded.append((g, c, "phrase without in-app evidence"))
            continue
        if c < 3 and kt < 3 and not dph:
            excluded.append((g, c, "phrase seen only twice, no key-path or docs evidence"))
            continue
        score = rare + pe + 0.4 * wordsev + glue * 1.5 + 0.4 * math.log2(1 + c)
        disp = surf.most_common(1)[0][0]
        ev = ["in %s string(s), %s occurrence(s); the words stick together (%.0f%%)" % (pretty(len(eids)), pretty(c), 100 * min(1.0, glue))]
        if kt:
            ev.append("phrase in %s key path(s)" % pretty(kt))
        if cdp:
            ev.append("phrase in %s code identifier(s)" % pretty(cdp))
        if dph or dpm:
            ev.append("README/docs heading" if dph else "mentioned in README/docs")
        ev.append("anchor word(s): " + ", ".join(anchors[:3]) + "; " + "; ".join("%s (%s)" % (w, common_label(words.rank_of(w))) for w in core)[:120])
        pcand[g] = {"term": disp, "category": "domain-term", "kind": "phrase", "score": round(score, 3), "occurrences": c, "strings": len(eids),
                    "translateTerm": True, "caseSensitive": False, "evidence": ev, "eids": sorted(eids), "rank": None, "senses": None}
    # longer phrases swallow shorter ones with (almost) the same count
    for g in sorted(pcand, key=lambda x: (-len(x), x)):
        for g2 in sorted(pcand):
            if g2 in pcand and g in pcand and g2 != g and len(g2.split()) < len(g.split()) and (" " + g2 + " ") in (" " + g + " ") \
                    and pcand[g]["occurrences"] >= 0.85 * pcand[g2]["occurrences"]:
                excluded.append((g2, pcand[g2]["occurrences"], "covered by longer phrase '%s'" % pcand[g]["term"]))
                del pcand[g2]
    # a unigram that lives almost only inside an admitted phrase is dropped in favour of the phrase
    for l in sorted(cand):
        cov, host = 0.0, None
        for g in sorted(pcand):
            p = pcand[g]
            if l in g.split() and cand[l]["occurrences"] and p["occurrences"] / float(cand[l]["occurrences"]) > cov:
                cov, host = p["occurrences"] / float(cand[l]["occurrences"]), p["term"]
        if cov >= 0.6 and l not in include:
            excluded.append((l, cand[l]["occurrences"], "covered by phrase '%s'" % host))
            del cand[l]
    groups = variant_groups(st, words, opts)
    # members of a concept family (key / string / phrase, member / contributor, plan / tier ...) get a term row of their own even when
    # the word is common in English: the group says the app uses them as one concept, and a translator needs the preferred wording
    for grp in groups:
        fam = grp["kind"][len("synonym family: "):] if grp["kind"].startswith("synonym family: ") else None
        if fam not in CONCEPT_FAMILIES:
            continue
        for v in grp["variants"]:
            form = v["form"]
            l = lemma(form)
            u = unis.get(l)
            if " " in form or "-" in form or not u or l in cand or l in brand_words or l in exclude or len(l) < 3 or u.occ < 3 or words.is_ui_stop(l):
                continue
            kp_, cp_, dp_, k_, cd_ = evidence_parts(l)
            if not u.keys and cd_ < 3:
                continue
            rank = words.rank_of(l)
            ratio = density_ratio(u.occ, total_tokens, rank)
            ev = ["in %s string(s), %s occurrence(s)" % (pretty(len(u.entries)), pretty(u.occ))]
            if u.keys:
                ev.append("in %s key path(s)%s" % (pretty(len(u.keys)), " incl. " + ", ".join(u.key_ex[:2]) if u.key_ex else ""))
            if cd_:
                ev.append("in %s code identifier(s)/name(s)" % pretty(cd_))
            ev.append("member of the consistency group '%s' (%s): one concept written several ways, so it keeps a row of its own" % (
                fam, ", ".join(x["form"] for x in grp["variants"][:4])))
            ev.append(common_label(rank))
            cand[l] = {"term": l, "category": "special-sense" if rank is not None else "domain-term", "kind": "term", "member": True,
                       "score": round(rarity_of(rank) + kp_ + cp_ + dp_ + 0.4 * math.log2(1 + u.occ) + 0.3 * math.log2(1 + min(ratio, 400)) + 3.0, 3),
                       "occurrences": u.occ, "strings": len(u.entries), "translateTerm": True, "caseSensitive": False,
                       "evidence": ev, "eids": sorted(u.entries), "rank": rank, "senses": None}
    for l in sorted(cand):
        terms.append(cand[l])
    for g in sorted(pcand):
        terms.append(pcand[g])
    terms.sort(key=lambda r: (-r["score"], r["term"].lower()))
    return dict(own=brands, acros=acros, third=third, codes=codes, terms=terms, groups=groups), excluded, seeds


def variant_groups(st, words, opts):
    """'Pick one' groups: spelling variants (cancelled/canceled, e-mail/email, style guide/styleguide), case variants of a phrase,
    and the synonym families from references/synonym-families.txt."""
    unis, spell = st["unis"], st["spell"]
    out = []
    seen_keys = set()

    def canon(s):
        s = re.sub(r"[-' ’_]", "", s.lower())
        s = re.sub(r"lled$|lling$|lls$|lled", lambda m: m.group(0).replace("ll", "l"), s)
        s = re.sub(r"(?<=[a-z])is(e|ed|es|ing|ation)$", lambda m: "iz" + m.group(1), s)
        s = re.sub(r"our(s|ed|ing)?$", lambda m: "or" + (m.group(1) or ""), s)
        s = re.sub(r"(?<=[a-z])re$", "er", s) if len(s) > 5 else s
        return s
    groups = collections.defaultdict(collections.Counter)
    for raw, surfs in spell.items():
        for s, c in surfs.items():
            if len(re.sub(r"[^a-z]", "", s)) < 4:
                continue
            groups[canon(raw)][s] += c
    for ck, surfs in sorted(groups.items()):
        # drop plural-only differences: fold surfaces to lemmas and keep distinct ones
        by_lemma = {}
        for sf, c in surfs.items():
            lk = " ".join(lemma(w) for w in re.split(r"(?<=\S) (?=\S)", sf))
            ent = by_lemma.setdefault(lk, [0, collections.Counter()])
            ent[0] += c
            ent[1][sf] += c
        by_lemma = {ent[1].most_common(1)[0][0]: ent[0] for ent in by_lemma.values()}
        if len(by_lemma) < 2:
            continue
        variants = sorted(by_lemma.items(), key=lambda kv: (-kv[1], kv[0]))
        # only keep pairs where the difference is spelling/spacing/hyphen, never two real words
        forms = [v for v, _ in variants]
        if any(words.rank.get(f.replace(" ", ""), 0) and words.rank.get(f.replace(" ", "")) < 300 for f in forms):
            continue
        if any(all(p in STOP or words.rank_of(p) is not None and words.rank_of(p) < 300 for p in f.replace("-", " ").split()) for f in forms):
            continue
        if sum(c for _, c in variants) < 4 or variants[1][1] < 2:   # a one-off variant (needs-improvement x1) is an identifier leak or a typo, not a decision
            continue
        if len({f.replace("’", "'") for f in forms}) < 2:
            continue   # curly vs straight apostrophe is typography, not a term choice
        if any(len(f.split()[0]) < 3 for f in forms):
            continue   # "th century": a fragment of something else
        out.append({"term": variants[0][0], "category": "consistency-group", "kind": "spelling variants",
                    "score": round(2.6 + 0.6 * math.log2(1 + sum(c for _, c in variants)) + 4.0 * (1.0 - variants[0][1] / float(sum(c for _, c in variants))), 3),
                    "occurrences": sum(c for _, c in variants), "strings": sum(c for _, c in variants),
                    "variants": [{"form": v, "count": c} for v, c in variants], "translateTerm": True, "caseSensitive": False,
                    "evidence": ["the same word is written %d ways: %s" % (len(variants), ", ".join("%s (%d)" % (v, c) for v, c in variants)),
                                 "pick one spelling; translators copy whatever they see"], "eids": []})
        seen_keys.add(ck)
    # case variants of multi-word phrases in running text
    for g, (low, cap) in sorted(st["casev"].items()):
        nl, nc = sum(low.values()), sum(cap.values())
        if nl >= 2 and nc >= 2 and nl + nc >= 6 and all(not words.is_ui_stop(w) for w in g.split()) \
                and any(words.rank_of(w) is None or words.rank_of(w) > 800 for w in g.split()):
            forms = sorted(list(low.items()) + list(cap.items()), key=lambda kv: (-kv[1], kv[0]))
            out.append({"term": forms[0][0], "category": "consistency-group", "kind": "case variants",
                        "score": round(2.0 + 0.3 * math.log2(1 + nl + nc) + 4.0 * (1.0 - forms[0][1] / float(nl + nc)), 3), "occurrences": nl + nc, "strings": nl + nc,
                        "variants": [{"form": v, "count": c} for v, c in forms[:4]], "translateTerm": True, "caseSensitive": False,
                        "evidence": ["capitalised and lowercase mid-sentence: %s" % ", ".join("%s (%d)" % (v, c) for v, c in forms[:4]),
                                     "decide whether it is a defined term (capitalised) or a plain noun"], "eids": []})
    # synonym families
    for name, members in load_families():
        found = []
        for m in members:
            ws = m.split()
            if len(ws) == 1:
                u = unis.get(lemma(m.replace("-", " ").split()[0]) if "-" not in m else m)
                n = u.occ if u else 0
            else:
                n = st["ngr"].get(" ".join(lemma(w) for w in ws), [0])[0]
            if n >= 3:
                found.append((m, n))
        if len(found) >= 2 and not (len({re.sub(r"[-' ’_]", "", m) for m, _ in found}) < 2):
            found.sort(key=lambda kv: (-kv[1], kv[0]))
            out.append({"term": found[0][0], "category": "consistency-group", "kind": "synonym family: " + name,
                        "score": round(3.0 + (1.0 if name in CONCEPT_FAMILIES else 0.0) + 0.3 * math.log2(1 + sum(n for _, n in found)) + 4.0 * (1.0 - found[0][1] / float(sum(n for _, n in found))), 3),
                        "occurrences": sum(n for _, n in found), "strings": sum(n for _, n in found),
                        "variants": [{"form": m, "count": n} for m, n in found], "translateTerm": True, "caseSensitive": False,
                        "evidence": ["%s: the source uses %s" % (name, ", ".join("%s (%d)" % (m, n) for m, n in found)),
                                     "ask the user which wording is canonical; a script cannot know whether these are one concept"],
                        "eids": []})
    out.sort(key=lambda r: (-r["score"], r["term"].lower()))
    return out


STUBS = {
    "brand/do-not-translate": "Name or token that stays as written in every language (confirm). Add: what it is, and whether it is inflected or transliterated in any target language.",
    "acronym": "Acronym that stays as written. Add: what it stands for in this product and whether a translator should expand it or keep it bare.",
    "third-party-name": "Probably another company's or a technical name: keep as-is. Confirm it is not this app's own term, and say what it is.",
    "domain-term": "Define what '{t}' means in this product in one sentence; add the intended translation concept and what it must not be confused with.",
    "special-sense": "'{t}' is an everyday word used in a special sense here. State that sense, e.g. what a translator would wrongly pick, and the right rendering.",
    "consistency-group": "Pick one wording for this concept ({v}); name the preferred term and ask translators to use it everywhere.",
}
BLOCK_ORDER = ["brand/do-not-translate", "acronym", "third-party-name", "domain-term", "special-sense", "consistency-group"]
MAX_GROUPS = 25   # consistency groups always shown (all the pool finds, up to this many)
SHORTLIST = 30   # the first rows of the list are a balanced shortlist, ready to present


def rows_from(blocks, entries, opts, ex_list):
    """The list is built in two passes, each in block order (own names, acronyms to keep, third-party names, terms, consistency groups,
    code literals last in the name block):
    1. the SHORTLIST (the first min(30, limit/2) rows): a few of each name block, up to a fifth consistency groups, the rest terms;
    2. the remaining room up to --limit, by block caps (names 13%, acronyms 15%, third-party names 8%, code literals 5%, groups 30%,
       special-sense words 15% except members of a concept family); room a block does not use flows to the terms."""
    own, acros, third, codes = blocks["own"], blocks["acros"], blocks["third"], blocks["codes"]
    terms, groups = blocks["terms"], blocks["groups"]
    limit = opts["limit"]
    if not limit:
        return _finish(own + acros + third + codes + terms + groups, entries)
    rows = _shown_rows(blocks, own, acros, third, codes, terms, groups, limit)
    seen = {id(r) for r in rows}
    # the acronym block (every acronym with key-path, code-identifier or docs evidence) and the consistency groups (up to MAX_GROUPS) are
    # not subject to --limit: a translator gets them wrong most often, and the user decides each one
    extra = [r for r in acros if id(r) not in seen and (r.get("key_paths") or r.get("code_files") or r.get("in_docs"))]
    extra += [r for r in groups[:MAX_GROUPS] if id(r) not in seen]
    return _finish(rows + extra, entries)


def _shown_rows(blocks, own, acros, third, codes, terms, groups, limit):
    n_short = min(SHORTLIST, max(1, limit // 2))
    f = lambda frac, lo=1: max(lo, int(round(limit * frac)))
    q = {"own": min(len(own), max(1, int(round(n_short * 0.15)))), "acros": min(len(acros), max(1, int(round(n_short * 0.2)))),
         "third": min(len(third), max(1, int(round(n_short * 0.1)))), "groups": min(len(groups), max(1, int(round(n_short * 0.2))))}
    pools = {"own": own, "acros": acros, "third": third, "codes": codes, "groups": groups}
    cap_special = f(SPECIAL_SHARE)
    taken = {k: list(v[:q.get(k, 0)]) for k, v in pools.items()}
    t_short, n_sp = [], 0
    for r in terms:
        if len(t_short) >= n_short - sum(len(v) for v in taken.values()):
            break
        if r["category"] == "special-sense" and not r.get("member"):
            if n_sp >= cap_special:
                continue
            n_sp += 1
        t_short.append(r)
    taken["terms"] = t_short
    caps = {"own": f(0.13), "acros": f(0.15), "third": f(0.08), "codes": f(0.05, 0), "groups": f(0.30)}
    if not codes:
        caps["codes"] = 0
    chosen_ids = {id(r) for v in taken.values() for r in v}
    used = sum(len(v) for v in taken.values())
    rest = {k: [r for r in pools[k] if id(r) not in chosen_ids] for k in pools}
    for k in ("own", "acros", "third", "codes", "groups"):
        room = max(0, min(caps[k] - len(taken[k]), limit - used))
        add = rest[k][:room]
        taken[k] += add
        used += len(add)
    members = [r for r in terms if r.get("member")][:2]   # concept-family members (key, string, phrase ...) are first in line for the remaining term slots
    for r in members + [r for r in terms if r not in members]:
        if used >= limit:
            break
        if id(r) in chosen_ids or any(r is x for x in taken["terms"]):
            continue
        if r["category"] == "special-sense" and not r.get("member"):
            if n_sp >= cap_special:
                continue
            n_sp += 1
        taken["terms"].append(r)
        used += 1
    spare = limit - used   # unused room: more special-sense words, then more acronyms and own names, then more groups (never more third-party names)
    seen = {id(r) for v in taken.values() for r in v}
    for k in ("terms", "acros", "own", "groups"):   # third-party names stay capped whatever room is left
        src = terms if k == "terms" else pools[k]
        extra = [r for r in src if id(r) not in seen][:max(0, spare)]
        taken[k] += extra
        seen |= {id(r) for r in extra}
        spare -= len(extra)
    def order(rows, shortlist):
        rank = {c: i for i, c in enumerate(BLOCK_ORDER)}
        return sorted(rows, key=lambda r: (2.5 if r["kind"] == "code" else rank[r["category"]], -r["score"], r["term"].lower()))
    allrows = [r for v in taken.values() for r in v]
    head = order([r for r in allrows if id(r) in chosen_ids], True)
    tail = order([r for r in allrows if id(r) not in chosen_ids], False)
    return (head + tail)[:limit]


def _finish(rows, entries):
    out = []
    for r in rows:
        ex = []
        for eid in r.get("eids", [])[:3]:
            f, k, tx = entries[eid]
            ex.append("%s: %s" % (k, tx[:110]))
        row = dict(r)
        row.pop("eids", None)
        row["examples"] = ex
        row["note_stub"] = STUBS[r["category"]].format(t=r["term"], v=", ".join(v["form"] for v in r.get("variants", [])[:4]))
        row["description"] = ""
        row["existing"] = False
        row["status"] = "proposed"
        row["reason"] = r["evidence"][1] if len(r["evidence"]) > 1 else r["evidence"][0]
        row["count"] = r["occurrences"]
        row.setdefault("variants", [])
        out.append(row)
    return out


def language_note(entries):
    """Warn when the source does not look English: stop words, plural folding and the capital-letter rule are English-only."""
    words = [w.lower() for _, _, t in entries for w, _ in tokens(PLACEHOLDER_RE.sub(" ", t))]
    if len(words) < 30:
        return "", True
    nospace = sum(1 for _, _, t in entries if NO_SPACE_RE.search(t))
    if nospace > len(entries) * 0.3:
        return ("note: much of this text is in a script this extractor does not split into words (Chinese, Japanese, Thai, Khmer, Korean ...): "
                "lowercase phrases cannot be found, results are limited to Latin-script names, acronyms and code tokens. "
                "Extract terms by hand or from the translated side of a pair."), False
    stop = sum(1 for w in words if w in STOP) / len(words)
    if stop < 0.06:
        return ("note: the text does not look English (few English stop words): the common-word baseline, the stoplist, plural folding "
                "and the capital-letter rule are English-only and are switched off. Only language-independent signals are used: "
                "CamelCase and all-caps tokens, code literals, seeded product names, domain names, spelling/hyphen variants. "
                "Find the domain terms of the language by asking the user."), False
    return "", True


def load_existing(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        items = data.get("terms", data.get("glossaries", []))  # neutral shape, or GET /projects/{id}/glossary
    else:
        items = data
    terms = []   # (casefolded text, exactMatch, caseSensitive, raw text): the server's duplicate identity
    for it in items:
        em, cs = True, False
        if isinstance(it, dict):
            em = True if it.get("exactMatch") is None else str(it.get("exactMatch")).lower() in ("true", "1", "yes")
            cs = str(it.get("caseSensitive")).lower() in ("true", "1", "yes")
        if isinstance(it, str):
            ts = [it]
        elif isinstance(it.get("term"), list):  # API shape: term is a list of {lang, term}
            ts = [x.get("term") for x in it["term"] if isinstance(x, dict)]
        else:
            ts = [it.get("term")]
        for t in ts:
            if t:
                terms.append((t.strip().casefold(), em, cs, t.strip()))
    return terms


def is_existing(term, case_sensitive, ex):
    """Same rule as to_localazy.py: same text and exactMatch (new rows default to whole word); case counts only if both are caseSensitive."""
    t = term.strip()
    return any(f == t.casefold() and em and not (case_sensitive and cs and raw != t) for f, em, cs, raw in ex)


CSV_COLS = ["term", "category", "count", "kind", "translateTerm", "caseSensitive", "existing", "approved",
            "description", "note_stub", "evidence", "examples"]


def to_csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLS)
    for r in rows:
        w.writerow([r["term"], r["category"], r["count"], r["kind"], str(r["translateTerm"]).lower(),
                    str(r["caseSensitive"]).lower(), str(r["existing"]).lower(), "", r["description"], r["note_stub"],
                    " ; ".join(r["evidence"]), " | ".join(r["examples"])])
    return buf.getvalue()


def to_text(rows):
    out = []
    cat = None
    for i, r in enumerate(rows, 1):
        if r["category"] != cat:
            cat = r["category"]
            out.append("")
            out.append("== %s ==" % cat)
        flag = " (already in glossary)" if r["existing"] else ""
        tr = "translate" if r["translateTerm"] else "keep untranslated"
        out.append("%2d. %s  [%s, %s]%s" % (i, r["term"], r["kind"], tr, flag))
        for e in r["evidence"]:
            out.append("      - " + e)
        if r["examples"]:
            out.append("      e.g. " + r["examples"][0])
        out.append("      note: " + r["note_stub"])
    return "\n".join(out).lstrip("\n") + "\n"


PROPOSED = {"brand/do-not-translate": "keep as-is", "acronym": "keep as-is", "third-party-name": "keep as-is (confirm)",
            "domain-term": "translate (define)", "special-sense": "translate (define the sense)", "consistency-group": "pick one"}
CATEGORY_LABEL = {"brand/do-not-translate": "own brand/product", "acronym": "acronym to keep", "third-party-name": "third-party name",
                  "domain-term": "domain term", "special-sense": "special sense", "consistency-group": "consistency group"}


MD_TODO = {"brand/do-not-translate": "what it is; inflected or transliterated anywhere?", "acronym": "what it stands for here; expand in notes or keep bare?",
           "third-party-name": "confirm it is not the app's own term; what is it?", "domain-term": "one-sentence meaning in this product, and what it is not",
           "special-sense": "name the special sense and the wrong rendering to avoid", "consistency-group": "pick one and say why"}


def short_evidence(r):
    """Compact evidence for the md table: counts of strings, key paths, code identifiers, docs, plus the group or sense hint."""
    ev = " ; ".join(r["evidence"])
    out = []
    m = re.search(r"in ([\d,]+) string", ev)
    out.append("%s string(s)" % (m.group(1) if m else r.get("strings", "?")))
    m = re.search(r"in ([\d,]+) key path", ev)
    if m:
        out.append("%s key path(s)" % m.group(1))
    m = re.search(r"in ([\d,]+) code identifier", ev)
    if m:
        out.append("%s code ids" % m.group(1))
    if "README/docs" in ev:
        out.append("docs")
    if "product name seeded from" in ev:
        out.append(re.search(r"product name seeded from ([^;]+)", ev).group(1).strip())
    if "denser here" in ev:
        out.append(re.search(r"(\d+)x denser", ev).group(0) if re.search(r"(\d+)x denser", ev) else "denser than English")
    if "noun" in ev and "verb" in ev:
        out.append("noun and verb")
    if "member of the consistency group" in ev:
        out.append("group member")
    if r["category"] == "third-party-name":
        out.append("no sign it is the app's own name")
    if r["category"] == "consistency-group":
        return _cell(r["evidence"][0], 120)
    return "; ".join(out)


def _cell(text, n=150):
    text = re.sub(r"\s+", " ", str(text)).replace("|", "/")
    return text if len(text) <= n else text[:n - 1].rstrip() + "..."


def to_md(rows, info, top=0):
    """The ready-to-paste review table. Rows come with a TODO note: the agent rewrites every note (check_report.py refuses TODO
    notes), drops rejected rows and adds what the script missed."""
    groups = [r for r in rows if r["category"] == "consistency-group"]
    plain = [r for r in rows if r["category"] != "consistency-group"]
    if top:   # only the first `top` names and terms; every acronym and every group stays
        keep, n = [], 0
        for r in plain:
            if r["category"] == "acronym" or n < top:
                keep.append(r)
                n += r["category"] != "acronym"
        plain = keep
    out = ["# Glossary shortlist", ""]
    out.append("Source: %d strings, %s mode. Pool: %d candidates; shown %d (every acronym with evidence and every consistency group included). "
               "This table is the proposal, not the answer: complete `judge-worksheet.md` first (--worksheet FILE), then write the report. "
               "A report that only says '%d candidates found' has not done the work." % (
                   info["strings"], info["mode"], info["total"], len(plain) + len(groups), info["total"]))
    out += ["", "Assumptions (state them if you could not ask): domain = ?; own brand/product names = ?; source language = ?", ""]
    out += ["## Terms, names and acronyms", "",
            "| # | Term | Category | Proposed | Evidence | Note (rewrite in one line) |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(plain, 1):
        out.append("| %d | %s | %s | %s | %s | TODO: %s |" % (i, _cell(r["term"], 60), CATEGORY_LABEL[r["category"]], PROPOSED[r["category"]],
                                                         short_evidence(r), MD_TODO[r["category"]]))
    if groups:
        out += ["", "## Consistency groups needing a decision", "",
                "| Concept | Wordings in the source (count) | Suggested canonical | Decision (rewrite) |", "|---|---|---|---|"]
        for r in groups:
            out.append("| %s | %s | %s | TODO: pick one and say why |" % (
                _cell(r["kind"].replace("synonym family: ", ""), 50),
                _cell(", ".join("%s (%d)" % (v["form"], v["count"]) for v in r["variants"][:5]), 110), _cell(r["term"], 40)))
    gen = info["generic"]
    out += ["", "## Left out", "",
            "Left out as generic: %d words (stoplist: please, want, select, click ...); another %d dropped without evidence. Notable exclusions: %s." % (
                len(gen), info["other_excluded"], ", ".join("%s (%d x)" % (w, c) for w, c, _ in gen[:5]) or "none"),
            "", "## Judge checklist (apply before you show this)", "",
            "1. Drop a row unless a translator, given only the string, would plausibly pick a wrong rendering, leave a name translated, or the product needs one fixed wording. Everyday words (please, want, select, error ...) never stay on frequency.",
            "2. Names: own names first. Third-party names (Google, Android ...) are only likely keep-as-is; say so, do not call them brands.",
            "3. Acronyms: keep them in the list (CDN, API, URL ...); decide whether the note should expand them.",
            "4. Special-sense words: keep only if you can name the sense in one sentence (seat = licence unit, key = translation key).",
            "5. Consistency groups: pick the canonical wording; unclear ones are questions for the user, not guesses.",
            "6. Rewrite EVERY note in your own words from the evidence; delete the TODO text; add terms you know the script missed.",
            "7. If you could not ask, state your assumptions above and continue: this step never waits for answers."]
    return "\n".join(out) + "\n"


WS_HEAD = ["#", "Term", "Category", "Evidence", "Keep/Drop", "Sense in this app", "Translate/keep", "Note"]


def worksheet_term(r):
    """Group rows are written as their wordings (key / string / segment / phrase); everything else as the term."""
    if r["category"] == "consistency-group" and r.get("variants"):
        return " / ".join(v["form"] for v in r["variants"][:5])
    return r["term"]


def to_worksheet(rows, info):
    """The judge worksheet: one row per shown candidate; the agent fills Keep/Drop, Sense, Translate/keep and Note for EVERY row.
    check_report.py --worksheet FILE verifies it (no TODO cell, every pool row kept or dropped, real notes)."""
    out = ["# Judge worksheet", "",
           "The uncommon-meaning rule: everyday words such as 'please' stay out of a glossary unless they have an uncommon meaning in the given context. "
           "A row stays only if a translator, given just the string, would plausibly get it wrong (a name left translated, an acronym expanded or inflected, "
           "jargon rendered literally, an everyday word used in a special sense, one concept written several ways).", "",
           "Fill EVERY row; the cells below say TODO until you do. A worksheet with a TODO left, or a row missing, is not finished and `check_report.py` fails it.",
           "- **Keep/Drop**: `keep`, `drop` or `ask` (keep, but a human must decide; say what the question is in Note).",
           "- **Sense in this app**: one line in your own words, what it means HERE and what a translator would wrongly pick. Dropped rows: `-`.",
           "- **Translate/keep**: `keep as-is`, `translate` (say how, e.g. `translate, noun sense`) or for a consistency group `pick: <the wording>`.",
           "- **Note**: kept rows: the guidance for translators in one line (at least 20 characters). Dropped rows: the reason, e.g. `everyday word`, `file format`, `content, not terminology`.",
           "- Add rows for terms the script missed (category `added`). Never copy the script's stub text; write it from the evidence.", "",
           "Source: %d strings, %s mode; pool %d candidates, %d rows below." % (info["strings"], info["mode"], info["total"], len(rows)), "",
           "| " + " | ".join(WS_HEAD) + " |", "|" + "---|" * len(WS_HEAD)]
    for i, r in enumerate(rows, 1):
        hint = "pick: %s?" % r["term"] if r["category"] == "consistency-group" else PROPOSED[r["category"]] + "?"
        out.append("| %d | %s | %s | %s | TODO | TODO | TODO (%s) | TODO |" % (
            i, _cell(worksheet_term(r), 80), CATEGORY_LABEL[r["category"]], short_evidence(r), _cell(hint, 40)))
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Build the candidate POOL for a glossary from source catalogs: evidence-based, short, in four categories "
                    "(brand/do-not-translate, domain-term, special-sense, consistency-group). Everyday vocabulary (please, want, "
                    "select, click ...) is excluded by default; the agent applies the 'uncommon meaning in this app' test to what is "
                    "left. Output is a proposal list for human review. Supported: " + ", ".join(sorted(LOADERS)))
    ap.add_argument("paths", nargs="+", help="files or directories")
    ap.add_argument("--existing", help="existing glossary JSON (list, {\"terms\": [...]}, or the {\"glossaries\": [...]} body of GET /projects/{id}/glossary); overlaps get existing=true")
    ap.add_argument("--min-count", type=int, default=2, help="minimum occurrences for a word or phrase (default 2); brand-like tokens are kept at 1")
    ap.add_argument("--max-words", type=int, default=3, help="longest phrase (default 3)")
    ap.add_argument("--source-lang", help="source language code (en, de, pt-BR, or a pseudo-locale xxa-xxg, which counts as English). "
                    "Directories holding several languages are reduced to this one; default en. Non-English sources use only "
                    "language-independent signals")
    ap.add_argument("--limit", type=int, default=60, help="most candidates written (default 60, 0 = all)")
    ap.add_argument("--include", default="", help="comma-separated words the agent wants in the pool despite the stoplist/gates "
                    "(after seeing special-sense evidence)")
    ap.add_argument("--exclude", default="", help="comma-separated words to drop")
    ap.add_argument("--brands", default="", help="comma-separated extra product/brand names to seed")
    ap.add_argument("--project-dir", help="repository root for identifier and README/docs signals (default: found by walking up from the first path)")
    ap.add_argument("--no-project-signals", action="store_true", help="do not read code identifiers or docs around the catalogs (catalog-only evidence)")
    ap.add_argument("--show-excluded", nargs="?", const=25, type=int, metavar="N",
                    help="print the N most frequent excluded words with the reason (default 25) on stderr")
    ap.add_argument("--why", default="", metavar="WORD[,WORD]", help="explain on stderr why each word or phrase is in the pool, "
                    "or why it was excluded (use it before --include)")
    ap.add_argument("--format", choices=["json", "csv", "text", "md"], default="json",
                    help="md = the ready-to-paste review table (shortlist, consistency groups, left-out count, judge checklist)")
    ap.add_argument("--top", type=int, default=0, help="md: show only the first N names and terms (default 0 = all shown rows; acronyms and groups always stay)")
    ap.add_argument("--worksheet", metavar="FILE", help="also write the judge worksheet (one row per shown candidate) to FILE, a new path (an "
                    "existing file is never replaced: exit 2); complete it before the report, then run check_report.py --worksheet FILE")
    a = ap.parse_args(argv)
    if a.min_count < 1 or a.max_words < 2 or a.limit < 0:
        ap.error("--min-count must be >= 1, --max-words >= 2, --limit >= 0")
    entries = []
    SOURCE_LANG["code"] = a.source_lang
    explicit = {p for p in a.paths if not os.path.isdir(p)}
    for f in collect_files(a.paths, a.source_lang):
        ext = os.path.splitext(f)[1].lower()
        if ext not in LOADERS:
            print(f"unsupported file type: {f}", file=sys.stderr)
            return 3
        try:
            with open(f, encoding="utf-8-sig") as fh:
                pairs = LOADERS[ext](fh.read())
        except (OSError, ValueError, ET.ParseError) as e:
            if f in explicit:
                print(f"cannot read {f}: {e}", file=sys.stderr)
                return 2
            print(f"skipped {f}: {e}", file=sys.stderr)   # found by a directory walk: not necessarily a catalog
            continue
        entries += [(f, k, t) for k, t in pairs]
    for n in SKIPPED_NOTES:
        print(n, file=sys.stderr)
    if not entries:
        print("no strings found: no supported catalog in the given paths", file=sys.stderr)
    note, english = language_note(entries)
    sl = (a.source_lang or "").lower()
    if sl and not (sl.split("-")[0].split("_")[0] == "en" or PSEUDO_EN_RE.match(sl)):
        english = False
        note = note or ("note: source language is %s: the English word lists, plural folding and the capital-letter rule are switched off; "
                        "only language-independent signals (CamelCase, acronyms, code literals, seeded names, domain names, spelling and hyphen "
                        "variants) are used. Ask the user for the domain terms." % a.source_lang)
    elif sl and (sl.split("-")[0].split("_")[0] == "en" or PSEUDO_EN_RE.match(sl)):
        english = True
        note = ""
    if note:
        print(note, file=sys.stderr)
    words = Words()
    for n in words.notes:
        print("note: " + n, file=sys.stderr)
    proj = Project()
    root = a.project_dir or find_project_root(a.paths)
    if root and os.path.isdir(root):
        proj.scan(root, words, want_code=not a.no_project_signals)
    opts = {"min_count": a.min_count, "max_words": a.max_words, "limit": a.limit,
            "include": [w for w in a.include.split(",") if w.strip()], "exclude": [w for w in a.exclude.split(",") if w.strip()],
            "brands": [w.strip() for w in a.brands.split(",") if w.strip()]}
    st, suspicious = analyse(entries, opts, words, proj, english)
    for _, k, t in suspicious:
        print(f"suspicious string skipped (looks like an instruction, treated as data): {k}: {t[:80]}", file=sys.stderr)
    if english:
        blocks, excluded, seeds = build_pool(st, opts, words, proj, english)
    else:
        blocks, excluded, seeds = build_pool_language_independent(st, opts, words, proj)
    total = sum(len(v) for v in blocks.values())
    allpool = [r for v in blocks.values() for r in v]
    ex = []
    if a.existing:
        try:
            ex = load_existing(a.existing)
        except (OSError, ValueError) as e:
            print(f"cannot read existing glossary: {e}", file=sys.stderr)
            return 2
    rows = rows_from(blocks, entries, opts, ex)
    for r in rows:
        r["existing"] = bool(ex) and is_existing(r["term"], bool(r.get("caseSensitive")), ex)
    if not rows:
        print("no candidates; for a small catalog try --min-count 1", file=sys.stderr)
    by_reason = collections.Counter(reason for _, _, reason in excluded)
    ex_top = sorted(excluded, key=lambda x: (-x[1], x[0]))
    generic = [x for x in excluded if x[2].startswith("generic")]
    print("%d pooled; excluded as generic or without evidence: %d (generic stoplist: %d). Top excluded: %s%s" % (
        total, len(excluded), len(generic), ", ".join("%s(%d)" % (w, c) for w, c, _ in ex_top[:8]),
        "" if a.show_excluded is not None else "  [--show-excluded for the list with reasons]"), file=sys.stderr)
    for w in [x.strip().lower() for x in a.why.split(",") if x.strip()]:
        inpool = [r for r in allpool if r["term"].lower() == w or any(v["form"].lower() == w for v in r.get("variants", []))]
        out_ = [x for x in excluded if x[0] == w or x[0] == lemma(w)]
        shown = [r for r in rows if r["term"].lower() == w]
        if inpool:
            print("  why %s: in the pool as %s (%s)%s" % (w, inpool[0]["category"], "; ".join(inpool[0]["evidence"][:2]),
                                                       "" if shown else ", below the --limit"), file=sys.stderr)
        elif out_:
            print("  why %s: excluded - %s (%d occurrence(s))" % (w, out_[0][2], out_[0][1]), file=sys.stderr)
        else:
            print("  why %s: never became a candidate (not found in the strings, below --min-count, or a single capitalised "
                  "word without enough evidence to be called a name)" % w, file=sys.stderr)
    if a.show_excluded is not None:
        for w, c, why in ex_top[:a.show_excluded]:
            print("  excluded: %-24s %5d  %s" % (w, c, why), file=sys.stderr)
    gen_ws = [x for x in ex_top if x[2].startswith("generic")]
    if a.worksheet:
        try:
            with open(a.worksheet, "x", encoding="utf-8") as fh:
                fh.write(to_worksheet(rows, {"strings": len(entries), "mode": "english" if english else "language-independent", "total": total}))
        except OSError as e:          # FileExistsError too: a file of the user's is never replaced
            print("cannot write worksheet: %s" % ("%s exists; use a new path" % a.worksheet if isinstance(e, FileExistsError) else e), file=sys.stderr)
            return 2
        print("judge worksheet written to %s (%d rows): fill every row, then run check_report.py --worksheet" % (a.worksheet, len(rows)), file=sys.stderr)
    if total > len(rows):
        print("%d candidates in the pool; showing %d (--limit 0 for all)." % (total, len(rows)), file=sys.stderr)
    if a.format == "json":
        print(json.dumps({"strings_scanned": len(entries), "files_read": sorted({f for f, _, _ in entries}), "source_language_mode": "english" if english else "language-independent",
                          "project_signals": {"root": None if not proj.root else "(scanned)", "code_files": proj.code_files, "doc_files": proj.doc_files,
                                              "seeded_names": sorted(v[0] for v in seeds.values())},
                          "total_candidates": total, "candidates": rows,
                          "excluded": {"count": len(excluded), "by_reason": dict(sorted(by_reason.items())),
                                       "top": [{"word": w, "occurrences": c, "reason": why} for w, c, why in ex_top[:25]]},
                          "suspicious_strings": [{"file": f, "key": k, "text": t[:200]} for f, k, t in suspicious]},
                         ensure_ascii=False, indent=2))
    elif a.format == "csv":
        sys.stdout.write(to_csv(rows))
    elif a.format == "md":
        gen_ = [x for x in ex_top if x[2].startswith("generic")]
        sys.stdout.write(to_md(rows, {"strings": len(entries), "mode": "english" if english else "language-independent", "total": total,
                                      "generic": gen_, "other_excluded": len(excluded) - len(gen_)}, a.top))
    else:
        sys.stdout.write(to_text(rows))
    return 0


def build_pool_language_independent(st, opts, words, proj):
    """Non-English source: no common-word baseline, no capital-letter rule. Only CamelCase, acronyms, code literals, seeded
    names/domains and spelling/hyphen variants."""
    unis = st["unis"]
    brands, codes, acros = [], [], []
    seeds = dict(proj.seeds)
    for b in opts["brands"]:
        seeds.setdefault(b.lower(), (b, "given with --brands"))
    for lab in st["dom"]:
        seeds.setdefault(lab, (lab.capitalize(), "domain name in the strings (%s.*)" % lab))
    for l, u in sorted(unis.items()):
        if u.occ == 0 or len(l) < 3:
            continue
        plain = [x for x in u.surf if "-" not in x and "'" not in x and "\u2019" not in x]
        if not plain:
            continue
        kind = disp = None
        if u.camel:
            kind, disp = "camelcase", next((x for x, _ in u.surf.most_common() if x in plain and CAMEL_RE.search(x)), None)
            if disp is None:
                kind = None
        elif l in seeds:
            kind, disp = "seed", seeds[l][0]
        elif u.caps_inline and len(l) <= 5 and u.lower == 0:
            kind, disp = "acronym", l.upper()
        if kind == "acronym":
            nk = len(u.keys)
            cd = proj.code_df.get(l, 0)
            acros.append({"term": disp, "category": "acronym", "kind": kind,
                          "score": round(3.0 + min(2.5, 0.5 * math.log2(1 + nk)) + min(1.5, 0.3 * math.log2(1 + cd)) + 0.4 * math.log2(1 + len(u.entries)), 3),
                          "occurrences": u.occ, "strings": len(u.entries), "translateTerm": False, "caseSensitive": True,
                          "evidence": ["%d occurrence(s) in %d string(s)" % (u.occ, len(u.entries)), "language-independent signal: acronym"]
                                      + (["in %d key path(s)" % nk] if nk else []),
                          "eids": sorted(u.entries)})
        elif kind:
            brands.append({"term": disp, "category": "brand/do-not-translate", "kind": kind,
                           "score": round({"seed": 8.0, "camelcase": 6.0}[kind] + 0.5 * math.log2(1 + len(u.entries)), 3),
                           "occurrences": u.occ, "strings": len(u.entries), "translateTerm": False, "caseSensitive": True,
                           "evidence": ["%d occurrence(s) in %d string(s)" % (u.occ, len(u.entries)), "language-independent signal: " + kind],
                           "eids": sorted(u.entries)})
    for tok, (c, eids, label) in sorted(st["code"].items()):
        if len(tok) >= 3:
            codes.append({"term": tok, "category": "brand/do-not-translate", "kind": "code", "score": round(1.5 + 0.3 * math.log2(1 + c), 3),
                          "occurrences": c, "strings": len(eids), "translateTerm": False, "caseSensitive": True,
                          "evidence": ["%s literal; %d occurrence(s)" % (label, c)], "eids": sorted(eids)})
    for blk in (brands, acros, codes):
        blk.sort(key=lambda r: (-r["score"], r["term"].lower()))
    terms = []
    for l, u in sorted(unis.items()):   # a word spelled the same in the text and in English key paths: kept as a loanword
        if u.occ >= 2 and len(l) >= 4 and len(u.roots) >= 2 and len(u.keys) >= 3 and l not in STOP and not re.search(r"\d", l) \
                and words.rank_of(l) is None and not words.is_ui_stop(l) \
                and not any(l == (b["term"].lower()) for b in brands + acros):
            terms.append({"term": l, "category": "domain-term", "kind": "term", "score": round(1.0 + 0.4 * math.log2(1 + len(u.keys)), 3),
                          "occurrences": u.occ, "strings": len(u.entries), "translateTerm": True, "caseSensitive": False,
                          "evidence": ["in %d string(s); also an identifier in %d key path(s) under %d prefixes, spelled the same: "
                                       "probably an English loanword kept in this language (language-independent signal)"
                                       % (len(u.entries), len(u.keys), len(u.roots)), "ask the user whether it stays English"],
                          "eids": sorted(u.entries)})
    terms.sort(key=lambda r: (-r["score"], r["term"].lower()))
    groups = [g for g in variant_groups(st, words, opts) if g["kind"] == "spelling variants"]
    return dict(own=brands, acros=acros, third=[], codes=codes, terms=terms, groups=groups), [], seeds


if __name__ == "__main__":
    sys.exit(main())
