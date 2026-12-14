#!/usr/bin/env python3
"""Deterministic lint of translation catalogs against a source catalog.

Checks (finding ids): key-missing, key-extra, value-empty, identical-to-source,
placeholder-missing, placeholder-extra, placeholder-renamed,
placeholder-syntax-changed, placeholder-type-order, placeholder-order-risk,
tag-mismatch, tag-unbalanced, icu-parse-error, icu-missing-other,
plural-category-missing, plural-category-extra, plural-category-optional-missing,
plural-structure-mismatch, plural-pipe-count, plural-lang-unknown, po-nplurals-mismatch,
whitespace-mismatch, unused-key, maybe-dynamic-key, plural-literal-one, html-in-translation,
plural-hand-split-family.

Formats: JSON (flat/nested, i18next plural suffixes, plural objects), ARB, PO/POT,
Android strings.xml, iOS .strings / .stringsdict, YAML (simple subset),
.properties, XLIFF 1.2 / 2.0. Anything else exits 3 ("unsupported").

--profile cldr (default) checks plural forms against current CLDR; --profile localazy against the forms
Localazy itself stores per language (ru uk pl be have no `other`, cs sk lt fr es it pt ca no `many`, he has an
extra `many`, mt no `two`; data: localazy_plural_forms.json). Under cldr a difference that is exactly Localazy's
default is info only, so a correct Localazy export does not exit 1.

Project context (read from the folders above the catalog, never printed): a localazy.json makes `--profile localazy` the
default; a vue-i18n project (package.json, or pipe plurals / `@:` links in the catalog) turns off ICU parsing and
apostrophe checks and stops reading `key_one`/`key_two` as plural suffixes unless localazy.json uses a plural_postfix
feature; custom `pluralRules` in the code silence plural-pipe-count.

Exit codes: 0 clean, 1 findings at or above --fail-on, 2 usage error,
3 unsupported or unreadable format. Standard library only.
"""
import argparse
import bisect
import glob
import html
import json
import os
import plistlib
import re
import sys
sys.dont_write_bytecode = True
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cldr_plurals  # noqa: E402
import tokens  # noqa: E402

SEV_RANK = {"error": 0, "warning": 1, "info": 2}
PLURAL_CATS = ("zero", "one", "two", "few", "many", "other")
KNOWN_LANGS = set(cldr_plurals.LANGS) | set(
    "af am ar az be bg bn bs ca cs cy da de el en es et eu fa fi fil fr ga gl gu he hi hr hu hy "
    "id is it ja ka kk km kn ko ky lo lt lv mk ml mn mr ms my nb ne nl no pa pl ps pt ro ru si "
    "sk sl sq sr sv sw ta te th tr uk ur uz vi zh zu".split())


class Unsupported(Exception):
    pass


class Entry:
    def __init__(self, key, value=None, forms=None, line=None, ordinal=False,
                 translatable=True, fuzzy=False):
        self.key, self.value, self.forms, self.line = key, value, forms, line
        self.ordinal, self.translatable, self.fuzzy = ordinal, translatable, fuzzy
        self.formatted = True               # Android formatted="false" turns printf handling off


class Catalog:
    def __init__(self, path, fmt):
        self.path, self.fmt = path, fmt
        self.entries = OrderedDict()
        self.lang = None
        self.nplurals = None
        self.inline_source = None
        self.multi = None                  # {lang: Catalog} when one file holds several languages
        self.hand_split = []               # suffix families without `_other` in a non-suffix project (see group_suffix_plurals)


# ---------------------------------------------------------------- helpers

def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Unsupported("cannot read %s: %s" % (path, exc))


def guess_lang(path):
    p = path.replace("\\", "/")
    parts = p.split("/")
    m = re.search(r"(?:^|/)values-([a-z]{2,3})(?:-r([A-Z]{2}))?/", p)
    if m:
        return m.group(1) + ("-" + m.group(2) if m.group(2) else "")
    for i in range(len(parts) - 2, -1, -1):
        m = re.match(r"^([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*)\.lproj$", parts[i])
        if m:
            return m.group(1).replace("_", "-")
        if parts[i] == "LC_MESSAGES" and i > 0 and parts[i - 1].split("_")[0].lower() in KNOWN_LANGS:
            return parts[i - 1].replace("_", "-")
    stem = parts[-1].rsplit(".", 1)[0]
    toks = re.split(r"[._-]", stem)
    seps = re.findall(r"[._-]", stem)
    for idx in range(len(toks) - 1, -1, -1):
        # `pt-br.json`, `zh_tw.json`: a lowercase region after - or _ belongs to the language before it
        if (idx > 0 and seps[idx - 1] in "-_" and toks[idx - 1].lower() in KNOWN_LANGS and len(toks[idx - 1]) <= 3
                and re.fullmatch(r"[A-Za-z]{2}|\d{3}", toks[idx])):
            return toks[idx - 1].lower() + "-" + toks[idx].upper()
        if toks[idx].lower() in KNOWN_LANGS and (len(toks[idx]) <= 3):
            code = toks[idx].lower()
            if idx + 1 < len(toks) and re.fullmatch(r"[A-Z]{2}|\d{3}|[A-Z][a-z]{3}", toks[idx + 1]):
                code += "-" + toks[idx + 1]
            return code
    for part in reversed(parts[:-1]):
        if part.lower() in KNOWN_LANGS:
            return part.lower()
        if re.fullmatch(r"[a-z]{2,3}[-_][A-Z]{2}", part) and part[:2] in KNOWN_LANGS:
            return part.replace("_", "-")
    return None


_DEV_ENGLISH = re.compile(r"xx[a-g]")


def dev_english(lang, path):
    """`xxa`..`xxg` are Localazy's synthetic Developer English source languages: plural rules and same-language tests
    follow English. The code itself is only guessed from the file name when no language was detected."""
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    if (lang or "").lower().replace("_", "-") in ("xxa", "xxb", "xxc", "xxd", "xxe", "xxf", "xxg") or (not lang and _DEV_ENGLISH.fullmatch(stem)):
        return "en"
    return lang


def primary(code):
    return code.replace("_", "-").split("-")[0].lower() if code else None


def is_plural_obj(d):
    if not d or not all(isinstance(v, str) for v in d.values()):
        return False
    names = [k[1:] if k.startswith("@") else k for k in d]
    if len(d) == 6 and all(" " not in v and not re.search(r"[{%$<#]", v) for v in d.values()):
        return False                    # a table of category NAMES (`{"one": "One", "few": "Few", ...}`), not a message
    return all(n in PLURAL_CATS for n in names) and ("other" in names or "one" in names)


_SUFFIX = re.compile(r"^(.*?)(_ordinal)?_(zero|one|two|few|many|other)$")


_STRICT_CATS = ("zero", "few", "many", "other")


def group_suffix_plurals(flat, allow_single=False, strict=False, hand=None):
    """flat: OrderedDict key -> Entry(value). Merge i18next-style _one/_other keys.

    strict: the project does not use suffix plurals (vue-i18n, no plural_postfix feature), so `part_one`/`part_two`
    are ordinary keys; a group only counts when it has an `_other` sibling. `label_one`/`label_many` without `_other`
    is a family somebody split by hand: it is collected in `hand` (one info finding, not a plural-category error)."""
    groups = OrderedDict()
    for key, e in flat.items():
        m = _SUFFIX.match(key)
        if m and e.value is not None and e.forms is None:
            groups.setdefault((m.group(1), bool(m.group(2))), []).append((m.group(3), e))
    accepted = {g: v for g, v in groups.items() if len(v) >= 2 or (allow_single and v[0][0] == "other")}
    if strict:
        keep = {g: v for g, v in accepted.items() if any(c == "other" for c, _ in v)}
        if hand is not None:                        # `label_one` + `label_many` and no `_other`: one family written by hand
            for g, v in accepted.items():
                if g not in keep and any(c in _STRICT_CATS for c, _ in v):
                    hand.append({"base": g[0], "forms": [c for c, _ in v], "line": v[0][1].line})
        accepted = keep
    out, done = OrderedDict(), set()
    for key, e in flat.items():
        m = _SUFFIX.match(key)
        g = (m.group(1), bool(m.group(2))) if m else None
        if g in accepted and e.forms is None:
            if g in done:
                continue
            done.add(g)
            base = g[0] + ("_ordinal" if g[1] else "")
            gkey = base if base not in flat else base + "_*"
            forms = OrderedDict((c, x.value) for c, x in accepted[g])
            out[gkey] = Entry(gkey, forms=forms, line=e.line, ordinal=g[1])
        else:
            out[key] = e
    return out


# ---------------------------------------------------------------- loaders

_JSON_TOK = re.compile(r'"(?:[^"\\\n]|\\.)*"|[{}\[\]:,]')


class LineIndex:
    """Line of every JSON key path, from one pass over the text (a search per key is quadratic on big files and picks
    the wrong line when a leaf name repeats)."""

    def __init__(self, text):
        self.at = {}
        stack, pending, line, last = [], None, 1, 0
        toks = list(_JSON_TOK.finditer(text))
        for i, m in enumerate(toks):
            t = m.group(0)
            if t[0] == '"':
                nxt = toks[i + 1].group(0) if i + 1 < len(toks) else ""
                if nxt == ":" and (not stack or stack[-1][0] == "o"):
                    line += text.count("\n", last, m.start())
                    last = m.start()
                    pending = t[1:-1]
                    self.at.setdefault(tuple(k for _, k in stack if k is not None) + (pending,), line)
            elif t in "{[":
                stack.append(("o" if t == "{" else "a", pending))
                pending = None
            elif t in "}]":
                if stack:
                    stack.pop()
                pending = None
        # stack entries hold the key that opened each container

    def locate(self, path):
        path = tuple(str(p) for p in path)
        while path:
            hit = self.at.get(path)
            if hit is not None:
                return hit
            path = path[:-1]
        return None


def locate(index, path):
    return index.locate(path)


def load_json(path, fmt="json"):
    text = read_text(path)
    try:
        obj = json.loads(text, object_pairs_hook=OrderedDict)
    except ValueError as exc:
        raise Unsupported("%s: invalid JSON (%s)" % (path, exc))
    if not isinstance(obj, dict):
        raise Unsupported("%s: top level is not an object" % path)
    lines = LineIndex(text)
    cat = Catalog(path, fmt)
    if fmt == "arb" and isinstance(obj.get("@@locale"), str):
        cat.lang = obj["@@locale"].replace("_", "-")

    def build(root, base, c):
        flat = OrderedDict()

        def walk(o, prefix):
            for k, v in o.items():
                if k.startswith("@@localazy:") or k.startswith("@meta:") or (fmt == "arb" and k.startswith("@")):
                    continue
                p = prefix + (k,)
                key = ".".join(p)
                lp = base + p
                if isinstance(v, dict):
                    if is_plural_obj(v):
                        forms = OrderedDict(((x[1:] if x.startswith("@") else x), t) for x, t in v.items())
                        flat[key] = Entry(key, forms=forms, line=locate(lines, lp))
                    else:
                        walk(v, p)
                elif isinstance(v, str):
                    flat[key] = Entry(key, value=v, line=locate(lines, lp))
                elif isinstance(v, list):
                    for idx, item in enumerate(v):
                        if isinstance(item, str):
                            flat["%s[%d]" % (key, idx)] = Entry("%s[%d]" % (key, idx), value=item,
                                                                line=locate(lines, lp))
        walk(root, ())
        c.entries = flat
        return c

    if fmt == "json":
        # Angular $localize runtime JSON: {"locale": "fr", "translations": {id: text}}
        if (isinstance(obj.get("locale"), str) and isinstance(obj.get("translations"), dict)
                and set(obj) <= {"locale", "translations"}):
            cat.lang = obj["locale"].replace("_", "-")
            return build(obj["translations"], ("translations",), cat)
        # one file holding whole languages ({"en": {...}, "de": {...}}: i18n-js export, Rails-style): one catalog per language
        tops = list(obj)
        if tops and all(isinstance(obj[k], dict) and _lang_key(k) for k in tops):
            if len(tops) == 1:
                cat.lang = tops[0].replace("_", "-")
                return build(obj[tops[0]], (tops[0],), cat)
            cat.multi = OrderedDict()
            for k in tops:
                sub = Catalog("%s#%s" % (path, k), fmt)
                sub.lang = k.replace("_", "-")
                cat.multi[sub.lang] = build(obj[k], (k,), sub)
            return cat
    return build(obj, (), cat)


def _lang_key(k):
    m = re.fullmatch(r"([A-Za-z]{2,3})(?:[-_]([A-Za-z]{2}|\d{3}|[A-Z][a-z]{3}))?", k)
    return bool(m) and m.group(1).lower() in KNOWN_LANGS


def _po_unquote(s):
    return re.sub(r'\\(n|t|"|\\)', lambda m: {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}[m.group(1)], s)


def load_po(path, role="target"):
    text = read_text(path)
    cat = Catalog(path, "po")
    cur = None
    field = None
    entries = []

    def flush():
        nonlocal cur
        if cur is not None and (cur.get("msgid") is not None):
            entries.append(cur)
        cur = None

    for no, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if line.startswith("#,"):
            if cur is None:
                cur = {"line": no}
            cur["fuzzy"] = "fuzzy" in line
            continue
        if line.startswith("#") or line.startswith("#~"):
            if cur is not None and cur.get("msgid") is not None:
                flush()
            continue
        if not line:
            flush()
            continue
        m = re.match(r"^(msgctxt|msgid_plural|msgid|msgstr(?:\[(\d+)\])?)\s+\"(.*)\"$", line)
        if m:
            name = m.group(1)
            if name == "msgctxt" or (name == "msgid" and cur is not None and cur.get("msgid") is not None):
                if name == "msgid" or cur is not None and cur.get("msgid") is not None:
                    flush()
            if cur is None:
                cur = {"line": no}
            cur.setdefault("line", no)
            if name.startswith("msgstr"):
                idx = int(m.group(2)) if m.group(2) is not None else None
                field = ("msgstr", idx)
                cur.setdefault("msgstr", {})[idx] = _po_unquote(m.group(3))
            else:
                field = name
                if name == "msgid":
                    cur["line"] = no
                cur[name] = _po_unquote(m.group(3))
            continue
        m = re.match(r'^"(.*)"$', line)
        if m and cur is not None and field:
            if isinstance(field, tuple):
                cur["msgstr"][field[1]] += _po_unquote(m.group(1))
            else:
                cur[field] += _po_unquote(m.group(1))
    flush()
    for e in entries:
        if e["msgid"] == "" and "msgctxt" not in e:
            header = e.get("msgstr", {}).get(None, "")
            m = re.search(r"Language:\s*([A-Za-z_\-]+)", header)
            if m:
                cat.lang = m.group(1).replace("_", "-")
            m = re.search(r"nplurals\s*=\s*(\d+)", header)
            if m:
                cat.nplurals = int(m.group(1))
            continue
        key = e["msgid"] if "msgctxt" not in e else "%s|%s" % (e["msgctxt"], e["msgid"])
        ms = e.get("msgstr", {})
        if "msgid_plural" in e:
            if role == "source":
                forms = OrderedDict([("one", e["msgid"]), ("other", e["msgid_plural"])])
            else:
                forms = OrderedDict((str(i), ms[i]) for i in sorted(k for k in ms if k is not None))
            cat.entries[key] = Entry(key, forms=forms, line=e["line"], fuzzy=e.get("fuzzy", False))
        else:
            val = e["msgid"] if role == "source" else ms.get(None, "")
            cat.entries[key] = Entry(key, value=val, line=e["line"], fuzzy=e.get("fuzzy", False))
    return cat


