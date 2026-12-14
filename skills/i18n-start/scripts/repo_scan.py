"""The scan of i18n-start: the files of a repository (translation-tool files set apart by name, never opened), catalogs and
their groups, i18n libraries, UI code, scopes (packages), the source language and the state of each scope. A library of
check_health.py: it reads files and never writes, runs nothing and uses no network.
"""
import sys
sys.dont_write_bytecode = True
import collections
import json
import os
import re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I (isolated mode) does not add the script folder
import routes  # noqa: E402

SKIP_DIRS = {"node_modules", ".git", ".hg", ".svn", "vendor", "dist", "build", "out", ".next", ".nuxt", ".svelte-kit",
             ".venv", "venv", "env", "__pycache__", "target", "Pods", ".gradle", ".idea", ".turbo", ".cache",
             "coverage", ".dart_tool", "DerivedData", ".pnpm-store", "bower_components", ".tox", ".mypy_cache"}
MANIFESTS = {"package.json", "pubspec.yaml", "build.gradle", "build.gradle.kts", "composer.json", "pyproject.toml", "Gemfile",
             "go.mod", "Cargo.toml"}
WORKSPACE_FILES = ("pnpm-workspace.yaml", "lerna.json", "nx.json", "rush.json", "turbo.json")
UI_EXT = {".jsx", ".tsx", ".vue", ".svelte", ".html", ".htm", ".dart", ".swift", ".astro", ".erb", ".twig"}
MAX_TEXT = 400000
CATALOG_BYTES = 2000000
TEST_PATH_RX = re.compile(r"(?:^|/)(?:tests?|specs?|__tests__|__mocks__|e2e|cypress|fixtures?|stories|storybook|demos?|examples?|"
                          r"playground)/|\.(?:spec|test|story|stories)\.[a-z]+$", re.I)
HINT_DIRS = routes.HINT_DIRS
I18N_PACKAGES = {
    "i18next": "i18next", "react-i18next": "react-i18next", "next-i18next": "next-i18next", "vue-i18n": "vue-i18n",
    "@nuxtjs/i18n": "vue-i18n (Nuxt)", "react-intl": "react-intl", "next-intl": "next-intl",
    "@angular/localize": "Angular native i18n", "@ngx-translate/core": "ngx-translate",
    "@jsverse/transloco": "Transloco", "@ngneat/transloco": "Transloco", "svelte-i18n": "svelte-i18n",
    "i18n-js": "i18n-js", "@lingui/core": "Lingui", "@lingui/react": "Lingui", "@formatjs/intl": "FormatJS",
    "typesafe-i18n": "typesafe-i18n", "vue3-i18n": "vue-i18n", "@intlify/vue-i18n-loader": "vue-i18n",
}
FLUTTER_RX = re.compile(r"flutter_localizations|^\s*(?:intl|easy_localization)\s*:", re.M)
# the app's own source or fallback locale in its i18n setup code (V: the four names the libraries document)
CODE_LOCALE_RX = re.compile(r"""\b(fallbackLocale|defaultLocale|fallbackLng|sourceLocale)\b["']?\s*[:=(]\s*\[?\s*['"]"""
                            r"""([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4})?)['"]""")
CODE_LOCALE_HINTS = ("i18n", "intl", "locale", "lang", "translat", "l10n", "next.config", "nuxt.config")
CODE_LOCALE_EXT = {".ts", ".js", ".mjs", ".cjs", ".tsx", ".jsx", ".vue"}
CODE_LOCALE_FILE_CAP = 150