def _strip_xml_comments(text):
    return re.sub(r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)


def _android_unescape(s):
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", s, flags=re.S)
    s = html.unescape(s)
    return re.sub(r"\\(['\"@?])", r"\1", s).replace("\\n", "\n")


def load_android(path):
    raw = read_text(path)
    text = _strip_xml_comments(raw)
    cat = Catalog(path, "android")
    cat.lang = guess_lang(path)
    ln = lambda pos: text.count("\n", 0, pos) + 1  # noqa: E731
    pos_items = []
    for m in re.finditer(r"<string\s+([^>]*?)>(.*?)</string>", text, re.S):
        attrs = dict(re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', m.group(1)))
        if "name" in attrs:
            pos_items.append((m.start(), attrs["name"], ("s", _android_unescape(m.group(2)), attrs)))
    for m in re.finditer(r"<plurals\s+([^>]*?)>(.*?)</plurals>", text, re.S):
        attrs = dict(re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', m.group(1)))
        forms = OrderedDict()
        for im in re.finditer(r'<item\s+quantity\s*=\s*"(\w+)"\s*>(.*?)</item>', m.group(2), re.S):
            forms[im.group(1)] = _android_unescape(im.group(2))
        if "name" in attrs:
            pos_items.append((m.start(), attrs["name"], ("p", forms, attrs)))
    for m in re.finditer(r"<string-array\s+([^>]*?)>(.*?)</string-array>", text, re.S):
        attrs = dict(re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', m.group(1)))
        for idx, im in enumerate(re.finditer(r"<item\s*>(.*?)</item>", m.group(2), re.S)):
            pos_items.append((m.start(), "%s[%d]" % (attrs.get("name"), idx),
                              ("s", _android_unescape(im.group(1)), attrs)))
    for pos, name, (kind, val, attrs) in sorted(pos_items, key=lambda x: x[0]):
        tr = attrs.get("translatable", "true") != "false"
        if kind == "s":
            cat.entries[name] = Entry(name, value=val, line=ln(pos), translatable=tr)
        else:
            cat.entries[name] = Entry(name, forms=val, line=ln(pos), translatable=tr)
        cat.entries[name].formatted = attrs.get("formatted", "true") != "false"
    return cat


def load_strings(path):
    raw = read_text(path)
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), raw, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    cat = Catalog(path, "strings")
    cat.lang = guess_lang(path)
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', text):
        un = lambda s: re.sub(r'\\(n|t|"|\\)', lambda x: {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}[x.group(1)], s)  # noqa: E731
        key = un(m.group(1))
        cat.entries[key] = Entry(key, value=un(m.group(2)), line=text.count("\n", 0, m.start()) + 1)
    return cat


def load_stringsdict(path):
    try:
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except Exception as exc:   # plistlib raises many types
        raise Unsupported("%s: cannot parse plist (%s)" % (path, exc))
    cat = Catalog(path, "stringsdict")
    cat.lang = guess_lang(path)
    for key, d in data.items():
        if not isinstance(d, dict):
            continue
        forms = None
        for vk, vv in d.items():
            if isinstance(vv, dict) and vv.get("NSStringFormatSpecTypeKey") == "NSStringPluralRuleType":
                forms = OrderedDict((c, vv[c]) for c in PLURAL_CATS if isinstance(vv.get(c), str))
                break
        if forms:
            cat.entries[key] = Entry(key, forms=forms)
        elif isinstance(d.get("NSStringLocalizedFormatKey"), str):
            cat.entries[key] = Entry(key, value=d["NSStringLocalizedFormatKey"])
    return cat


def _yaml_scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return re.sub(r'\\(["\\nt])', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), v[1:-1])
    if len(v) >= 2 and v[0] == "'" and v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return re.sub(r"\s+#.*$", "", v)


def _split_flow(body):
    parts, depth, cur, q = [], 0, "", None
    for ch in body:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch in "[{":
            depth += 1
            cur += ch
        elif ch in "]}":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _yaml_flow(v):
    """One-line flow mapping `{a: x, b: y}` or flow list `[x, y]`; None when `v` is not one (a value that merely
    starts with a brace, such as `{{count}} items`, stays a scalar)."""
    if len(v) < 2 or not ((v[0] == "{" and v[-1] == "}") or (v[0] == "[" and v[-1] == "]")):
        return None
    if v.startswith("{{"):
        return None
    parts = _split_flow(v[1:-1])
    if v[0] == "[":
        return [_yaml_scalar(x) for x in parts]
    out = OrderedDict()
    for x in parts:
        m = re.match(r"^\s*(\"[^\"]*\"|'[^']*'|[^:\s][^:]*?)\s*:\s+(.*)$", x)
        if not m:
            return None
        out[_yaml_scalar(m.group(1))] = _yaml_flow(m.group(2).strip()) if _yaml_flow(m.group(2).strip()) is not None else _yaml_scalar(m.group(2))
    return out


def load_yaml(path):
    text = read_text(path)
    lines = text.split("\n")
    root = OrderedDict()
    stack = [(-1, root, None, None)]       # indent, container, parent, key
    linemap = {}
    i = 0
    prev = None                            # [container, key, indent, raw value, path] of the last plain scalar
    keyre = re.compile(r"""^("[^"]*"|'[^']*'|[^\s:#'"\-][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")

    def pathof():
        return tuple(k for (_, _, _, k) in stack[1:] if k is not None)

    while i < len(lines):
        raw = lines[i]
        i += 1
        st = raw.strip()
        if not st or st.startswith("#") or st == "---":
            continue
        if st == "...":                      # explicit end of the YAML document
            break
        if re.search(r"(^|\s)[&*][A-Za-z]|^<<:", st):
            raise Unsupported("%s:%d: YAML anchors/aliases are not supported" % (path, i))
        indent = len(raw) - len(raw.lstrip(" "))
        if prev is not None and indent > prev[2]:
            # continuation of a multi-line plain or quoted scalar: lines fold into one space-separated value
            prev[3] = prev[3] + " " + st
            prev[0][prev[1]] = _yaml_scalar(prev[3])
            linemap[prev[4]] = i
            continue
        prev = None
        if st.startswith("- "):
            item = st[2:].strip()
            if re.match(r"^[\w\"'.-]+\s*:\s", item):
                raise Unsupported("%s:%d: YAML list of mappings is not supported" % (path, i))
            while len(stack) > 1 and stack[-1][0] > indent:
                stack.pop()
            ind, cont, parent, key = stack[-1]
            if isinstance(cont, OrderedDict) and not cont and parent is not None:
                cont = []
                parent[key] = cont
                stack[-1] = (ind, cont, parent, key)
            if not isinstance(cont, list):
                raise Unsupported("%s:%d: unexpected list item" % (path, i))
            cont.append(_yaml_scalar(item))
            linemap[pathof() + ("[%d]" % (len(cont) - 1),)] = i
            continue
        m = keyre.match(st)
        if not m:
            raise Unsupported("%s:%d: cannot parse YAML line" % (path, i))
        key = _yaml_scalar(m.group(1))
        val = m.group(2)
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        cont = stack[-1][1]
        if not isinstance(cont, OrderedDict):
            raise Unsupported("%s:%d: mixed list/mapping" % (path, i))
        if val is None or val.strip() == "" or val.strip().startswith("#"):
            child = OrderedDict()
            cont[key] = child
            stack.append((indent, child, cont, key))
            linemap[pathof()] = i
        elif val.strip()[0] in "|>":
            fold = val.strip()[0] == ">"
            block = []
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(" ")) > indent):
                block.append(lines[i].strip())
                i += 1
            cont[key] = (" " if fold else "\n").join(block).strip("\n")
            linemap[pathof() + (key,)] = i
        elif _yaml_flow(val.strip()) is not None:
            cont[key] = _yaml_flow(val.strip())
            fl = cont[key]
            base_p = pathof() + (key,)
            linemap[base_p] = i
            if isinstance(fl, OrderedDict):
                for fk in fl:
                    linemap[base_p + (fk,)] = i
            else:
                for fi in range(len(fl)):
                    linemap[base_p + ("[%d]" % fi,)] = i
        else:
            cont[key] = _yaml_scalar(val)
            linemap[pathof() + (key,)] = i
            prev = [cont, key, indent, val.strip(), pathof() + (key,)]
    cat = Catalog(path, "yaml")
    cat.lang = guess_lang(path)
    if len(root) == 1:
        only = next(iter(root))
        if primary(only) in KNOWN_LANGS and isinstance(root[only], OrderedDict):
            cat.lang = only.replace("_", "-")
            root = root[only]
            linemap = {k[1:]: v for k, v in linemap.items() if k and k[0] == only}
    flat = OrderedDict()

    def walk(o, prefix):
        for k, v in o.items():
            p = prefix + (k,)
            key = ".".join(p)
            if isinstance(v, OrderedDict):
                if is_plural_obj(v):
                    flat[key] = Entry(key, forms=OrderedDict(v), line=linemap.get(p))
                else:
                    walk(v, p)
            elif isinstance(v, list):
                for idx, item in enumerate(v):
                    flat["%s[%d]" % (key, idx)] = Entry("%s[%d]" % (key, idx), value=item,
                                                        line=linemap.get(p + ("[%d]" % idx,)))
            else:
                flat[key] = Entry(key, value=v, line=linemap.get(p))
    walk(root, ())
    cat.entries = flat
    return cat


def load_properties(path):
    text = read_text(path)
    cat = Catalog(path, "properties")
    cat.lang = guess_lang(path)
    lines = text.split("\n")
    i = 0
    flat = OrderedDict()
    while i < len(lines):
        start = i + 1
        line = lines[i].lstrip()
        i += 1
        if not line or line[0] in "#!":
            continue
        while line.endswith("\\") and not line.endswith("\\\\") and i < len(lines):
            line = line[:-1] + lines[i].lstrip()
            i += 1
        m = re.match(r"^((?:\\.|[^=:\s\\])+)\s*[=:\s]\s*(.*)$", line)
        if not m:
            continue
        un = lambda s: re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda x: chr(int(x.group(1)[1:], 16)) if x.group(1)[0] == "u" and len(x.group(1)) == 5 else {"n": "\n", "t": "\t"}.get(x.group(1), x.group(1)), s)  # noqa: E731
        key = un(m.group(1))
        flat[key] = Entry(key, value=un(m.group(2).rstrip("\r")), line=start)
    cat.entries = flat
    return cat


def _inner(el):
    return (el.text or "") + "".join(ET.tostring(c, encoding="unicode") for c in el)


def load_xliff(path):
    raw = read_text(path)
    try:
        root = ET.fromstring(raw.encode("utf-8"))
    except ET.ParseError as exc:
        raise Unsupported("%s: invalid XML (%s)" % (path, exc))
    cat = Catalog(path, "xliff")
    src = Catalog(path, "xliff")
    cat.inline_source = src

    def local(tag):
        return tag.rsplit("}", 1)[-1]

    def line_of(uid):
        m = re.search(r'\bid\s*=\s*["\']%s["\']' % re.escape(uid), raw)
        return raw.count("\n", 0, m.start()) + 1 if m else None

    if root.get("version", "").startswith("2"):
        cat.lang = (root.get("trgLang") or "").replace("_", "-") or None
        src.lang = (root.get("srcLang") or "").replace("_", "-") or None
        for unit in root.iter():
            if local(unit.tag) == "unit" and unit.get("id"):
                s = t = None
                for sub in unit.iter():
                    if local(sub.tag) == "source" and s is None:
                        s = _inner(sub)
                    elif local(sub.tag) == "target" and t is None:
                        t = _inner(sub)
                uid = unit.get("id")
                src.entries[uid] = Entry(uid, value=s or "", line=line_of(uid))
                cat.entries[uid] = Entry(uid, value=t or "", line=line_of(uid))
    else:
        for f in root:
            if local(f.tag) != "file":
                continue
            cat.lang = cat.lang or (f.get("target-language") or "").replace("_", "-") or None
            src.lang = src.lang or (f.get("source-language") or "").replace("_", "-") or None
            for tu in f.iter():
                if local(tu.tag) == "trans-unit" and tu.get("id"):
                    s = t = None
                    for sub in tu:
                        if local(sub.tag) == "source":
                            s = _inner(sub)
                        elif local(sub.tag) == "target":
                            t = _inner(sub)
                    uid = tu.get("id")
                    src.entries[uid] = Entry(uid, value=s or "", line=line_of(uid))
                    cat.entries[uid] = Entry(uid, value=t or "", line=line_of(uid))
    return cat


def _demote_lone_other(cat):
    """`educational: {other: "..."}` is a nested key, not a plural, unless the language only has `other`
    (ja, zh, ...): a lone `other` object becomes the flat key `educational.other` for every other language."""
    if cat.fmt not in ("json", "yaml") or primary(cat.lang or "") in cldr_plurals.OTHER_ONLY:
        return
    out = OrderedDict()
    for k, e in cat.entries.items():
        if e.forms is not None and list(e.forms) == ["other"] and not e.ordinal:
            out[k + ".other"] = Entry(k + ".other", value=e.forms["other"], line=e.line)
        else:
            out[k] = e
    cat.entries = out


def load_catalog(path, role="target", plural_suffix="on"):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        cat = load_json(path)
        cat.lang = cat.lang or (None if cat.multi else guess_lang(path))
    elif ext == ".arb":
        cat = load_json(path, "arb")
        cat.lang = cat.lang or guess_lang(path)
    elif ext in (".po", ".pot"):
        cat = load_po(path, role)
        cat.lang = cat.lang or guess_lang(path)
    elif ext == ".xml":
        head = read_text(path)[:4000]
        if "<resources" not in head:
            raise Unsupported("%s: XML file is not an Android <resources> file" % path)
        cat = load_android(path)
    elif ext == ".strings":
        cat = load_strings(path)
    elif ext == ".stringsdict":
        cat = load_stringsdict(path)
    elif ext in (".yml", ".yaml"):
        cat = load_yaml(path)
    elif ext == ".properties":
        cat = load_properties(path)
    elif ext in (".xlf", ".xliff"):
        cat = load_xliff(path)
        if role == "source":
            cat = cat.inline_source
    else:
        raise Unsupported("%s: unsupported format %r (supported: json, arb, po/pot, android xml, "
                          ".strings, .stringsdict, yaml, properties, xlf/xliff)" % (path, ext or "(none)"))
    for c in (list(cat.multi.values()) if cat.multi else [cat]):
        _demote_lone_other(c)
    if plural_suffix == "off":
        return cat
    strict = plural_suffix == "strict"
    if cat.multi:
        for sub in cat.multi.values():
            sub.entries = group_suffix_plurals(sub.entries, allow_single=primary(sub.lang) in cldr_plurals.OTHER_ONLY, strict=strict,
                                               hand=sub.hand_split)
    elif cat.fmt in ("json", "yaml", "properties"):
        cat.entries = group_suffix_plurals(cat.entries, allow_single=primary(cat.lang) in cldr_plurals.OTHER_ONLY, strict=strict,
                                           hand=cat.hand_split)
    return cat


# ---------------------------------------------------------------- project context

def _walk_up(start, limit=9):
    """Directories from `start` up to the repository root (a .git entry), the home directory or `limit` levels."""
    d = os.path.abspath(start if os.path.isdir(start) else os.path.dirname(start))
    home = os.path.expanduser("~")
    for _ in range(limit):
        yield d
        if os.path.exists(os.path.join(d, ".git")) or d == home:
            return
        parent = os.path.dirname(d)
        if parent == d:
            return
        d = parent


def _read_json_lenient(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.loads(fh.read())
    except (OSError, ValueError):
        return None


_VUE_PKGS = ("vue-i18n", "@intlify/", "@nuxtjs/i18n", "nuxt-i18n", "vue-i18n-composable")
# Translation-tool config files, by name (the table of i18n-start): with --no-config none of them is ever opened
TOOL_FILES = (".phrase.yml", ".tx/config", ".weblate", ".weblate.ini", "crowdin.yaml", "crowdin.yml", "localazy.json",
              "localazy.keys.json", "weblate.ini")


def is_tool_file(path):
    """The supplied or the resolved name (a link) is in TOOL_FILES (`.tx/config`: the last two parts), in any letter case."""
    for full in (os.path.abspath(path), os.path.realpath(path)):
        parts = full.replace(os.sep, "/").lower().split("/")
        if parts[-1] in TOOL_FILES or "/".join(parts[-2:]) in TOOL_FILES:
            return True
    return False


class Context:
    """What the folders around the catalog say about the project (localazy.json, package.json). Reads only
    `upload.features` from localazy.json: the keys inside it are never read or printed."""

    def __init__(self, start, config=None, no_config=False):
        self.start = start
        self.localazy_json = config if config and os.path.isfile(config) else None
        self.features = []
        self.library = None
        self.library_reason = None
        self.plural_rules_file = None
        self.root = None
        self.pkg_dir = None
        for d in _walk_up(start):
            if self.root is None and any(os.path.exists(os.path.join(d, m)) for m in ("pnpm-workspace.yaml", "lerna.json", "nx.json", ".git")):
                self.root = d
            if self.localazy_json is None and not no_config and os.path.isfile(os.path.join(d, "localazy.json")):
                self.localazy_json = os.path.join(d, "localazy.json")
            if self.pkg_dir is None and os.path.isfile(os.path.join(d, "package.json")):
                self.pkg_dir = d
            if self.library is None and os.path.isfile(os.path.join(d, "package.json")) and not (no_config and is_tool_file(
                    os.path.join(d, "package.json"))):
                pkg = _read_json_lenient(os.path.join(d, "package.json"))
                if isinstance(pkg, dict):
                    deps = {}
                    for k in ("dependencies", "devDependencies", "peerDependencies"):
                        if isinstance(pkg.get(k), dict):
                            deps.update(pkg[k])
                    hit = next((n for n in deps if n.startswith(_VUE_PKGS) or n in _VUE_PKGS), None)
                    if hit:
                        self.library, self.library_reason = "vue-i18n", "package.json depends on %s" % hit
                    elif any(n in deps for n in ("i18next", "react-i18next", "next-i18next")):
                        self.library, self.library_reason = "i18next", "package.json depends on i18next"
        if self.root is None:
            self.root = os.path.abspath(start if os.path.isdir(start) else os.path.dirname(start))
        if self.localazy_json:
            cfg = _read_json_lenient(self.localazy_json)
            up = cfg.get("upload") if isinstance(cfg, dict) and isinstance(cfg.get("upload"), dict) else {}
            feats = list(up.get("features") or []) if isinstance(up.get("features"), list) else []
            for f in up.get("files") or []:
                if isinstance(f, dict) and isinstance(f.get("features"), list):
                    feats += f["features"]
            self.features = sorted({x for x in feats if isinstance(x, str)})
            if "plural_pipeline" in self.features and self.library != "vue-i18n":
                self.library, self.library_reason = "vue-i18n", "localazy.json upload feature plural_pipeline (vue-i18n pipe plurals)"

    def sniff_vue(self, src):
        """No package.json verdict: pipe plurals with a count placeholder or `@:` links mean vue-i18n."""
        if self.library:
            return
        pipes = links = 0
        for e in src.entries.values():
            v = e.value or ""
            if "|" in v and PIPE_COUNT_RX.search(v):
                pipes += 1
            if re.search(r"@[.:]", v) and re.search(r"@(?:\.\w+)?:[\w.{]", v):
                links += 1
        if pipes >= 3 or links >= 1:
            self.library, self.library_reason = "vue-i18n", "catalog uses pipe plurals (%d) or @: links (%d)" % (pipes, links)

    @property
    def postfix_feature(self):
        return any(f.startswith("plural_postfix") or f == "plural_i18next" for f in self.features)

    def plural_suffix_mode(self, flag="auto"):
        if flag in ("on", "off"):
            return flag
        if self.postfix_feature:
            return "on"
        if self.library == "vue-i18n" or any(f.startswith("plural_") for f in self.features):
            return "strict"
        if self.localazy_json:                       # Localazy reads `key_one` as a plain key without a plural_postfix feature
            return "strict"
        return "on"

    def find_plural_rules(self):
        """First source file that defines custom plural rules (vue-i18n `pluralRules`): looked for in the package that
        holds the catalog, then in the rest of the monorepo."""
        if self.plural_rules_file is not None:
            return self.plural_rules_file or None
        found = ""
        for base in [b for b in dict.fromkeys([self.pkg_dir, self.root]) if b]:
            budget = 40000
            for dp, dirs, files in os.walk(base):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
                for f in sorted(files):
                    if not f.endswith((".ts", ".js", ".mjs", ".vue", ".mts")) or f.endswith(".d.ts") or is_tool_file(os.path.join(dp, f)):
                        continue
                    budget -= 1
                    if budget <= 0:
                        break
                    try:
                        with open(os.path.join(dp, f), encoding="utf-8", errors="ignore") as fh:
                            if re.search(r"\bpluralRules\b|\bpluralizationRules\b", fh.read(200000)):
                                found = os.path.join(dp, f)
                                break
                    except OSError:
                        pass
                if found or budget <= 0:
                    break
            if found:
                break
        self.plural_rules_file = found
        return found or None


# ---------------------------------------------------------------- checks

class Report:
    def __init__(self, ignore, profile="cldr", vue=False, ctx=None):
        self.items = []
        self._seen = set()
        self.ignore = set(ignore)
        self.profile = profile
        self.vue = vue                  # vue-i18n: no ICU quoting, no ICU structure checks
        self.ctx = ctx
        self.leaks = []                 # translation-tool `<x id=...>` markers found in values
        self.html = []                  # HTML a translator added in place of a source `{slot}`
        self.hand_split = []            # `label_one`/`label_many` families written by hand (not plural groups)
        self.notes = []
        self.dyn_sites = None           # runtime-built key sites found by --unused: {"prefix": n, "variable": n}

    def add(self, fid, sev, cat, entry, message, lang=None, **extra):
        if fid in self.ignore:
            return
        if fid == "icu-parse-error" and self.profile == "localazy" and "unterminated quote" in message:
            sev = "warning" if sev == "error" else sev
            message += (" [Localazy itself never applies ICU quoting and stores the apostrophe literally; this is about "
                        "your runtime ICU library]")
        if self.vue:
            message = message.replace("\u2019", "'")      # parse_msg() swaps apostrophes so they never open an ICU quote
        f = {"id": fid, "severity": sev, "file": cat.path, "line": entry.line if entry else None,
             "key": entry.key if entry else None, "lang": lang or cat.lang, "message": message}
        f.update({k: v for k, v in extra.items() if v is not None})
        sig = (fid, cat.path, f["key"], message)
        if sig in self._seen:                      # same plural argument used twice in one message
            return
        self._seen.add(sig)
        self.items.append(f)


_PF_NORM = {"i": "d", "@": "s", "u": "d"}


_RX_QUANT = re.compile(r"(?<=[\\\w\]\)\.\*\+])\{\d+(?:,\d*)?\}")


def _braces(text):
    """True when `text` has braces that could be placeholders. Regex quantifiers (`\\d{1,5}`, `[a-z]{2}`) in a
    string that holds a regular expression are not."""
    return "{" in _RX_QUANT.sub("", text) or "}" in _RX_QUANT.sub("", text)


def _printf_parts(keys):
    named, numbered, unnamed = [], [], []
    for k in keys:
        if not k.startswith("printf:"):
            named.append(k)
            continue
        spec = k[7:]
        m = re.match(r"%(?:(\d+)\$)?.*?([diouxXeEfFgGaAcspn@])$", spec)
        conv = _PF_NORM.get(m.group(2), m.group(2)) if m else "?"
        if m and m.group(1):
            numbered.append("%%%s$%s" % (m.group(1), conv))
        else:
            unnamed.append(conv)
    return named, numbered, unnamed


_SHOW = {"ruby": "%%{%s}", "pyfmt": "%%(%s)s", "dollar": "${%s}", "ios_plural": "%%#@%s@", "percent": "%%%s%%",
         "chrome": "$%s$", "dollarvar": "$%s", "atat": "@@%s@@", "colon": ":%s", "mustache": "{{%s}}"}


def _pretty_key(k):
    """Placeholder key -> the way it is written in the file (names only for ICU arguments)."""
    kind, _, name = k.partition(":")
    if kind == "printf":
        return name
    if kind in ("nest", "ejs"):
        return name
    return _SHOW[kind] % name if kind in _SHOW else name


_PRINTF_SPEC = re.compile(r"%(?:\d+\$)?[-#+ 0,(]*\d*(?:\.\d+)?(?:[tT][a-zA-Z]|[a-zA-Z@])")


def _bare_percent(text):
    t = _PRINTF_SPEC.sub("", text.replace("%%", ""))
    return "%" in t


_PRINTF_STRICT = re.compile(r"%(?:\d+\$)?[-#+0,(]*\d*(?:\.\d+)?[sdfxXeEgGcboiu@]")


def _has_printf(text):
    """Strict: a space flag is ignored so that prose like '50% off' does not count as a placeholder."""
    return bool(_PRINTF_STRICT.search(text.replace("%%", "")))


_PARSE_CACHE = {}


def parse_msg(rep, text):
    """tokens.parse; under vue-i18n an apostrophe is just an apostrophe (`l'{count}`), not an ICU quote."""
    key = (rep.vue, text)
    hit = _PARSE_CACHE.get(key)
    if hit is None:                      # the source text is parsed once per language otherwise
        if len(_PARSE_CACHE) > 200000:
            _PARSE_CACHE.clear()
        hit = _PARSE_CACHE[key] = tokens.parse(text.replace("'", "\u2019") if rep.vue else text)
    return hit


_X_ID = re.compile(r"<x\s+id=[^>]*>")


def compare_placeholders(rep, tcat, entry, lang, src_text, tgt_text, label=""):
    sp, tp = parse_msg(rep, src_text), parse_msg(rep, tgt_text)
    sn, snum, suna = _printf_parts(tokens.placeholder_keys(sp))
    tn, tnum, tuna = _printf_parts(tokens.placeholder_keys(tp))
    # a lone `%s` and `%1$s` are the same argument: compare unnamed against numbered by position
    if suna and not snum and tnum and not tuna:
        snum, suna = ["%%%d$%s" % (i + 1, c) for i, c in enumerate(suna)], []
    elif tuna and not tnum and snum and not suna:
        tnum, tuna = ["%%%d$%s" % (i + 1, c) for i, c in enumerate(tuna)], []
    lab = (" in form '%s'" % label) if label else ""
    miss = sorted((set(sn) | set("printf:" + x for x in snum)) - (set(tn) | set("printf:" + x for x in tnum)))
    extra = sorted((set(tn) | set("printf:" + x for x in tnum)) - (set(sn) | set("printf:" + x for x in snum)))
    # same name, different syntax family
    pairs = []
    for a in list(miss):
        for b in list(extra):
            if a.split(":", 1)[1] == b.split(":", 1)[1] and a.split(":", 1)[0] != b.split(":", 1)[0]:
                pairs.append((a, b))
                miss.remove(a)
                extra.remove(b)
                break
    for a, b in pairs:
        rep.add("placeholder-syntax-changed", "error", tcat, entry,
                "placeholder syntax changed%s: %s became %s" % (lab, _pretty_key(a), _pretty_key(b)),
                lang, source=src_text, target=tgt_text)
    pretty = lambda ks: [_pretty_key(k) for k in ks]  # noqa: E731
    if miss and extra:
        case_only = sorted(x.lower() for x in pretty(miss)) == sorted(x.lower() for x in pretty(extra))
        rep.add("placeholder-renamed", "error", tcat, entry,
                "placeholder names differ%s: source has %s, target has %s%s" % (
                    lab, pretty(miss), pretty(extra),
                    " (only the letter case differs: in Laravel :Name and :name are different, :Name capitalises the value)"
                    if case_only else ""),
                lang, source=src_text, target=tgt_text)
    elif miss:
        rep.add("placeholder-missing", "error", tcat, entry,
                "placeholder missing%s: %s" % (lab, pretty(miss)), lang, source=src_text, target=tgt_text)
    elif extra:
        rep.add("placeholder-extra", "error", tcat, entry,
                "placeholder not in source%s: %s" % (lab, pretty(extra)), lang, source=src_text, target=tgt_text)
    if Counter(suna) != Counter(tuna):
        rep.add("placeholder-missing" if len(tuna) < len(suna) else "placeholder-extra", "error", tcat, entry,
                "unnamed printf placeholder count differs%s: source %d, target %d" % (lab, len(suna), len(tuna)),
                lang, source=src_text, target=tgt_text)
    elif suna != tuna:
        rep.add("placeholder-type-order", "error", tcat, entry,
                "unnamed printf placeholders appear in a different type order%s: source %s, target %s"
                % (lab, suna, tuna), lang, source=src_text, target=tgt_text)
    elif len(tuna) >= 2:
        rep.add("placeholder-order-risk", "info", tcat, entry,
                "%d unnamed positional placeholders%s cannot be reordered by translators; %s"
                % (len(tuna), lab, "use named ones (%(name)s) if this is Python formatting, numbered ones (%1$s, %2$s) for "
                   "C/PHP/Java String.format" if tcat.fmt == "po" else "use numbered ones (%1$s, %2$s)"), lang)
    # a stray % next to real printf placeholders makes String.format throw at runtime
    if tcat.fmt in ("android", "strings", "stringsdict", "po") and getattr(entry, "formatted", True) \
            and _bare_percent(tgt_text) and not _bare_percent(src_text) \
            and (_has_printf(tgt_text) or _has_printf(src_text)):
        rep.add("printf-bare-percent", "error", tcat, entry,
                "a lone '%%' in a string with printf placeholders breaks formatting%s: write '%%%%' for a literal percent sign" % lab,
                lang, source=src_text, target=tgt_text)
    # tags
    se, te = tokens.tag_events(sp), tokens.tag_events(tp)
    if Counter(se) != Counter(te):
        m_, x_ = Counter(se) - Counter(te), Counter(te) - Counter(se)
        fmt = lambda c: sorted("%s:%s" % k for k in c)  # noqa: E731
        leaked = _X_ID.findall(tgt_text)
        if leaked and len(leaked) > len(_X_ID.findall(src_text)):
            rep.leaks.append({"file": tcat.path, "key": entry.key, "lang": lang, "marker": leaked[0], "markers": len(leaked)})
            rep.add("tag-mismatch", "error", tcat, entry,
                    "translation tool leaked inline-tag markers into the value%s: %s is a CAT/XLIFF placeholder tag, not part of "
                    "the source (the source has %s tag(s) of that kind); the app prints it as markup or text. Remove it and "
                    "restore what it replaced (a placeholder such as the count, or the source's own tags). Other tag differences: "
                    "missing %s, extra %s" % (lab, leaked[0], len(_X_ID.findall(src_text)), fmt(m_), fmt(x_)),
                    lang, source=src_text, target=tgt_text, leaked_markers=leaked)
        elif _added_html(se, m_, x_):
            frag = _html_fragment(tgt_text, x_)
            slots = [_pretty_key(k) for k in sn]
            rep.html.append({"file": tcat.path, "key": entry.key, "lang": lang, "fragment": frag})
            rep.add("html-in-translation", "error", tcat, entry,
                    "HTML added to the translation%s: %s (the source %s). The tag is part of the translated text, so it prints as "
                    "literal text wherever the value goes through a plain $t / {{ }} (and a translator can then write any markup); "
                    "verify at the usage site. Fix: take the markup out of the translation: keep the source's {slot} (or its own "
                    "tags) and let the code wrap it (i18n-t / Trans slot)" % (
                        lab, frag, ("has the slot(s) %s and no markup" % ", ".join(slots[:3])) if slots else "has no markup"),
                    lang, source=src_text, target=tgt_text, fragment=frag)
        else:
            rep.add("tag-mismatch", "error", tcat, entry,
                    "markup tags differ%s: missing %s, extra %s" % (lab, fmt(m_), fmt(x_)),
                    lang, source=src_text, target=tgt_text)
    elif tokens.tags_balanced(se) and not tokens.tags_balanced(te):
        rep.add("tag-unbalanced", "error", tcat, entry,
                "markup tags are not properly nested/closed%s" % lab, lang, source=src_text, target=tgt_text)
    # icu
    if rep.vue:
        pass                            # vue-i18n is not ICU: no quoting rules, no plural/select blocks
    elif tp.mode == "regex" and sp.mode == "icu" and ("{" in tgt_text or "'" in tgt_text):
        rep.add("icu-parse-error", "error", tcat, entry,
                "target is not valid ICU MessageFormat%s: %s" % (lab, tp.error), lang, target=tgt_text)
    elif tp.mode == "regex" and sp.mode == "regex" and tp.error and _braces(tgt_text):
        rep.add("icu-parse-error", "warning", tcat, entry,
                "target has the same ICU problem as the source%s: %s" % (lab, tp.error), lang, target=tgt_text)
    # whitespace
    if (src_text[:1].isspace() != tgt_text[:1].isspace()) or (src_text[-1:].isspace() != tgt_text[-1:].isspace()):
        rep.add("whitespace-mismatch", "info", tcat, entry,
                "leading/trailing whitespace differs from the source%s" % lab, lang,
                source=src_text, target=tgt_text)
    return tp


def _added_html(se, miss, extra):
    """The translation only ADDS tags (a word-named element the source does not have anywhere): HTML written by a
    translator, usually in place of a `{slot}` the code was meant to fill."""
    if miss or not extra:
        return False
    src_names = {n for _, n in se}
    return all(re.fullmatch(r"[a-z][a-z0-9]*", n) and n not in src_names for _, n in extra)


def _html_fragment(text, extra):
    """The first offending element in `text`, as written (`<span class="font-medium">marcado</span>`)."""
    names = {n for _, n in extra}
    for m in re.finditer(r"<([A-Za-z][A-Za-z0-9]*)\b[^<>]*>", text):
        if m.group(1).lower() in names:
            close = re.search(r"</%s\s*>" % re.escape(m.group(1)), text[m.end():], re.I)
            end = m.end() + close.end() if close and close.start() <= 60 else m.end()
            frag = text[m.start():end]
            return frag if len(frag) <= 80 else frag[:77] + "..."
    return "<%s>" % sorted(names)[0]


LZ_HINT = "Localazy's real forms for your project: GET /projects/{id}/plurals"


def classify_forms(lang, names, profile):
    """Compare plural form names with what `lang` needs under `profile`.

    Returns None when no rule is known, else a dict:
      miss_err   required forms that are absent (error)
      miss_info  forms CLDR wants but Localazy's default forms omit (info, cldr profile only)
      extra_warn forms the language never selects (warning)
      extra_info forms that are fine for some consumer but not in the active profile's list (info)
      optional   forms only round millions / fractions reach (info)
      cats       the category list quoted in messages, label which table it came from
    """
    cl = cldr_plurals.lookup(lang, "cldr")
    lz = cldr_plurals.lookup(lang, "localazy")
    names = list(names)
    if profile == "localazy" and lz is not None:
        return {"miss_err": [c for c in lz.categories if c not in names], "miss_info": [],
                "extra_warn": [c for c in names if c in PLURAL_CATS and c not in lz.allowed],
                "extra_info": [c for c in names if c in lz.allowed and c not in lz.categories],
                "optional": [], "cats": list(lz.categories), "label": "Localazy default forms", "rule": lz}
    if cl is None:
        return None
    miss_err, miss_info = [], []
    for c in cl.required:
        if c in names:
            continue
        (miss_info if lz is not None and c not in lz.categories else miss_err).append(c)
    extra_warn, extra_info = [], []
    for c in names:
        if c in PLURAL_CATS and c not in cl.categories:
            if lz is not None and c in lz.categories:
                extra_info.append(c)
            elif c == "zero":
                extra_info.append(c)
            else:
                extra_warn.append(c)
    return {"miss_err": miss_err, "miss_info": miss_info, "extra_warn": extra_warn, "extra_info": extra_info,
            "optional": [c for c in cl.optional if c not in names], "cats": list(cl.categories),
            "label": "CLDR", "rule": cl, "lz": lz}


def _them(lst):
    return "it" if len(lst) == 1 else "them"


def _report_classified(rep, cat, entry, lang, info, names, where, text=None):
    """Emit plural findings for one group/ICU block. `where` is e.g. "plural forms" or "ICU plural on 'n'"."""
    extra = {"target": text} if text else {}
    label, cats = info["label"], info["cats"]
    if info["miss_err"]:
        rep.add("plural-category-missing", "error", cat, entry,
                "%s missing for '%s': %s (%s: %s)" % (where, lang, info["miss_err"], label, cats), lang, **extra)
    if info["miss_info"]:
        rep.add("plural-category-optional-missing", "info", cat, entry,
                "%s: %s not present; CLDR lists %s for '%s' but Localazy's default forms omit %s (its plural data is "
                "older than CLDR 48 and serves those numbers with another form); fine for a Localazy export, add it "
                "if your runtime library needs %s. Run with --profile localazy to check against Localazy's forms. %s"
                % (where, info["miss_info"], _them(info["miss_info"]), lang, _them(info["miss_info"]), _them(info["miss_info"]), LZ_HINT), lang, **extra)
    if info["optional"] and not info["miss_err"] and not info["miss_info"]:
        rep.add("plural-category-optional-missing", "info", cat, entry,
                "optional plural form(s) %s not present (%s)" % (info["optional"], info["rule"].note), lang, **extra)
    for c in info["extra_warn"]:
        rep.add("plural-category-extra", "warning", cat, entry,
                "'%s' form in %s is never selected for '%s' (%s: %s)" % (c, where, lang, label, cats), lang, **extra)
    for c in info["extra_info"]:
        if rep.profile == "localazy":
            msg = ("'%s' in %s: Localazy does not generate it for '%s' by default (%s) unless the project has a Custom "
                   "plural; fine if your library needs it" % (c, where, lang, cats))
        elif c == "zero":
            msg = "'zero' form in %s is never selected for '%s' (CLDR: %s)" % (where, lang, cats)
        else:
            msg = ("'%s' form in %s is not a CLDR category for '%s' (CLDR: %s) but Localazy's default forms for it "
                   "include it; expected in a Localazy export" % (c, where, lang, cats))
        rep.add("plural-category-extra", "info", cat, entry, msg, lang, **extra)


def _drop_exact_covered(lang, sels, info):
    """`=1 {..} other {..}` is the usual English/German idiom: an exact selector covers a category when the
    language's rule gives that category to exactly that one whole number (en/de/nl `one` is {1}; ru `one` is
    {1, 21, 31, ...} so `=1` does not cover it). Remove such categories from the "missing" lists."""
    rule = info.get("rule")
    if rule is None or rule.fn is None:
        return
    exact = []
    for x in sels:
        if x.startswith("=") and x[1:].isdigit():
            exact.append(int(x[1:]))
    if not exact:
        return
    for k in ("miss_err", "miss_info"):
        for c in list(info[k]):
            if c == "other":
                continue
            members = [n for n in range(0, 201) if rule.category(n) == c]
            if members and all(m in exact for m in members):
                info[k].remove(c)


def check_icu_structure(rep, cat, entry, lang, text, label=""):
    p = tokens.parse(text)
    lz = cldr_plurals.lookup(lang, "localazy") if lang else None
    for b in p.blocks:
        sels = list(b.selectors)
        if "other" not in sels:
            if b.type == "plural" and rep.profile == "localazy" and lz is not None and "other" not in lz.categories:
                rep.add("icu-missing-other", "info", cat, entry,
                        "ICU plural on '%s' has no 'other' branch: Localazy's default forms for '%s' have none, "
                        "but ICU libraries (FormatJS, ICU4J) require it; add a Custom plural such as '%s*: %s' or add "
                        "'other' by hand" % (b.arg, lang, primary(lang), ", ".join(list(lz.categories) + ["other"])),
                        lang, target=text)
            else:
                rep.add("icu-missing-other", "error", cat, entry,
                        "ICU %s on '%s' has no 'other' branch%s" % (
                            b.type, b.arg, " (Localazy's own ru/uk/pl/be export omits it: ICU libraries still need it)"
                            if lz is not None and "other" not in lz.categories and b.type == "plural" else ""),
                        lang, target=text)
        if b.type == "plural" and lang:
            named = [x for x in sels if not x.startswith("=")]
            info = classify_forms(lang, named, rep.profile)
            if info is None:
                continue
            _drop_exact_covered(lang, sels, info)
            if "other" not in sels:                    # icu-missing-other already says it
                for k in ("miss_err", "miss_info"):
                    if "other" in info[k]:
                        info[k].remove("other")
            _report_classified(rep, cat, entry, lang, info, named, "ICU plural on '%s'" % b.arg, text)
    return p


def check_plural_forms(rep, cat, entry, lang, state):
    forms = entry.forms
    if entry.ordinal:
        return
    if cat.fmt == "po":
        lzr = cldr_plurals.lookup(lang, "localazy") if lang and rep.profile == "localazy" else None
        if cat.nplurals is not None and len(forms) != cat.nplurals:
            rep.add("po-nplurals-mismatch", "error", cat, entry,
                    "entry has %d plural forms but the header says nplurals=%d" % (len(forms), cat.nplurals), lang)
        if lzr is not None and len(forms) != len(lzr.categories):
            more = len(forms) > len(lzr.categories)
            rep.add("po-nplurals-mismatch", "warning", cat, entry,
                    "entry has %d msgstr[N] but Localazy's default forms for '%s' are %s (%d): Localazy ignores the "
                    "Plural-Forms header and maps msgstr[N] to its own forms by position, %s"
                    % (len(forms), lang, list(lzr.categories), len(lzr.categories),
                       "so the extra forms are dropped" if more else "so only the first %d forms exist" % len(forms)), lang)
        exp = len(lzr.categories) if lzr is not None else cldr_plurals.GETTEXT_NPLURALS.get(primary(lang) or "")
        if exp and cat.nplurals is not None and cat.nplurals != exp and not state.get("po_hdr"):
            state["po_hdr"] = True
            rep.add("po-nplurals-mismatch", "error" if cat.nplurals < exp else "warning", cat, None,
                    "header nplurals=%d but '%s' normally uses %d in gettext: fix the header, then every plural entry needs that many msgstr[n]" % (cat.nplurals, lang, exp), lang)
        return
    info = classify_forms(lang, forms, rep.profile) if lang else None
    if info is None:
        if not state.get("unk"):
            state["unk"] = True
            rep.add("plural-lang-unknown", "info", cat, None,
                    "no built-in plural rule for language %r (checked CLDR table%s); plural completeness not checked"
                    % (lang, " and Localazy's table" if rep.profile == "localazy" else ""), lang)
        if "other" not in forms:
            rep.add("plural-category-missing", "error", cat, entry, "plural lacks the 'other' form", lang)
        return
    _report_classified(rep, cat, entry, lang, info, list(forms), "plural forms")


PIPE_COUNT_RX = re.compile(r"\{\{?\s*(?:count|n|num|number|total|quantity|qty)\s*\}\}?|%d")


def pipe_plural_forms(value):
    """Forms of a vue-i18n style pipe plural (`one item | {count} items`), or None. Needs a count placeholder."""
    if not value or "|" not in value or not PIPE_COUNT_RX.search(value):
        return None
    forms = [f.strip() for f in value.split("|")]
    return forms if 2 <= len(forms) <= 6 else None


def check_pipe_plural(rep, tgt, te, tlang, sv, tv):
    """Pipe plurals carry no category names, so a language that needs more forms than the source has (ru, pl, ar ...)
    is only detectable by counting the choices against the language's forms. Only too FEW forms are reported: a
    project may serve cs with three forms or es with two through its own `pluralRules` (silenced when the code defines
    them), and Localazy's own forms for es/fr/cs are two/two/three, not CLDR's four."""
    sf = pipe_plural_forms(sv)
    if sf is None or not tlang:
        return
    if rep.ctx is not None and rep.ctx.find_plural_rules():
        return
    info = classify_forms(tlang, [], rep.profile)
    if info is None:
        return
    need = len(info["rule"].required) if rep.profile != "localazy" else len(info["cats"])
    got = len(tv.split("|"))
    if got < need and got <= len(sf):
        rep.add("plural-pipe-count", "warning", tgt, te,
                "pipe plural has %d form(s) here (%d in the source) but '%s' needs %d (%s, %s): the form for some numbers "
                "will be missing or wrong; vue-i18n also needs a custom pluralRules entry for the language"
                % (got, len(sf), tlang, need, ", ".join(info["cats"]), info["label"]), tlang, source=sv, target=tv)


_LIT1_RX = re.compile(r"(?<![\w{.,#%$-])1(?![\w}]|[.,]\d)")
_TAGS_RX = re.compile(r"<[^<>]*>")


class _Lit1:
    """`1` as a number in a message: tags (`<1>...</1>` numbered tags) and placeholders do not count."""
    @staticmethod
    def search(text):
        return _LIT1_RX.search(_TAGS_RX.sub(" ", text))


_LIT1 = _Lit1()
_ANY_PH = re.compile(r"\{\{?\s*[A-Za-z_][\w.]*\s*\}?\}|%d|%s|\{\d+\}")
_COUNTISH = re.compile(r"\{\{?\s*\w*(?:[cC]ount|[tT]otal|[aA]mount|[nN]um|[qQ]ty|[qQ]uantity|[rR]ows|[iI]tems|[nN])\s*\}?\}|%d")
_ICU_ONE = re.compile(r"\bone\s*\{([^{}]*)\}")


def check_literal_one(rep, cat, entry, lang=None):
    """The singular form hardcodes the number 1 instead of the count placeholder. Translators copy the `1`, and in
    every language whose `one` form also covers other numbers (ru 21, 31 ...; fr 0 and 1.5) the UI shows a wrong number."""
    hits = []
    if entry.forms is not None:
        one = entry.forms.get("one")
        if one and _LIT1.search(one) and any(_ANY_PH.search(v) for c, v in entry.forms.items() if c != "one"):
            hits.append(("one", one))
    elif entry.value:
        v = entry.value
        forms = [f.strip() for f in v.split("|")] if "|" in v else []
        if 2 <= len(forms) <= 3 and _ANY_PH.search(forms[-1]) and (rep.vue or _COUNTISH.search(forms[-1])):
            idx = 0 if len(forms) == 2 else 1
            if _LIT1.search(forms[idx]) and not re.search(r"\bplural\s*,", v):
                hits.append(("pipe form %d" % (idx + 1), forms[idx]))
        for m in _ICU_ONE.finditer(v):
            if _LIT1.search(m.group(1)) and re.search(r"\bplural\s*,", v):
                hits.append(("ICU `one`", m.group(1)))
    for where, text in hits[:1]:
        rep.add("plural-literal-one", "warning", cat, entry,
                "singular form (%s) hardcodes '1' instead of the count placeholder: %r. A language whose singular form also covers "
                "other numbers (ru: 21, 31; fr: 0 and 1.5) inherits the '1' from translators who copy it, and the UI shows a wrong number. "
                "Write the placeholder in every form: '{count} file | {count} files' (vue-i18n: {count} and {n} are both set)" % (where, text[:60]),
                lang, target=entry.value if entry.value is not None else None)


def lint_pair(rep, src, tgt, check_identical=True):
    state = {}
    slang, tlang = src.lang, tgt.lang
    same_lang = bool(slang and tlang and primary(slang) == primary(tlang))
    # a target language with only `other` (ko, ja...) writes `educational: {other: x}` where the source has the
    # nested key `educational.other`: same thing, line it up
    for k, e in list(tgt.entries.items()):
        if (e.forms is not None and list(e.forms) == ["other"] and k not in src.entries
                and (k + ".other") in src.entries and src.entries[k + ".other"].forms is None):
            del tgt.entries[k]
            tgt.entries[k + ".other"] = Entry(k + ".other", value=e.forms["other"], line=e.line)
    # a translation that kept only one `key_one` of a source `key_one`/`key_other` pair is an incomplete plural
    # (plural-category-missing), not an unrelated extra key
    lone = {}
    for k, e in list(tgt.entries.items()):
        m = _SUFFIX.match(k)
        if m and e.value is not None and e.forms is None:
            base = m.group(1) + ("_ordinal" if m.group(2) else "")
            se = src.entries.get(base)
            if se is not None and se.forms is not None and base not in tgt.entries:
                lone.setdefault(base, []).append((m.group(3), k, e))
    for base, items in lone.items():
        for _, k, _ in items:
            del tgt.entries[k]
        tgt.entries[base] = Entry(base, forms=OrderedDict((c, e.value) for c, _, e in items), line=items[0][2].line,
                                  ordinal=src.entries[base].ordinal)
    for key, se in src.entries.items():
        if not se.translatable:
            continue
        te = tgt.entries.get(key)
        if te is None and se.forms is None and not (se.value or "").strip():
            continue                      # an empty source string has nothing to translate
        if te is None:
            rep.add("key-missing", "error", tgt, None, "key '%s' is in the source but not in this file" % key,
                    tlang, key=key)
            continue
        if (se.forms is None) != (te.forms is None):
            rep.add("plural-structure-mismatch", "warning", tgt, te,
                    "'%s' is %s in the source but %s here" % (
                        key, "a plural group" if se.forms else "a single string",
                        "a plural group" if te.forms else "a single string"), tlang)
            continue
        if te.forms is not None:
            check_plural_forms(rep, tgt, te, tlang, state)
            if not any(v.strip() for v in te.forms.values()):
                rep.add("value-empty", "warning", tgt, te, "all plural forms are empty", tlang)
                continue
            s_other = se.forms.get("other") or next(iter(se.forms.values()), "")
            for c, tv in te.forms.items():
                if not tv.strip():
                    rep.add("value-empty", "warning", tgt, te, "plural form '%s' is empty" % c, tlang)
                    continue
                compare_forms(rep, tgt, te, tlang, se, c, tv, s_other, tgt.fmt == "po")
            continue
        sv, tv = se.value or "", te.value or ""
        if te.fuzzy and tv.strip():
            rep.add("po-fuzzy", "warning", tgt, te,
                    "entry is marked fuzzy: gettext ignores fuzzy entries at runtime (users see the source text), but "
                    "Localazy imports it as a normal translation and strips the flag on export; review it first", tlang,
                    source=sv, target=tv)
        if not tv.strip():
            if sv.strip():
                rep.add("value-empty", "warning", tgt, te, "translation is empty", tlang, source=sv)
            continue
        tp = compare_placeholders(rep, tgt, te, tlang, sv, tv)
        if tgt.fmt == "json" and not same_lang:
            check_pipe_plural(rep, tgt, te, tlang, sv, tv)
        if (tp.mode in ("icu",) or tp.blocks) and not rep.vue:
            check_icu_structure(rep, tgt, te, tlang, tv)
        if check_identical and not same_lang and tv == sv and _worth_translating(sv):
            rep.add("identical-to-source", "info", tgt, te,
                    "value is identical to the source (may be legitimate: names, loanwords, "
                    "or Localazy's filterSource dropping untranslated copies)", tlang, source=sv)
    for key, te in tgt.entries.items():
        if key not in src.entries:
            rep.add("key-extra", "warning", tgt, te, "key '%s' is not in the source" % key, tlang, key=key)


def compare_forms(rep, tgt, te, tlang, se, cat_name, tv, s_other, is_po):
    """A plural form must not use tokens absent from the source; `other`/last form must carry them all."""
    union = " ".join(se.forms.values())
    sp_all = set(tokens.placeholder_keys(parse_msg(rep, union)))
    tp = parse_msg(rep, tv)
    tk = set(tokens.placeholder_keys(tp))
    carries_all = cat_name == "other" or (is_po and cat_name == str(len(te.forms) - 1))
    if carries_all:
        compare_placeholders(rep, tgt, te, tlang, s_other, tv, label=cat_name)
    else:
        extra = sorted(k for k in tk - sp_all if not k.startswith("printf:"))
        if extra:
            rep.add("placeholder-extra", "error", tgt, te,
                    "placeholder not in source in form '%s': %s" % (cat_name, [k.split(":", 1)[1] for k in extra]),
                    tlang, target=tv)
        if not tokens.tags_balanced(tokens.tag_events(tp)):
            rep.add("tag-unbalanced", "error", tgt, te, "markup tags in form '%s' are not balanced" % cat_name,
                    tlang, target=tv)


def _worth_translating(v):
    txt = tokens.text_only(tokens.parse(v)).strip()
    letters = re.findall(r"[^\W\d_]", txt)
    if len(letters) < 3:
        return False
    if re.fullmatch(r"[\w./:@#+-]+", txt) and re.search(r"[./:@]", txt):
        return False
    return True


def structural_checks(rep, cat):
    """Checks that need no counterpart: plural completeness and ICU structure of one file."""
    state = {}
    for fam in cat.hand_split:
        names = ["%s_%s" % (fam["base"].split(".")[-1], c) for c in fam["forms"]]
        rep.add("plural-hand-split-family", "info", cat, Entry(fam["base"] + "_*", line=fam["line"]),
                "hand-split plural family (%s): confirm intended. The project does not use suffix plurals (%s), so these are "
                "separate keys the code picks between, not plural categories: every language gets exactly these %d strings. "
                "If one is meant to be a real plural, write it as a pipe/ICU plural in ONE key" % (
                    "/".join(names), "vue-i18n pipes or no plural_postfix feature", len(fam["forms"])), cat.lang)
    for key, e in cat.entries.items():
        if not e.translatable:
            continue
        check_literal_one(rep, cat, e, cat.lang)
        if e.forms is not None:
            check_plural_forms(rep, cat, e, cat.lang, state)
            for c, v in e.forms.items():
                p = parse_msg(rep, v)
                if p.mode == "regex" and (_braces(v) or "'" in v) and p.error and not rep.vue:
                    rep.add("icu-parse-error", "warning", cat, e, "form '%s': %s" % (c, p.error), cat.lang, target=v)
        elif e.value:
            if rep.vue:
                p = parse_msg(rep, e.value)
            else:
                p = check_icu_structure(rep, cat, e, cat.lang, e.value)
                if p.mode == "regex" and p.error and _braces(e.value):
                    rep.add("icu-parse-error", "warning", cat, e, p.error, cat.lang, target=e.value)
            ev = tokens.tag_events(p)
            if not tokens.tags_balanced(ev):
                rep.add("tag-unbalanced", "warning", cat, e, "markup tags are not balanced", cat.lang, target=e.value)


CODE_EXT = {".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".py", ".kt", ".java", ".swift", ".rb",
            ".php", ".html", ".erb", ".twig", ".cs", ".dart", ".go", ".mjs", ".cjs", ".m", ".h"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".venv", "__pycache__", "target", ".next", ".nuxt",
             "coverage", ".turbo", ".cache", "storybook-static", "vendor"}
TEST_DIRS = {"test", "tests", "__tests__", "e2e", "cypress", "__mocks__", "stories"}
_KEYISH = re.compile(r"""(['"`])([\w.:/@$-]{1,200})\1""")
# Dynamic key construction counts ONLY where a translation function or directive receives the key: t( $t( tc( $tc( te(
# i18n.t( i18n.global.t( $i18n.t( i18next.t( keypath= v-t= and `| translate`. A bare template literal elsewhere
# (`${a}-${b}`, a CSS class, a URL) is just a string: counting it reported many "t(variable)" calls that were not real.
_CALL_AT = re.compile(r"\bt[ce]?\(\s*")                     # t( tc( te( $t( $tc( $te( i18n.t( ...: one fast pass, qualified below
_CALL_OWNERS = ("i18n", "i18n.global", "i18next", "$i18n")      # `.t(` counts only on these receivers
_ARG_TEMPLATE = re.compile(r"`([\w.:-]*)\$\{")
_ARG_CONCAT = re.compile(r"""(['"])([\w.:-]+\.)\1\s*\+""")
_ARG_VAR = re.compile(r"[A-Za-z_$][\w$.]*\s*[,)]")
_ATTR_AT = re.compile(r"""(?P<name>(?::|v-bind:)?keypath|v-t(?:\.\w+)?)\s*=\s*(["'])\s*""")
_ATTR_VAR = re.compile(r"[A-Za-z_$][\w$.]*\s*[\"']")
_PIPE_TEMPLATE = re.compile(r"`([\w.:-]*)\$\{[^`\n]*`\s*\)?\s*\|\s*translate\b")
_LOOSE_TEMPLATE = re.compile(r"`([\w.:-]*\.)\$\{")      # key-shaped prefix outside a call: weaker evidence, never counted as a call
_LOOSE_CONCAT = re.compile(r"""(['"`])([\w.:-]+\.)\1\s*\+""")


def _skip_dir(root, d):
    if d == "vendor":                  # third-party code only next to a package manager file; `components/vendor/` is the app's
        return any(os.path.exists(os.path.join(root, m)) for m in ("composer.json", "Gemfile", "go.mod", "go.sum"))
    return d in SKIP_DIRS


def _read_corpus(src_dir):
    blobs = []
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = sorted(d for d in dirs if not _skip_dir(root, d) and d.lower() not in TEST_DIRS)
        for f in sorted(files):
            if (os.path.splitext(f)[1].lower() not in CODE_EXT or re.search(r"\.(test|spec|story|stories)\.", f)
                    or is_tool_file(os.path.join(root, f))):
                continue
            try:
                with open(os.path.join(root, f), encoding="utf-8", errors="ignore") as fh:
                    blobs.append(fh.read())
            except OSError:
                pass
    return "\n".join(blobs)


_CORPUS_CACHE = {}


def _corpus_info(src_dir):
    """The code under src_dir, its string literals and runtime-built key prefixes; read once per run (--all lints many
    catalogs against the same code)."""
    ck = os.path.abspath(src_dir)
    if ck in _CORPUS_CACHE:
        return _CORPUS_CACHE[ck]
    corpus = _read_corpus(src_dir)
    literals = set()
    for m in _KEYISH.finditer(corpus):
        literals.add(m.group(2))
    dyn_prefixes, loose_prefixes = {}, {}
    sites = {"prefix": 0, "variable": 0}                  # dynamic key construction INSIDE a translation call

    def arg(tail):
        """The key argument starting at `tail`: a template literal or a concatenation with a literal prefix (a runtime-built
        namespace), a bare identifier (the whole key is a variable), or a plain literal (static: nothing to count)."""
        c0 = tail[:1]
        if c0 == "`":
            m = _ARG_TEMPLATE.match(tail)
            if m and m.group(1):
                dyn_prefixes.setdefault(m.group(1), "template literal")
                sites["prefix"] += 1
            elif m:
                sites["variable"] += 1
        elif c0 in ("'", '"'):
            m = _ARG_CONCAT.match(tail)
            if m:
                dyn_prefixes.setdefault(m.group(2), "concatenation")
                sites["prefix"] += 1
        elif _ARG_VAR.match(tail):
            sites["variable"] += 1

    for m in _CALL_AT.finditer(corpus):
        st = m.start()
        prev = corpus[st - 1] if st else ""
        if prev == "-":
            continue
        if prev == ".":
            before = corpus[max(0, st - 14):st - 1]
            if not before.endswith(_CALL_OWNERS) and not before.endswith("$") and not before.endswith("this"):
                continue
        arg(corpus[m.end():m.end() + 260])
    for m in _ATTR_AT.finditer(corpus):
        name, tail = m.group("name"), corpus[m.end():m.end() + 260]
        if name.startswith("v-t") or name.startswith(":") or name.startswith("v-bind:"):
            if tail.startswith("`"):
                arg(tail)
            elif name.startswith(":") or name.startswith("v-bind:"):
                if _ATTR_VAR.match(tail):
                    sites["variable"] += 1
    for m in _PIPE_TEMPLATE.finditer(corpus):
        if m.group(1):
            dyn_prefixes.setdefault(m.group(1), "template literal")
            sites["prefix"] += 1
        else:
            sites["variable"] += 1
    for m in _LOOSE_TEMPLATE.finditer(corpus):
        loose_prefixes.setdefault(m.group(1), "key-shaped template literal outside a t() call")
    for m in _LOOSE_CONCAT.finditer(corpus):
        loose_prefixes.setdefault(m.group(2), "key-shaped concatenation outside a t() call")
    unbounded = sites["variable"]
    _CORPUS_CACHE[ck] = (corpus, literals, dyn_prefixes, unbounded, loose_prefixes, sites)
    return _CORPUS_CACHE[ck]


def find_unused(rep, src, src_dir):
    """Source keys no code under src_dir mentions. Keys under a prefix that code builds at runtime (`t('a.' + x)`,
    `t(`a.${x}`)`, a string literal equal to a key path such as 'shared.notices') are `maybe-dynamic-key`, not unused:
    they cannot be proven either way. Test and story files are not counted as usage."""
    corpus, literals, dyn_prefixes, unbounded, loose_prefixes, sites = _corpus_info(src_dir)
    dyn_prefixes = dict(dyn_prefixes)
    all_keys = {re.sub(r"_\*$", "", re.sub(r"\[\d+\]$", "", k)) for k in src.entries}
    # a key-shaped template/concatenation OUTSIDE a t() call is weaker evidence (`const k = `status.${s}`; t(k)`): it only
    # counts as a dynamic prefix when it is a real namespace of this catalog; it is never counted as a dynamic call site
    for pre, why in loose_prefixes.items():
        if pre not in dyn_prefixes and len(pre) >= 3 and re.search(r"[A-Za-z]", pre) and any(k.startswith(pre) for k in all_keys):
            dyn_prefixes[pre] = why
    rep.dyn_sites = dict(sites)
    prefix_paths = set()
    for k in all_keys:
        parts = k.split(".")
        for n in range(2, len(parts)):
            prefix_paths.add(".".join(parts[:n]))
    for lit in literals:
        if lit in prefix_paths and lit not in all_keys:        # 'shared.notices': a key path that is not a leaf key
            dyn_prefixes.setdefault(lit + ".", "literal key path")
    # i18next namespaces / keyPrefix make `t('save')` mean `button.save`: only then is a partial key path accepted as use
    namespaced = (rep.ctx is None or rep.ctx.library != "vue-i18n") and bool(re.search(r"useTranslation\(|getFixedT|i18next\.t\(|withTranslation\(", corpus))
    n_unused = n_dyn = 0
    for key, e in src.entries.items():
        base = re.sub(r"\[\d+\]$", "", key)
        base = re.sub(r"_\*$", "", base)
        if base in literals or base in corpus:
            continue
        parts = base.split(".")
        if namespaced and len(parts) >= 2 and ".".join(parts[-2:]) in corpus:
            continue
        hit = next((p for p in sorted(dyn_prefixes, key=len, reverse=True) if base.startswith(p)), None)
        if hit:
            n_dyn += 1
            rep.add("maybe-dynamic-key", "info", src, e,
                    "no literal reference to '%s' under %s, but code builds keys at runtime with the prefix '%s' (%s): it may be "
                    "used dynamically, so it is not reported as unused" % (base, src_dir, hit, dyn_prefixes[hit]), key=key)
            continue
        n_unused += 1
        rep.add("unused-key", "info", src, e,
                "no literal reference to '%s' under %s and no dynamic prefix covers it (verify namespaced use before deleting)" % (base, src_dir), key=key)
    if unbounded:
        rep.notes.append("%d call(s) pass a variable as the whole key (t(key), :keypath=\"var\"; template literals outside a "
                         "translation call are not counted): any key may be used that way, so even `unused-key` needs a human check"
                         % unbounded)
    rep.notes.append("unused keys: %d unreferenced, %d more under runtime-built prefixes (`maybe-dynamic-key`)" % (n_unused, n_dyn))


# ---------------------------------------------------------------- cli

def build_parser():
    ap = argparse.ArgumentParser(
        description="Lint translation catalogs against a source catalog: placeholders, tags, ICU, "
                    "plural categories, key parity, empty/identical values, unused keys.",
        epilog="Exit codes: 0 clean, 1 findings at/above --fail-on, 2 usage error, 3 unsupported format.")
    ap.add_argument("--source", help="source-language catalog (omit for XLIFF with inline sources)")
    ap.add_argument("--targets", nargs="+", action="append", metavar="PATH_OR_GLOB",
                    help="translated catalogs; globs are expanded (quote them). Language comes from file "
                         "content or path (values-xx, xx.lproj, messages.xx.json, ...)")
    ap.add_argument("--source-lang", help="override the detected source language (default: detected)")
    ap.add_argument("--lang", help="override the language of a single target file")
    ap.add_argument("--unused", metavar="SRC_DIR", help="also report source keys with no literal reference in code under SRC_DIR "
                                                        "('auto': the folder of the localazy.json; with --all, one search per scope)")
    ap.add_argument("--profile", choices=["cldr", "localazy"], default=None,
                    help="plural forms to check against: localazy when a localazy.json sits above the catalog, else cldr "
                         "(current CLDR); localazy = the forms Localazy itself "
                         "stores per language: ru uk pl be have no `other`, cs sk lt fr es it pt ca no `many`, he extra "
                         "`many`, mt no `two`; use it for a Localazy export; authoritative per-project forms: "
                         "GET /projects/{id}/plurals)")
    ap.add_argument("--library", choices=["auto", "vue-i18n", "icu", "i18next"], default="auto",
                    help="runtime that renders the messages: auto reads package.json (vue-i18n) and the catalog; vue-i18n turns off "
                         "ICU parsing and apostrophe checks")
    ap.add_argument("--plural-suffix", choices=["auto", "on", "off"], default="auto",
                    help="read `key_one`/`key_other` keys as plural groups: auto = yes, except under vue-i18n or when localazy.json "
                         "has no plural_postfix feature, where only groups with an `_other`/`_many`/`_few` sibling count")
    ap.add_argument("--config", metavar="localazy.json|DIR", help="localazy.json to read upload.features from (default: found above the catalog); "
                                                                  "with --all a localazy.json, or a folder whose localazy.json files (one per package) are all linted")
    ap.add_argument("--no-config", action="store_true",
                    help="read no translation-tool config (localazy.json, crowdin.yml, .phrase.yml, .tx/config, ...): none is looked "
                         "for or opened, a source with such a name is refused, a target with one is left out unread (a note counts "
                         "them) and --unused skips them; the profile defaults to cldr; not with --all or --config")
    ap.add_argument("--all", action="store_true",
                    help="lint every catalog set the localazy.json declares (upload.files patterns for the sources, download.files for "
                         "the targets: e.g. 50 module folders) in ONE run: findings carry scope and module, the report groups by them and "
                         "ends with a per-language summary; implies --missing-keys. Without --config the current folder is searched")
    ap.add_argument("--list-identical", action="store_true",
                    help="one identical-to-source finding per key (default: one summary per target file with counts and a sample)")
    ap.add_argument("--missing-keys", action="store_true",
                    help="one summary finding per target (count and first keys) instead of one key-missing finding per key, "
                         "plus a per-target table (missing, extra, empty, coverage)")
    ap.add_argument("--ignore", default="", help="comma-separated finding ids to drop")
    ap.add_argument("--fail-on", choices=["error", "warning", "info"], default="warning",
                    help="lowest severity that makes the exit code 1 (default: warning)")
    ap.add_argument("--format", choices=["json", "text"], default="json")
    ap.add_argument("--details", action="store_true",
                    help="text output: print every finding (default: a summary: counts per language, severity and rule, the NAME "
                         "THESE block and the top 5 findings per rule; JSON always carries every finding)")
    ap.add_argument("--severity", choices=["error", "warning", "info"], default=None,
                    help="show only findings at this severity or above (text and JSON findings; the counts and the exit code still "
                         "see every finding)")
    return ap


class SetError(Exception):
    """A catalog set that cannot be linted: `code` is the exit code of a single run (2 usage, 3 unsupported)."""

    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code, self.message = code, message


def lint_set(args, source, target_pats, config=None, ctx=None, unused_dir=None, quiet=False):
    """Lint one source catalog against its targets. Returns the pieces both run modes report from."""
    no_config = getattr(args, "no_config", False)
    if no_config and source and is_tool_file(source):
        raise SetError(2, "--no-config: the source %s is a translation-tool config file; it is not read" % source)
    tgt_paths, tool_targets = [], 0
    if target_pats:
        for pat in target_pats:
            hits = sorted(glob.glob(pat, recursive=True)) or ([pat] if os.path.exists(pat) else [])
            tgt_paths.extend(hits)
        tgt_paths = sorted(dict.fromkeys(tgt_paths))
        if not tgt_paths:
            raise SetError(2, "no target files matched %s" % target_pats)
        if no_config:
            kept = [p for p in tgt_paths if not is_tool_file(p)]
            tgt_paths, tool_targets = kept, len(tgt_paths) - len(kept)
            if not tgt_paths:
                raise SetError(2, "--no-config: %s matched only translation-tool config files; none is read" % target_pats)
    if source and not os.path.exists(source):
        raise SetError(2, "source not found: %s" % source)
    own_ctx = ctx is None
    if own_ctx:
        ctx = Context(source or tgt_paths[0], config, no_config=no_config)
        if args.library != "auto":
            ctx.library, ctx.library_reason = args.library, "--library"
    mode = ctx.plural_suffix_mode(args.plural_suffix)
    src = None
    try:
        if source:
            src = load_catalog(source, "source", mode)
            src.lang = dev_english(args.source_lang or src.lang, source)
            if args.library == "auto" and not src.multi:
                ctx.sniff_vue(src)
                new_mode = ctx.plural_suffix_mode(args.plural_suffix)
                if new_mode != mode:
                    mode = new_mode
                    src = load_catalog(source, "source", mode)
                    src.lang = dev_english(args.source_lang or src.lang, source)
        targets, skipped = [], []
        for p in tgt_paths:
            if source and os.path.realpath(p) == os.path.realpath(source) and not (src and src.multi):
                continue                                  # the source may match the --targets glob
            if len(tgt_paths) > 1 and re.search(r"(^|[/\\._-])(qqq|qqx)([/\\._-]|$)", p):
                if not quiet:
                    print("note: skipped %s (qqq/qqx are MediaWiki message-documentation pseudo-languages, not translations)" % p,
                          file=sys.stderr)
                continue
            try:
                t = load_catalog(p, "target", mode)
            except Unsupported as exc:
                if len(tgt_paths) == 1:
                    raise
                # one unreadable file in a glob must not hide the findings of the other files
                if not quiet:
                    print("warning: skipped %s" % exc, file=sys.stderr)
                skipped.append((p, str(exc)))
                continue
            if args.lang and len(tgt_paths) == 1 and not t.multi:
                t.lang = args.lang
            targets.append(t)
        if target_pats and not targets and not skipped:
            raise SetError(2, "no target files matched %s" % target_pats)
        if skipped and not targets:
            raise Unsupported(skipped[0][1])
        # one JSON file with several languages inside: pick the source language, the others become targets
        multis = [t for t in targets if t.multi] + ([src] if src is not None and src.multi else [])
        if multis:
            m = multis[0]
            slang = args.source_lang or ("en" if "en" in m.multi else next(iter(m.multi)))
            if slang not in m.multi:
                raise SetError(2, "%s has no language %r (it holds: %s)" % (m.path, slang, ", ".join(m.multi)))
            if src is None or src.multi:
                src = m.multi[slang]
            targets = [x for t in targets for x in (t.multi.values() if t.multi else [t])
                       if not (x.path.startswith(m.path + "#") and x.lang == slang)]
            if not targets:
                raise SetError(2, "%s holds only one language" % m.path)
    except Unsupported as exc:
        raise SetError(3, str(exc))

    profile = args.profile or ("localazy" if ctx.localazy_json else "cldr")
    rep = Report([x for x in args.ignore.split(",") if x], profile, vue=ctx.library == "vue-i18n", ctx=ctx)
    if tool_targets:
        rep.notes.append("--no-config: %d file(s) matched by --targets are translation-tool config files; left out, not read" % tool_targets)
    for sp, why in skipped:
        rep.items.append({"id": "catalog-unreadable", "severity": "warning", "file": sp, "line": None, "key": None,
                          "lang": None, "message": "file skipped, not checked: %s" % why})
    if src is not None and not targets:
        structural_checks(rep, src)
    for t in targets:
        s = src if src is not None else t.inline_source
        if s is None:
            raise SetError(2, "%s has no inline source; pass --source" % t.path)
        if args.source_lang:
            s.lang = dev_english(args.source_lang, s.path)
        lint_pair(rep, s, t)
    if src is not None and targets:
        # source-side structure: plural completeness for its own language and ICU validity
        before = len(rep.items)
        structural_checks(rep, src)
        rep.items[before:] = [f for f in rep.items[before:] if f["id"] != "plural-lang-unknown"]
    if unused_dir and src is not None:
        find_unused(rep, src, unused_dir)
    if rep.vue and ctx.find_plural_rules() and any(
            pipe_plural_forms(e.value) for e in (src.entries.values() if src else []) if e.value):
        rep.notes.append("custom pluralRules found in %s: plural-pipe-count is not reported because the project defines its own "
                         "form selection; check the rules cover every target language" % os.path.relpath(ctx.find_plural_rules()))
    return {"src": src, "targets": targets, "rep": rep, "ctx": ctx, "profile": profile, "mode": mode}


def collapse_identical(items):
    """`identical-to-source` per target file, not per key: counts, the multi-word values (they can be sentences that
    were never translated) and a short sample of single words (mostly brand names, loanwords, units)."""
    per, keep = OrderedDict(), []
    for f in items:
        if f["id"] == "identical-to-source":
            per.setdefault(f["file"], []).append(f)
        else:
            keep.append(f)
    for path, fs in per.items():
        multi = [f for f in fs if len((f.get("source") or "").split()) >= 2]
        single = [f for f in fs if f not in multi]
        seen, sample = set(), []
        for f in single:
            if f["source"] not in seen and len(sample) < 10:
                seen.add(f["source"])
                sample.append({"key": f["key"], "value": f["source"]})
        msample = [{"key": f["key"], "value": f["source"][:80]} for f in multi[:10]]
        parts = []
        if single:
            parts.append("%d single word(s), mostly brand names, loanwords and units (e.g. %s)" % (
                len(single), ", ".join(repr(x["value"]) for x in sample[:5])))
        if multi:
            parts.append("%d multi-word value(s) that may be sentences nobody translated (e.g. %s)" % (
                len(multi), ", ".join(repr(x["value"][:40]) for x in msample[:3])))
        msg = ("%d value(s) identical to the source: %s. Often legitimate, and Localazy's filterSource drops untranslated copies "
               "on upload; read the multi-word ones" % (len(fs), "; ".join(parts)))
        keep.append({"id": "identical-to-source", "severity": "info", "file": path, "line": None, "key": None,
                     "lang": fs[0]["lang"], "message": msg, "count": len(fs), "multi_word": len(multi),
                     "sample": sample, "multi_word_sample": msample})
    return keep


_NAME_THESE = {
    "plural-literal-one": (
        "The singular form of a plural writes the number 1 instead of the count placeholder, so translators copy it. In a "
        "language whose singular also covers other numbers (ru 21, 31; fr 0 and 1.5) the UI shows a wrong number, and tools "
        "already turned some of these into <x id> markers.",
        "write the placeholder in every form ('{count} file | {count} files'; see i18n-write-plurals-icu), then re-translate "
        "the singular in the languages that copied the 1."),
    "xliff-tag-leak": (
        "A translation tool leaked inline-tag markers (<x id=\"11\"/>) into translated values, so the app prints a tag or "
        "text where the number or placeholder was.",
        "replace each marker with what it stood for (the count, a placeholder, or the source's own tags) in that language, "
        "then fix the singular source form that produced it (see plural-literal-one)."),
    "html-in-translation": (
        "A translator wrote HTML (<br>, <span>, <b>, <a>) into the value, where the source has no markup or a {slot} the "
        "code fills. Verify at the usage site: through a plain $t or {{ }} the tag renders as literal text; the code can "
        "only wrap the slot, it does not parse tags from a translation.",
        "remove the tag from the translation and keep the source's {slot} (or its own tags); if the markup is wanted, wrap "
        "the placeholder in code with an i18n-t / Trans slot."),
}


def name_these(items, leaks, html_list):
    """The three findings a report must name, not bury: highlighted block with counts and the first 10 keys."""
    out = []
    lit = sorted((f for f in items if f["id"] == "plural-literal-one"), key=lambda f: (f.get("scope") or "", f["file"], f["line"] or 0))
    if lit:
        out.append(("plural-literal-one", len(lit), None, [
            {"key": f["key"], "file": f["file"], "line": f["line"], **({"module": f["module"]} if f.get("module") else {})} for f in lit[:10]]))
    uniq = OrderedDict(((x["file"], x["key"], x["lang"]), x) for x in sorted(leaks, key=lambda x: (x["file"], x["key"] or "", x["lang"] or "")))
    if uniq:
        out.append(("xliff-tag-leak", len(uniq), sum(x.get("markers", 1) for x in uniq.values()), [
            {"key": x["key"], "lang": x["lang"], "file": x["file"]} for x in list(uniq.values())[:10]]))
    uh = OrderedDict(((x["file"], x["key"], x["lang"]), x) for x in sorted(html_list, key=lambda x: (x["file"], x["key"] or "", x["lang"] or "")))
    if uh:
        out.append(("html-in-translation", len(uh), None, [
            {"key": x["key"], "lang": x["lang"], "file": x["file"], "fragment": x["fragment"]} for x in list(uh.values())[:10]]))
    res = []
    for fid, n, markers, ex in out:
        meaning, fix = _NAME_THESE[fid]
        d = {"id": fid, "count": n}
        if markers is not None:
            d["markers"] = markers
        d.update({"meaning": meaning, "fix": fix, "first": ex})
        res.append(d)
    return res


def print_name_these(nt, limit=None):
    if not nt:
        return
    print("=" * 78)
    print("NAME THESE: real defects, never noise (say so in the report)")
    for d in nt:
        unit = "value(s)" if d["id"] != "plural-literal-one" else "source key(s)"
        extra = " (%d markers)" % d["markers"] if d.get("markers") and d["markers"] != d["count"] else ""
        print("* %s: %d %s%s" % (d["id"], d["count"], unit, extra))
        print("    meaning: %s" % d["meaning"])
        print("    fix: %s" % d["fix"])
        shown = d["first"][:limit] if limit else d["first"]
        for e in shown:
            tail = ""
            if e.get("lang"):
                tail += " [%s]" % e["lang"]
            if e.get("fragment"):
                tail += " %s" % e["fragment"]
            print("    - %s%s%s" % ((e["module"] + ": ") if e.get("module") else "", e["key"], tail))
        if d["count"] > len(shown):
            print("    ... and %d more (all are findings with id %s)" % (d["count"] - len(shown), d["id"]))
    print("=" * 78)


def _source_key_count(src):
    """Keys a translator has to cover in this source: a plural group (key_one/key_other, a pipe or ICU plural) is ONE key."""
    return sum(1 for e in src.entries.values() if e.translatable and (e.forms is not None or (e.value or "").strip())) if src else 0


def compute_counts(items, leaks, html_list, dyn_sites=None, absent=None):
    """The numbers other skills read (`summary.counts`): one definition each, so a sweep and the lint never disagree."""
    by = Counter(f["id"] for f in items)
    uleak = {(x["file"], x["key"], x["lang"]) for x in leaks}
    uhtml = {(x["file"], x["key"], x["lang"]) for x in html_list}
    other_tag = sum(1 for f in items if f["id"] in ("tag-mismatch", "tag-unbalanced") and (f["file"], f["key"], f["lang"]) not in uleak)
    c = OrderedDict()
    c["plural_literal_one"] = by.get("plural-literal-one", 0)
    c["html_in_translation"] = len(uhtml)
    c["xliff_tag_leak_values"] = len(uleak)
    c["xliff_tag_leak_markers"] = sum(x.get("markers", 1) for x in {(y["file"], y["key"], y["lang"]): y for y in leaks}.values())
    c["tag_related"] = len(uhtml) + len(uleak) + other_tag
    c["tag_related_other"] = other_tag
    c["placeholder_issues"] = sum(by.get(i, 0) for i in ("placeholder-missing", "placeholder-extra", "placeholder-renamed"))
    c["unused_key"] = by.get("unused-key", 0)
    c["maybe_dynamic_key"] = by.get("maybe-dynamic-key", 0)
    if dyn_sites is not None:
        c["dynamic_key_calls"] = dyn_sites.get("prefix", 0) + dyn_sites.get("variable", 0)
        c["dynamic_key_calls_variable"] = dyn_sites.get("variable", 0)
    if absent is not None:
        c["absent_files"] = len(absent)
        c["absent_files_keys"] = sum(a["source_keys"] for a in absent)
    return c


def _num(n):
    return "{:,}".format(n)


def _sev_ok(f, args):
    return not getattr(args, "severity", None) or SEV_RANK[f["severity"]] <= SEV_RANK[args.severity]


def _short_line(f, width=230):
    line = _finding_line(f)
    return line if len(line) <= width else line[:width - 3] + "..."


def print_rule_summary(items, nt, top=5):
    """Counts per rule (severity, how many, which languages and modules) and the first `top` findings of each rule.
    The NAME THESE rules are listed above, not repeated."""
    if not items:
        return
    named = {d["id"] for d in nt}
    groups = OrderedDict()
    for f in sorted(items, key=lambda f: (SEV_RANK[f["severity"]], f["id"])):
        groups.setdefault((f["severity"], f["id"]), []).append(f)
    print("findings by rule (severity, count; first %d of each error/warning rule, 3 of each info rule; `--details` lists all):" % top)
    for (sev, fid), fs in groups.items():
        units = sum(f.get("count", 1) for f in fs)
        langs = Counter(f.get("lang") or "-" for f in fs)
        mods = Counter(f.get("module") or f.get("scope") or "-" for f in fs)
        head = "  [%s] %s: %d finding(s)" % (fid, sev, len(fs))
        if units != len(fs):
            head += ", %s value(s)/key(s)" % _num(units)
        head += "; " + ", ".join("%s %d" % (k, v) for k, v in langs.most_common(6) if k != "-")
        if len(mods) > 1 and fid in ("unused-key", "maybe-dynamic-key", "key-extra", "whitespace-mismatch"):
            head += "; top modules: " + ", ".join("%s %d" % (k, v) for k, v in mods.most_common(5))
        if fid in named:
            print(head + " (named in the NAME THESE block above)")
            continue
        print(head)
        n = top if sev != "info" else min(top, 3)          # info rules (unused, identical, whitespace) are the long tail
        for f in fs[:n]:
            print("    " + _short_line(f))
        if len(fs) > n:
            print("    ... %d more" % (len(fs) - n))


def print_languages(by_lang):
    """Per language: what is missing out of how many source keys, including whole catalogs that do not exist."""
    print("per language (missing of source keys; findings; values identical to the source):")
    for lg, d in sorted(by_lang.items()):
        if lg == "(source files)":
            print("  %-14s %s | %d error %d warning %d info" % ("(sources)", "source-side checks (plural-literal-one, unused keys)",
                                                              d["error"], d["warning"], d["info"]))
            continue
        total = d.get("source_keys") or 0
        miss = d.get("missing_total", d["missing"])
        absent = ""
        if d.get("absent_files"):
            absent = " incl. %d absent file(s) (%s keys)" % (d["absent_files"], _num(d["absent_keys"]))
        den = "%s missing of %s source keys (%s%% covered)%s" % (_num(miss), _num(total), d.get("covered_pct", 100.0), absent)
        print("  %-14s %s | %d error %d warning %d info | %d identical" % (lg + ":", den, d["error"], d["warning"], d["info"], d["identical"]))
    print("  (a plural group counts as ONE key, in the source and in the translation, so a flat key-by-key diff can differ by a few)")


def also_run(source, code_dir, did_unused, scan_root, config=None, no_config=False):
    """One list for the offline checks this run did not do: this script again, and the scan of another skill, which the agent runs
    only when that skill is installed (from that skill's own folder)."""
    cmds = []
    if source:
        if not did_unused:
            cmds.append("this script again: lint_catalog.py %s--source %s --unused %s    # source keys no code mentions "
                        "(unused-key = deletion candidate after a human check, maybe-dynamic-key = built at runtime)"
                        % ("--no-config " if no_config else "", source, code_dir))
    else:
        cfg = config or "."
        if not did_unused:
            cmds.append("this script again: lint_catalog.py --config %s --all --unused auto    # source keys no code mentions "
                        "(unused-key = deletion candidate after a human check, maybe-dynamic-key = built at runtime)" % cfg)
    cmds.append("only if the i18n-scan-patterns skill is installed, its scripts/scan.py %s    # code side: concatenation, hard-coded "
                "text, formatting, plurals" % scan_root)
    return cmds


def _guess_code_dir(ctx, source):
    base = os.path.dirname(ctx.localazy_json) if ctx and ctx.localazy_json else os.path.dirname(os.path.abspath(source)) if source else "."
    cand = os.path.join(base, "src")
    return os.path.relpath(cand if os.path.isdir(cand) else base) + ("/" if os.path.isdir(cand) else "")


def _context_dict(ctx, args, profile, mode):
    if not (ctx.localazy_json or ctx.library):
        return None
    c = {"localazy_json": os.path.relpath(ctx.localazy_json) if ctx.localazy_json else None,
         "profile_from": "--profile" if args.profile else ("localazy.json" if ctx.localazy_json else "default"),
         "library": ctx.library, "library_reason": ctx.library_reason,
         "upload_features": ctx.features or None, "plural_suffix_keys": mode,
         "custom_plural_rules": os.path.relpath(ctx.plural_rules_file) if ctx.plural_rules_file else None}
    return {k: v for k, v in c.items() if v is not None}


def _context_line(c, profile):
    return "context: library %s%s; profile %s (%s); plural suffix keys: %s" % (
        c.get("library", "unknown"), " (%s)" % c["library_reason"] if c.get("library_reason") else "", profile,
        c["profile_from"], c["plural_suffix_keys"])


def _finding_line(f):
    loc = "%s:%s" % (f["file"], f["line"]) if f["line"] else f["file"]
    return "%s: %s [%s]%s %s" % (loc, f["severity"], f["id"], (" " + f["key"] + ":") if f["key"] else "", f["message"])


def _sorted(items):
    return sorted(items, key=lambda f: (SEV_RANK[f["severity"]], f["file"], f["line"] or 0, f["key"] or "", f["id"], f["message"]))


# ---- --config localazy.json --all: every catalog set a localazy.json declares

_GENERIC_DIRS = {"locale", "locales", "i18n", "lang", "langs", "l10n", "translations", "messages", "src", "assets", "public"}


def config_files(arg):
    if os.path.isfile(arg):
        return [arg]
    if not os.path.isdir(arg):
        raise SetError(2, "--config %s: no such file or directory" % arg)
    found = []
    for dp, dirs, files in os.walk(arg):
        dirs[:] = sorted(d for d in dirs if not _skip_dir(dp, d) and not d.startswith("."))
        if "localazy.json" in files:
            found.append(os.path.join(dp, "localazy.json"))
    if not found:
        raise SetError(2, "--config %s: no localazy.json found there or below" % arg)
    return found


def _under_skipped(path):
    return any(part in SKIP_DIRS and part != "vendor" for part in path.split(os.sep))


def _globs(base, pattern):
    return sorted(os.path.relpath(h) for h in glob.glob(os.path.join(base, re.sub(r"\$\{[^}]*\}", "*", pattern)), recursive=True)
                  if os.path.isfile(h) and not _under_skipped(os.path.relpath(h, base)))


def _download_templates(dl):
    f = dl.get("files") if isinstance(dl, dict) else None
    out = []
    for x in (f if isinstance(f, list) else [f]):
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):
            v = x.get("output") or x.get("file") or x.get("pattern")
            if isinstance(v, str):
                out.append(v)
    return out


def module_name(base, source):
    parts = [x for x in os.path.relpath(os.path.dirname(source), base).split(os.sep) if x != "."]
    for x in reversed(parts):
        if x.lower() not in _GENERIC_DIRS:
            return x
    return "/".join(parts) or os.path.basename(base)


def expand_config(cfg_path):
    """Catalog sets declared by a localazy.json: [(source file, [target files])]. Reads only `upload.files` (pattern,
    excludes, lang, group) and `download.files`; the keys inside the file are never read."""
    base = os.path.dirname(os.path.abspath(cfg_path))
    cfg = _read_json_lenient(cfg_path)
    if not isinstance(cfg, dict):
        raise SetError(2, "%s is not a readable JSON object" % cfg_path)
    up = cfg.get("upload") if isinstance(cfg.get("upload"), dict) else {}
    files = up.get("files")
    files = [files] if isinstance(files, dict) else (files if isinstance(files, list) else [])
    if not files:
        raise SetError(2, "%s declares no upload.files patterns" % cfg_path)
    sources, cands = [], []
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("pattern"), str):
            continue
        hits = set(_globs(base, f["pattern"]))
        for ex in f.get("excludes") or []:
            if isinstance(ex, str):
                hits -= set(_globs(base, ex))
        lang = f.get("lang")
        per_lang = (isinstance(lang, str) and "${" in lang) or f.get("group") == "non-source" or "${" in f["pattern"]
        (cands if per_lang else sources).extend(sorted(hits))
    sources = list(dict.fromkeys(sources))
    cands = [c for c in dict.fromkeys(cands) if c not in sources]
    templates = _download_templates(cfg.get("download"))
    sets = []
    if not sources and cands:                    # one pattern for all languages (`locales/${lang}.json`): source per folder
        by_dir = OrderedDict()
        for c in cands:
            by_dir.setdefault(os.path.dirname(c), []).append(c)
        for d, group in by_dir.items():
            src = next((c for c in group if dev_english(guess_lang(c), c) == "en"), None)
            if src:
                sets.append((src, [c for c in group if c != src]))
        cands = []
    for s in sources:
        d = os.path.relpath(os.path.dirname(s), base).replace(os.sep, "/")
        name = os.path.basename(s)
        found = set()
        for t in templates:
            for pv in (d, os.path.dirname(d) or "."):
                g = t.replace("${path}", pv).replace("${file}", name).replace("${ext}", os.path.splitext(name)[1].lstrip("."))
                hits = set(_globs(base, g)) if g else set()
                hits = {h for h in hits if h not in sources and os.path.splitext(h)[1] == os.path.splitext(s)[1]
                        and dev_english(guess_lang(h), h) != "en" or (h not in sources and guess_lang(h) not in (None, "xxa") and h != s and os.path.splitext(h)[1] == os.path.splitext(s)[1])}
                if hits:
                    found |= hits
                    break
        found |= {c for c in cands if os.path.dirname(c) == os.path.dirname(s) and os.path.splitext(c)[1] == os.path.splitext(s)[1]}
        sets.append((s, sorted(found - {s})))
    return base, sets


def _lang_of(path, cats):
    return cats.get(path)


def main_all(args, ap):
    if args.source or args.targets:
        ap.error("--all reads the catalog sets from localazy.json: drop --source/--targets (or run one set without --all)")
    try:
        configs = config_files(args.config or ".")
    except SetError as exc:
        print("error: %s" % exc.message, file=sys.stderr)
        return exc.code
    items, sets, skipped_sets, notes = [], [], [], []
    leaks, html_list, missing_all, scopes = [], [], [], []
    source_files = set()
    dyn_total = {"prefix": 0, "variable": 0}
    seen_dyn = set()
    cwd = os.getcwd()
    for cfg in configs:
        scope = os.path.relpath(os.path.dirname(os.path.abspath(cfg)), cwd).replace(os.sep, "/")
        try:
            base, expanded = expand_config(cfg)
        except SetError as exc:
            skipped_sets.append({"scope": scope, "module": None, "reason": exc.message})
            continue
        ctx = Context(base, cfg)
        if args.library != "auto":
            ctx.library, ctx.library_reason = args.library, "--library"
        unused_dir = None
        if args.unused:
            unused_dir = base if args.unused == "auto" else args.unused
        scope_langs, n_sets, ctx_dict, profile_used, mode_used = set(), 0, None, None, None
        for source, tpaths in expanded:
            module = module_name(base, source)
            try:
                res = lint_set(args, source, tpaths or None, ctx=ctx, unused_dir=unused_dir, quiet=True)
            except SetError as exc:
                skipped_sets.append({"scope": scope, "module": module, "source": os.path.relpath(source), "reason": exc.message})
                continue
            rep, src, targets = res["rep"], res["src"], res["targets"]
            mode_used, profile_used = res["mode"], res["profile"]
            source_files.add(src.path)
            its = rep.items
            missing_table = None
            if targets:
                its, missing_table = collapse_missing(its, src, targets)
            if not args.list_identical:
                its = collapse_identical(its)
            for f in its:
                f["scope"], f["module"] = scope, module
            for x in rep.leaks + rep.html:
                x["scope"], x["module"] = scope, module
            for r in missing_table or []:
                r["scope"], r["module"] = scope, module
                missing_all.append(r)
            items += its
            leaks += rep.leaks
            html_list += rep.html
            for n in rep.notes:
                if n.startswith("unused keys:"):
                    continue
                n = ("%s: %s" % (scope, n)) if "call(s) pass a variable" in n else n
                if n not in notes:
                    notes.append(n)
            if rep.dyn_sites and (scope, unused_dir) not in seen_dyn:      # one code corpus per scope, counted once
                seen_dyn.add((scope, unused_dir))
                for k in dyn_total:
                    dyn_total[k] += rep.dyn_sites.get(k, 0)
            n_sets += 1
            langs = sorted({t.lang for t in targets if t.lang})
            scope_langs |= set(langs)
            sets.append({"scope": scope, "module": module, "source": os.path.relpath(src.path), "source_lang": src.lang,
                         "source_keys": _source_key_count(src),
                         "targets": [{"file": os.path.relpath(t.path), "lang": t.lang, "keys": len(t.entries)} for t in targets]})
        ctx_dict = _context_dict(ctx, args, profile_used or "localazy", mode_used or "on")
        scopes.append({"scope": scope, "localazy_json": os.path.relpath(cfg), "sets": n_sets, "languages": sorted(scope_langs),
                       "profile": profile_used or args.profile or "localazy",
                       **({"context": ctx_dict} if ctx_dict else {})})
    for sc in scopes:
        pass
    if not sets:
        for sk in skipped_sets:
            print("error: %s: %s" % (sk["scope"], sk["reason"]), file=sys.stderr)
        print("error: no catalog set found (does upload.files match files on disk?)", file=sys.stderr)
        return 2
    for sk in skipped_sets:
        items.append({"id": "catalog-set-skipped", "severity": "warning", "file": sk.get("source") or sk["scope"], "line": None,
                      "key": None, "lang": None, "message": "set not linted: %s" % sk["reason"], "scope": sk["scope"],
                      "module": sk.get("module")})
    items = _sorted(items)
    sev = Counter(f["severity"] for f in items)
    by_id = Counter(f["id"] for f in items)
    # per-language summary: target files, findings by severity, missing keys, source-key denominator, absent catalogs
    lang_of_file = {}
    for st in sets:
        for t in st["targets"]:
            lang_of_file[t["file"]] = t["lang"] or "?"

    def new_lang():
        return {"files": 0, "keys": 0, "error": 0, "warning": 0, "info": 0, "missing": 0, "identical": 0,
                "source_keys": 0, "absent_files": 0, "absent_keys": 0}
    by_lang = OrderedDict()
    for st in sets:
        for t in st["targets"]:
            d = by_lang.setdefault(t["lang"] or "?", new_lang())
            d["files"] += 1
            d["keys"] += t["keys"]
    for f in items:
        lg = lang_of_file.get(os.path.relpath(f["file"]) if os.path.isabs(f["file"]) else f["file"]) or (
            "(source files)" if f["file"] in source_files else (f.get("lang") or "?"))
        d = by_lang.setdefault(lg, new_lang())
        d[f["severity"]] += 1
        if f["id"] == "identical-to-source":
            d["identical"] += f.get("count", 1)
    for r in missing_all:
        by_lang.setdefault(r["lang"] or "?", new_lang())["missing"] += r["missing"]
    # denominator: every set of a scope that has the language owes it one catalog; a set without that language's file is absent
    absent = []
    scope_lang = {sc["scope"]: sc["languages"] for sc in scopes}
    for st in sets:
        have = {t["lang"] for t in st["targets"]}
        for lg in scope_lang.get(st["scope"], []):
            d = by_lang.setdefault(lg, new_lang())
            d["source_keys"] += st["source_keys"]
            if lg not in have and st["source_keys"]:
                d["absent_files"] += 1
                d["absent_keys"] += st["source_keys"]
                absent.append({"scope": st["scope"], "module": st["module"], "lang": lg, "source": st["source"],
                               "source_keys": st["source_keys"]})
    for lg, d in by_lang.items():
        d["missing_total"] = d["missing"] + d["absent_keys"]
        d["covered_pct"] = round(100.0 * (d["source_keys"] - d["missing_total"]) / d["source_keys"], 1) if d["source_keys"] else 100.0
    by_scope = OrderedDict()
    for st in sets:
        d = by_scope.setdefault(st["scope"], {"sets": 0, "error": 0, "warning": 0, "info": 0})
        d["sets"] += 1
    for f in items:
        by_scope.setdefault(f["scope"], {"sets": 0, "error": 0, "warning": 0, "info": 0})[f["severity"]] += 1
    nt = name_these(items, leaks, html_list)
    counts = compute_counts(items, leaks, html_list, dyn_total if args.unused else None, absent)
    code_dir = None
    also = also_run(None, code_dir, bool(args.unused), ".", args.config or ".")
    shown = [f for f in items if _sev_ok(f, args)]
    result = {
        "tool": "i18n-lint-catalogs", "version": 1, "mode": "config-all",
        "config": [os.path.relpath(c) for c in configs],
        "scopes": scopes, "sets": sets,
        "summary": {"error": sev.get("error", 0), "warning": sev.get("warning", 0), "info": sev.get("info", 0),
                    "sets": len(sets), "by_id": dict(sorted(by_id.items())), "by_scope": by_scope,
                    "by_language": OrderedDict(sorted(by_lang.items())), "counts": counts},
    }
    if nt:
        result["name_these"] = nt
    result["findings"] = shown
    result["missing_keys"] = missing_all
    if absent:
        result["absent_files"] = absent
    if skipped_sets:
        result["skipped_sets"] = skipped_sets
    if notes:
        result["notes"] = notes
    result["also_run"] = also
    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("linted %d catalog set(s) from %s: %s" % (len(sets), ", ".join(result["config"]),
              "; ".join("%s: %d set(s), %d language(s)" % (sc["scope"], sc["sets"], len(sc["languages"])) for sc in scopes)))
        for sc in scopes:
            if "context" in sc:
                print("%s %s" % (sc["scope"], _context_line(sc["context"], sc["profile"])))
        print("%d error(s), %d warning(s), %d info across %d set(s)" % (sev.get("error", 0), sev.get("warning", 0), sev.get("info", 0), len(sets)))
        print_name_these(nt, None if args.details else 5)
        print_languages(by_lang)
        print("tag-related: %d (%d html-in-translation, %d x-id leak value(s), %d other)" % (
            counts["tag_related"], counts["html_in_translation"], counts["xliff_tag_leak_values"], counts["tag_related_other"]))
        if args.details:
            cur = None
            for f in sorted(shown, key=lambda f: (f["scope"], f.get("module") or "", SEV_RANK[f["severity"]], f["file"], f["line"] or 0, f["key"] or "", f["id"])):
                if (f["scope"], f.get("module")) != cur:
                    cur = (f["scope"], f.get("module"))
                    print("== %s :: %s" % cur)
                print(_finding_line(f))
        else:
            print_rule_summary(shown, nt)
        for n in notes:
            print("note: " + n)
        for sk in skipped_sets:
            print("skipped set: %s %s: %s" % (sk["scope"], sk.get("module") or "", sk["reason"]))
        for sc, d in by_scope.items():
            print("scope %s: %d set(s), %d error(s), %d warning(s), %d info" % (sc, d["sets"], d["error"], d["warning"], d["info"]))
        if not args.details:
            print("(summary; `--details` prints every finding, `--severity error|warning|info` filters; JSON has everything)")
        print("also run:")
        for c in also:
            print("  " + c)
    limit = SEV_RANK[args.fail_on]
    return 1 if any(SEV_RANK[f["severity"]] <= limit for f in items) else 0


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.no_config and (args.all or args.config is not None):
        ap.error("--no-config reads no translation-tool config: drop --all and --config, and give --source and --targets")
    if args.all:
        return main_all(args, ap)
    if not args.source and not args.targets:
        ap.error("give --source and/or --targets (or --config localazy.json --all)")
    if args.targets:                                  # --targets may be repeated and takes several values each time
        args.targets = [p for group in args.targets for p in group]
    try:
        res = lint_set(args, args.source, args.targets, config=args.config,
                       unused_dir=args.unused if args.unused != "auto" else None)
    except SetError as exc:
        print("error: %s" % exc.message, file=sys.stderr)
        return exc.code
    src, targets, rep, ctx, profile, mode = res["src"], res["targets"], res["rep"], res["ctx"], res["profile"], res["mode"]
    if args.unused == "auto" and src is not None:
        find_unused(rep, src, os.path.dirname(ctx.localazy_json) if ctx.localazy_json else ".")
    items = rep.items
    missing_table = None
    if args.missing_keys and targets:
        items, missing_table = collapse_missing(items, src, targets)
    if not args.list_identical:
        items = collapse_identical(items)
    items = _sorted(items)
    summary = Counter(f["severity"] for f in items)
    by_id = Counter(f["id"] for f in items)
    nt = name_these(items, rep.leaks, rep.html)
    code_dir = _guess_code_dir(ctx, args.source)
    also = also_run(args.source, code_dir, bool(args.unused), ".", no_config=args.no_config)
    result = {
        "tool": "i18n-lint-catalogs", "version": 1,
        "source": src.path if src else None, "source_lang": src.lang if src else None,
        "targets": [{"file": t.path, "lang": t.lang, "keys": len(t.entries)} for t in targets],
        "summary": {"error": summary.get("error", 0), "warning": summary.get("warning", 0),
                    "info": summary.get("info", 0), "by_id": dict(sorted(by_id.items())),
                    "counts": compute_counts(items, rep.leaks, rep.html, rep.dyn_sites)},
    }
    if nt:
        result["name_these"] = nt
    shown = [f for f in items if _sev_ok(f, args)]
    result["findings"] = shown
    if profile != "cldr":
        result["profile"] = profile
    cd = _context_dict(ctx, args, profile, mode)
    if cd:
        result["context"] = cd
    if missing_table is not None:
        result["missing_keys"] = missing_table
    if rep.leaks:
        result["tag_leaks"] = sorted(rep.leaks, key=lambda x: (x["file"], x["key"] or ""))
    if rep.notes:
        result["notes"] = rep.notes
    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        if "context" in result:
            print(_context_line(result["context"], profile))
        print_name_these(nt, None if args.details else 5)
        if args.details:
            for f in shown:
                print(_finding_line(f))
        else:
            print_rule_summary(shown, nt)
        if missing_table:
            print("missing keys per target:")
            for r in missing_table:
                print("  %s (%s): %d missing, %d extra, %d empty of %d source keys (%s%% covered)" % (
                    r["file"], r["lang"], r["missing"], r["extra"], r["empty"], r["source_keys"], r["covered_pct"]))
        if rep.leaks:
            nmark = sum(x.get("markers", 1) for x in rep.leaks)
            print("translation-tool tag leaks (`<x id=...>`): %d value(s)%s: %s" % (
                len(rep.leaks), (" holding %d markers" % nmark) if nmark != len(rep.leaks) else "",
                "; ".join("%s [%s] %s" % (x["key"], x["lang"], x["file"]) for x in result["tag_leaks"][:10])))
        for n in rep.notes:
            print("note: " + n)
        print("%d error(s), %d warning(s), %d info" % (summary.get("error", 0), summary.get("warning", 0), summary.get("info", 0)))
        if not args.details and len(items) > 5:
            print("(summary; `--details` prints every finding, `--severity error|warning|info` filters; JSON has everything)")
        print("also run:")
        for c in also:
            print("  " + c)
    limit = SEV_RANK[args.fail_on]
    return 1 if any(SEV_RANK[f["severity"]] <= limit for f in items) else 0


def collapse_missing(items, src, targets):
    """--missing-keys: one key-missing finding per target file (count, first keys) and a per-target table."""
    per = OrderedDict()
    for f in items:
        if f["id"] == "key-missing":
            per.setdefault(f["file"], {"lang": f["lang"], "keys": []})["keys"].append(f["key"])
    keep = [f for f in items if f["id"] != "key-missing"]
    total = _source_key_count(src)
    table = []
    for t in targets:
        d = per.get(t.path, {"lang": t.lang, "keys": []})
        miss = len(d["keys"])
        extra = sum(1 for f in items if f["id"] == "key-extra" and f["file"] == t.path)
        empty = sum(1 for f in items if f["id"] == "value-empty" and f["file"] == t.path)
        table.append({"file": t.path, "lang": t.lang, "source_keys": total, "missing": miss, "extra": extra, "empty": empty,
                      "covered_pct": round(100.0 * (total - miss) / total, 1) if total else 100.0})
        if miss:
            keep.append({"id": "key-missing", "severity": "error", "file": t.path, "line": None, "key": None, "lang": t.lang,
                         "message": "%d of %d source keys are missing in this file (%s%% covered); first: %s" % (
                             miss, total, table[-1]["covered_pct"], ", ".join(d["keys"][:8])),
                         "count": miss, "sample": d["keys"][:20]})
    return keep, table


if __name__ == "__main__":
    sys.exit(main())