class Scan:
    """Every file under `root` (SKIP_DIRS left out, links not followed), at most `max_files`. A translation-tool file
    (routes.TOOL_FILES) goes to `tool_files` and never to `files`, so no content reader ever walks it; read() refuses it."""

    def __init__(self, root, max_files):
        self.root, self.max_files = root, max_files
        self.files, self.tool_files = [], []
        self.truncated = False
        n = 0
        for dp, dns, fns in os.walk(root):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
            for fn in sorted(fns):
                n += 1
                if n > max_files:
                    self.truncated = True
                    break
                full = os.path.join(dp, fn)
                if os.path.islink(full):
                    continue
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                (self.tool_files if routes.tool_file(rel) else self.files).append(rel)
            if self.truncated:
                break
        self.fileset = set(self.files)
        self.manifest_dirs = set()
        for rel in self.files:
            parts = rel.split("/")
            if parts[-1] in MANIFESTS:
                self.manifest_dirs.add("/".join(parts[:-1]))
            for i, p in enumerate(parts[:-1]):
                if p.endswith(".xcodeproj"):
                    self.manifest_dirs.add("/".join(parts[:i]))

    def head(self, rel, size):
        """The first `size` bytes of a file as text, whatever its length (a header: an XLIFF file's declared languages), or None;
        a translation-tool file, also through a link, is never opened."""
        full = os.path.join(self.root, rel)
        if routes.tool_file(rel) or routes.tool_file(os.path.realpath(full)):
            return None
        try:
            with open(full, "rb") as fh:
                return fh.read(size).decode("utf-8", errors="replace")
        except OSError:
            return None

    def read(self, rel, limit=MAX_TEXT):
        full = os.path.join(self.root, rel)
        if routes.tool_file(rel) or routes.tool_file(os.path.realpath(full)):
            return None                   # never opened, whatever the caller asked, also through a link
        try:
            if os.path.getsize(full) > limit:
                return None
            with open(full, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return None
        return text[1:] if text.startswith("\ufeff") else text   # a UTF-8 BOM, as the helpers read it (utf-8-sig)

    def size(self, rel):
        try:
            return os.path.getsize(os.path.join(self.root, rel))
        except OSError:
            return 0

    def package_of(self, rel_dir):
        """The scope folder of a path's folder: the nearest folder at or above it with a package manifest, else the root."""
        d = rel_dir
        while d:
            if d in self.manifest_dirs:
                return d
            d = os.path.dirname(d)
        return ""


def under(rel, d):
    return d == "" or rel == d or rel.startswith(d + "/")


# ---- catalogs ----------------------------------------------------------------------------------------------------------

def _flatten(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.startswith("@"):
                continue                  # ARB metadata (`@key`, `@@locale`) and note entries are not strings
            out.update(_flatten(v, prefix + ("." if prefix else "") + str(k)))
    elif isinstance(obj, str):
        out[prefix] = obj
    return out


def yaml_values(text):
    """Approximate leaf strings of a YAML catalog: `key: value` lines with a non-empty scalar (no YAML parser here)."""
    d = {}
    for i, line in enumerate(text.splitlines()):
        m = re.match(r"""^\s*(?:-\s+)?([^\s#:'"][^:#]*|"[^"]+"|'[^']+')\s*:\s+(.+?)\s*$""", line)
        if m and not m.group(2).startswith(("|", ">", "&", "*", "#")):
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            d["%s@%d" % (m.group(1).strip("\"'"), i)] = v
    return d


def load_catalog(scan, rel):
    """{key: value} of a catalog file, or None when the format is not compared here (YAML is counted, not compared)."""
    ext = os.path.splitext(rel)[1].lower()
    text = scan.read(rel, CATALOG_BYTES)
    if text is None:
        return None
    try:
        if ext in (".json", ".arb"):
            return _flatten(json.loads(text))
        if ext == ".properties":
            d = {}
            for line in text.splitlines():
                line = line.strip()
                if line and line[0] not in "#!" and "=" in line:
                    k, v = line.split("=", 1)
                    if not k.strip().startswith("@@"):
                        d[k.strip()] = v.strip()
            return d
        if ext in (".po", ".pot"):
            d, mid = {}, None
            for line in text.splitlines():
                m = re.match(r'^(msgid|msgstr)\s+"(.*)"\s*$', line)
                if m and m.group(1) == "msgid":
                    mid = m.group(2)
                elif m and m.group(1) == "msgstr" and mid is not None:
                    d[mid] = m.group(2)
                    mid = None
            d.pop("", None)
            return d
        if ext == ".xml":
            return {m.group(1): m.group(2).strip() for m in re.finditer(r'<string\s+name="([^"]+)"[^>]*>(.*?)</string>', text, re.S)}
        if ext == ".strings":
            return {m.group(1): m.group(2) for m in re.finditer(r'"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', text)}
    except (ValueError, RecursionError):
        return None
    return None


def broken(scan, rel):
    """True when a catalog file a command would consume is read but does not parse: JSON, ARB and xcstrings that are not a
    JSON object, XML and XLIFF that are not well formed (one with entity declarations is not parsed here and passes). A file
    this scan does not read (too large, a translation-tool file) is not called broken: other rules decide about it."""
    ext = os.path.splitext(rel)[1].lower()
    if ext not in (".json", ".arb", ".xcstrings", ".xml", ".xlf", ".xliff"):
        return False
    text = scan.read(rel, CATALOG_BYTES)
    if text is None:
        return False
    if ext in (".json", ".arb", ".xcstrings"):
        try:
            return not isinstance(json.loads(text), dict)
        except (ValueError, RecursionError):
            return True
    if "<!ENTITY" in text or "<!DOCTYPE" in text:
        return False
    import xml.etree.ElementTree as ET
    try:
        ET.fromstring(text)
    except ET.ParseError:
        return True
    return False


def source_values(scan, rel):
    """{key: value} of a source catalog for counting: the compared formats, and YAML approximated line by line."""
    ext = os.path.splitext(rel)[1].lower()
    if ext in (".yml", ".yaml"):
        text = scan.read(rel, CATALOG_BYTES)
        return yaml_values(text) if text is not None else None
    return load_catalog(scan, rel)


def android_locale(d):
    """The locale of a `values-<qualifiers>` folder with its region or script kept: `ll`, `ll-RR` from `ll-rRR`, and
    `ll[-Scrp][-RR|-NNN]` from `b+ll+Scrp+RR`; qualifiers after the locale (orientation, night mode, a width) are left out.
    None when the folder names no known language."""
    return _android_split(d)[0]


def android_override(d):
    """True when a `values-<locale>-<more>` folder adds configuration qualifiers (night mode, orientation, a width) after the
    locale: a configuration override, which supplies only the entries it changes."""
    return _android_split(d)[1]


def _android_split(d):
    """(locale or None, configuration qualifiers after it)."""
    first, _, rest = d[len("values-"):].partition("-")
    m = re.match(r"^b\+([a-z]{2,3})(?:\+([A-Z][a-z]{3}))?(?:\+([A-Z]{2}|[0-9]{3}))?$", first)
    if m:
        if m.group(2) and m.group(2).lower() not in routes.SCRIPT_SUBTAGS:
            return None, False                # `b+fr+Home`: a script outside the allowlist names no locale
        parts = list(m.groups())
    elif re.match(r"^[a-z]{2,3}$", first):
        region = re.match(r"^r([A-Z]{2})(?:-|$)", rest)
        parts = [first, None, region.group(1) if region else None]
        rest = rest[3:].lstrip("-") if region else rest
    else:
        return None, False
    if parts[0] not in routes.LANGS:
        return None, False
    return "-".join(p for p in parts if p), bool(rest)


def classify_locale(rel):
    """(group, lang, kind) for a path that looks like a catalog, else None. lang '*' = Android `values/` or iOS `Base.lproj`:
    the default resources, whose language the file does not name."""
    parts = rel.split("/")
    name = parts[-1]
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    dirs = parts[:-1]
    if ext == ".xml" and name == "strings.xml" and dirs and dirs[-1].startswith("values"):
        d = dirs[-1]
        if d == "values":
            return ("/".join(dirs[:-1]) + "/values*/strings.xml", "*", "android")
        lg, override = _android_split(d)
        return ("/".join(dirs[:-1]) + "/values*/strings.xml", lg, "android-override" if override else "android") if lg else None
    if ext in (".strings", ".stringsdict") and dirs and dirs[-1].endswith(".lproj"):
        base = dirs[-1][:-6]
        grp = "/".join(dirs[:-1]) + "/*.lproj/" + name
        if base == "Base":
            return (grp, "*", "ios")
        lg = routes.lang_token(base)
        return (grp, lg, "ios") if lg else None
    if ext not in (".json", ".arb", ".po", ".properties", ".yml", ".yaml", ".xlf", ".xliff"):
        return None
    hint = any(d.lower() in HINT_DIRS for d in dirs)
    lg = routes.lang_token(stem)                                    # the language is the name: locales/de.json
    if lg and (hint or "-" in lg or "_" in stem):
        return ("/".join(dirs) + "/{lang}" + ext, lg, ext[1:])
    m = re.match(r"^(.+?)[._]([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4})?)$", stem)   # a suffix: messages.de.json, app_en.arb
    if m and hint:
        lg = routes.lang_token(m.group(2))
        if lg:
            return ("/".join(dirs) + "/" + m.group(1) + "{lang}" + ext, lg, ext[1:])
    for i in range(len(dirs) - 1, -1, -1):                          # a folder: locales/en/common.json, de/LC_MESSAGES/x.po
        lg = routes.lang_token(dirs[i])
        if lg and any(d.lower() in HINT_DIRS for d in dirs[:i]):
            g = dirs[:i] + ["{lang}"] + dirs[i + 1:]
            return ("/".join(g) + "/" + name, lg, ext[1:])
    return None


def xcstrings_langs(scan, rel):
    """(source language, every language) of an Xcode String Catalog, or None when it cannot be read."""
    text = scan.read(rel, CATALOG_BYTES)
    try:
        obj = json.loads(text) if text is not None else None
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("strings"), dict):
        return None
    src = routes.lang_token(str(obj.get("sourceLanguage") or ""))
    langs = {src} if src else set()
    for v in obj["strings"].values():
        if isinstance(v, dict) and isinstance(v.get("localizations"), dict):
            langs.update(filter(None, (routes.lang_token(str(k)) for k in v["localizations"])))
    return src, sorted(langs)


def collect_groups(scan):
    """{group pattern: [(rel, lang, kind)]}: catalogs grouped by the place of the language in their path (tests skipped)."""
    groups = {}
    for rel in scan.files:
        if TEST_PATH_RX.search(rel):
            continue
        if rel.endswith(".xcstrings"):
            got = xcstrings_langs(scan, rel)
            if got:
                groups[rel] = [(rel, lg, "xcstrings") for lg in got[1]] or [(rel, "*", "xcstrings")]
            continue
        c = classify_locale(rel)
        if c and c[1]:
            groups.setdefault(c[0], []).append((rel, c[1], c[2]))
    xliff_sources(scan, groups)
    return groups


XLIFF_HEAD = 8192                         # bytes read from the start of an XLIFF file: the root and <file> elements sit there
XLIFF_SRC_RX = re.compile(r"""\b(?:source-language|srcLang)\s*=\s*["']([A-Za-z0-9_-]{2,16})["']""")


def xliff_sources(scan, groups):
    """The unsuffixed XLIFF source beside its translations (Angular: `messages.xlf` and `messages.fr.xlf`): it joins their group
    with the language it declares (`source-language`, XLIFF 2 `srcLang`), else the one its translations declare, else the
    default-resources marker (the language is then named by --source-lang or a code hint)."""
    for rel in scan.files:
        stem, ext = os.path.splitext(rel)
        if ext.lower() not in (".xlf", ".xliff") or TEST_PATH_RX.search(rel) or classify_locale(rel):
            continue
        items = groups.get(stem + "{lang}" + ext.lower())
        if not items:
            continue
        lang = xliff_declared(scan, [rel] + [r for r, _, _ in items]) or "*"
        if lang not in {lg for _, lg, _ in items}:
            items.append((rel, lang, ext.lower()[1:]))


def xliff_declared(scan, rels):
    """The source language the first of these XLIFF files to declare one names, or None."""
    for r in rels:
        m = XLIFF_SRC_RX.search(scan.head(r, XLIFF_HEAD) or "")      # the header only, so a file of any size still declares it
        if m and routes.lang_token(m.group(1)):
            return routes.lang_token(m.group(1))
    return None


# ---- libraries, UI code, code hints -------------------------------------------------------------------------------------

def find_libraries(scan):
    """{scope folder: {library: manifest path}} from package.json dependencies and pubspec.yaml; also the workspace roots."""
    libs, workspaces = {}, []
    for rel in scan.files:
        base = rel.split("/")[-1]
        d = os.path.dirname(rel)
        if TEST_PATH_RX.search(rel):
            continue
        if base == "package.json":
            try:
                obj = json.loads(scan.read(rel, 500000) or "")
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if "workspaces" in obj:
                workspaces.append(rel)
            deps = {}
            for sec in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(obj.get(sec), dict):
                    deps.update(obj[sec])
            for dep in sorted(deps):
                if dep in I18N_PACKAGES or dep.startswith("@lingui/"):
                    libs.setdefault(d, {}).setdefault(I18N_PACKAGES.get(dep, "Lingui"), rel)
        elif base == "pubspec.yaml" and FLUTTER_RX.search(scan.read(rel) or ""):
            libs.setdefault(d, {}).setdefault("Flutter localization", rel)
    return libs, workspaces


def ui_file(rel):
    ext = os.path.splitext(rel)[1].lower()
    return (ext in UI_EXT or (ext == ".xml" and "/layout" in rel)) and not TEST_PATH_RX.search(rel)


def find_code_hints(scan, not_checked):
    """[{name, lang, path}] of source or fallback locale literals in i18n setup code (only files whose path names i18n,
    locale, lang ...), at most CODE_LOCALE_FILE_CAP files."""
    found, n = [], 0
    for rel in scan.files:
        if os.path.splitext(rel)[1].lower() not in CODE_LOCALE_EXT or TEST_PATH_RX.search(rel):
            continue
        if not any(h in rel.lower() for h in CODE_LOCALE_HINTS):
            continue
        n += 1
        if n > CODE_LOCALE_FILE_CAP:
            not_checked.append("code hints for the source language: only the first %d i18n setup files were read" % CODE_LOCALE_FILE_CAP)
            break
        for m in CODE_LOCALE_RX.finditer(scan.read(rel, 100000) or ""):
            tok = routes.lang_token(m.group(2))
            if tok:
                found.append({"name": m.group(1), "lang": tok, "path": rel})
    return found


# ---- the source language and the state -------------------------------------------------------------------------------

def pick_source(scan, items, override, hints):
    """(source key, language, reason) for one catalog group. The key is the language of the source file, or '*' for default
    resources; language is None when nothing names it (reason says why). In order: --source-lang, a code hint, the catalog
    itself (an Xcode String Catalog states its source), a catalog named en or en-*, the largest file. No other file name wins."""
    langs = sorted({lg for _, lg, _ in items})
    named = [l for l in langs if l != "*"]
    declared = items[0][2] == "xcstrings" and xcstrings_langs(scan, items[0][0])
    if items[0][2] in ("xlf", "xliff"):
        declared = (xliff_declared(scan, [r for r, _, _ in items]),)          # the format states its source language
    if override and override in named:
        return override, override, "--source-lang"
    for h in hints:
        if h["lang"] in named:
            return h["lang"], h["lang"], "code %s" % h["name"]
    if declared and declared[0] in named:
        return declared[0], declared[0], "declared in the catalog"
    if "*" in langs:
        lang = override or (hints[0]["lang"] if hints else None)
        if lang:
            return "*", lang, "default resources, language from %s" % ("--source-lang" if override else "code %s" % hints[0]["name"])
        return "*", None, "default resources: the language is not named (pass --source-lang)"
    if "en" in named:
        return "en", "en", "en catalog"
    variants = [l for l in named if l.lower().startswith("en-")]
    if len(variants) == 1:
        return variants[0], variants[0], "en catalog"
    if len(variants) > 1:
        return None, None, "ambiguous: pass --source-lang"
    size = collections.Counter()
    for rel, lg, _ in items:
        size[lg] += scan.size(rel)
    top = size.most_common(2)
    if len(top) > 1 and top[0][1] == top[1][1]:
        return None, None, "ambiguous: pass --source-lang"
    return top[0][0], top[0][0], "largest catalog"


def scope_state(sc, truncated):
    """(state, confidence, evidence words) of one scope: a catalog outranks a library, a library outranks UI code."""
    if any(g["targets"] for g in sc["groups"]):
        state, conf = "translated", "high"
    elif sc["groups"]:
        state, conf = "source-only", "medium"
    elif sc["libraries"]:
        state, conf = "source-only", "low"
    elif sc["ui_files"]:
        state, conf = "not-internationalized", "medium"
    else:
        state, conf = "nothing-to-classify", "low"
    ev = []
    if sc["groups"]:
        ev.append("%d catalog group(s)" % len(sc["groups"]))
    if sc["libraries"]:
        ev.append("i18n library: %s" % ", ".join(sorted(sc["libraries"])))
        if not sc["groups"]:
            ev.append("library, no catalog found")
    if sc["ui_files"]:
        ev.append("UI code: %d file(s)" % sc["ui_files"])
    incomplete = truncated and state in routes.ABSENCE_STATES
    if incomplete:
        conf = "low"
    return state, conf, ev, incomplete


def analyse(root, args):
    """The scan, the scopes and their states: everything check_health.py prints for the state, and what the health check reads."""
    scan = Scan(root, args.max_files)
    not_checked, cannot = [], []
    groups = collect_groups(scan)
    libs, workspaces = find_libraries(scan)
    hints = find_code_hints(scan, not_checked)
    ui = collections.Counter(scan.package_of(os.path.dirname(r)) for r in scan.files if ui_file(r))
    scope_dirs = set(libs) | set(ui)
    for g, items in groups.items():
        scope_dirs.add(scan.package_of(os.path.dirname(items[0][0])))
    scopes = []
    for d in sorted(scope_dirs):
        scope_hints = [h for h in hints if scan.package_of(os.path.dirname(h["path"])) == d]
        sc = {"dir": d, "groups": [], "libraries": dict(libs.get(d, {})), "ui_files": ui.get(d, 0), "strings": 0, "hints": scope_hints}
        for g in sorted(groups):
            items = groups[g]
            if scan.package_of(os.path.dirname(items[0][0])) != d:
                continue
            key, lang, why = pick_source(scan, items, args.source_lang, scope_hints)
            langs = sorted({lg for _, lg, _ in items})
            rec = {"pattern": g, "items": items, "langs": langs, "source_key": key, "source_lang": lang, "reason": why,
                   "source_files": ([r for r, lg, k in items if lg == key and k != "android-override"]
                                                 or [r for r, lg, _ in items if lg == key]), "targets": [lg for lg in langs if lg != key] if len(langs) > 1 else []}
            if key is None:
                rec["targets"] = langs
            sc["groups"].append(rec)
            for rel in rec["source_files"][:1]:
                vals = source_values(scan, rel)
                sc["strings"] += len(vals) if vals else 0
        scopes.append(sc)
    if not scopes:
        scopes.append({"dir": "", "groups": [], "libraries": {}, "ui_files": 0, "strings": 0, "hints": []})
    for i, sc in enumerate(scopes, 1):
        sc["state"], sc["confidence"], sc["evidence"], sc["incomplete"] = scope_state(sc, scan.truncated)
        sc["label"] = scope_label(sc["dir"], i)
        langs = collections.Counter(g["source_lang"] for g in sc["groups"] if g["source_lang"])
        sc["source_lang"] = langs.most_common(1)[0][0] if langs else None
        sc["source_reason"] = next((g["reason"] for g in sc["groups"] if g["source_lang"] == sc["source_lang"]), "") if langs else ""
        sc["languages"] = sorted({lg for g in sc["groups"] for lg in g["langs"] if lg != "*"} |
                                 ({sc["source_lang"]} if sc["source_lang"] else set()))
        for g in sc["groups"]:
            if g["source_lang"] is None:
                cannot.append("the source language of the catalogs in %s: %s" % (
                    routes.show_path(os.path.dirname(g["items"][0][0]) or ".", is_file=False), g["reason"]))
    if scan.truncated:
        not_checked.append("the scan stopped after %d files (--max-files): the states that rest on something not found are "
                           "incomplete evidence" % args.max_files)
    flags = {}
    many = [w for w in WORKSPACE_FILES if w in scan.fileset] + ["package.json workspaces"] * bool(workspaces)
    if len(scopes) > 1 or many:
        flags["multi-scope"] = ["%d scopes" % len(scopes)] + ["workspace: %s" % w for w in many]
    if scan.tool_files:
        flags["translation-tool-config"] = ["%d translation-tool file(s) seen by name" % len(scan.tool_files)]
    return {"scan": scan, "scopes": scopes, "groups": groups, "flags": flags, "not_checked": not_checked, "cannot_tell": cannot,
            "hints": hints}


def scope_label(d, i):
    """`.` for the root, the folder when every part of it may be printed, else `scope N (<dir>/...)`."""
    if not d:
        return "."
    shown = routes.show_path(d, is_file=False)
    return shown if shown == d else "scope %d (%s)" % (i, shown)


# ---- the screening walk behind a printed folder argument ---------------------------------------------------------------

COVER_CAP = 20000
SCRIPT_EXT = {".ts", ".js", ".mjs", ".cjs"}


def coverage(root, rel, cache, cap=None):
    """{complete, clean, code} of the folder `rel`: every entry below it, with none of the scan's skip lists or extension
    filters; a link to a file counts by its supplied and its resolved name, a link to a folder makes the walk incomplete (it is
    not followed here), and so does the cap. A sibling may be given the folder only when it is complete and clean."""
    if rel in cache:
        return cache[rel]
    out = {"complete": True, "clean": True, "code": False}
    n, cap = 0, COVER_CAP if cap is None else cap
    for dp, dns, fns in os.walk(os.path.join(root, rel) if rel else root):
        if any(os.path.islink(os.path.join(dp, d)) for d in dns):
            out["complete"] = False
        for fn in fns:
            n += 1
            full = os.path.join(dp, fn)
            relf = os.path.relpath(full, root).replace(os.sep, "/")
            if routes.tool_file(relf) or routes.tool_file(os.path.realpath(full)):
                out["clean"] = False
            ext = os.path.splitext(fn)[1].lower()
            if (ext in UI_EXT or ext in SCRIPT_EXT) and not TEST_PATH_RX.search(relf):
                out["code"] = True
        if n > cap:
            out["complete"] = False
            break
    cache[rel] = out
    return out


def link_to_tool_file(root, rel):
    full = os.path.join(root, rel)
    return os.path.islink(full) and bool(routes.tool_file(os.path.realpath(full)))


# ---- the repository root above a sub-folder ---------------------------------------------------------------------------

def is_repo_marker(d):
    if os.path.exists(os.path.join(d, ".git")) or any(os.path.exists(os.path.join(d, f)) for f in WORKSPACE_FILES if f != "turbo.json"):
        return True
    pj = os.path.join(d, "package.json")
    if routes.tool_file(os.path.realpath(pj)):
        return False                      # a manifest that resolves to a translation-tool file is never opened
    try:
        with open(pj, "r", encoding="utf-8", errors="replace") as fh:
            obj = json.loads(fh.read(500000))
    except (OSError, ValueError):
        return False
    return isinstance(obj, dict) and "workspaces" in obj


def repo_root_above(path):
    """How many folders above `path` the repository or workspace root is, when `path` itself is neither; else 0."""
    if is_repo_marker(path):
        return 0
    home = os.path.expanduser("~")
    cur, n = os.path.dirname(path), 1
    for _ in range(25):
        if cur == home or cur == os.path.dirname(cur):
            return 0
        if is_repo_marker(cur):
            return n
        cur, n = os.path.dirname(cur), n + 1
    return 0
