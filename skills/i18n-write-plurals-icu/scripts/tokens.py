#!/usr/bin/env python3
# Canonical file: shared/tokens.py. Copies are written by tools/sync_shared.py. Never edit a copy.
"""Message tokenizer: splits a translatable string into text and non-text parts.

Canonical copy: shared/tokens.py. Identical copies live in the skills that import it
(skills are self-contained when installed); tools/sync_shared.py --check fails on drift.

parse(text, escapes=False) -> Parsed(segs, blocks, mode, error)

Seg kinds (Seg.text always concatenates back to the exact input):
  text      translatable prose
  arg       ICU/MessageFormat argument {name} {0} {n, number, integer}   (name set)
  syntax    ICU structure: "{n, plural, one {" , "} other {", "}"
  hash      '#' inside an ICU plural branch
  quote     ICU quoted literal  '{'  (kept verbatim)
  mustache  {{name}}  (i18next, Handlebars, Vue-i18n named; a Handlebars partial `{{> partial}}` too)
  ruby      %{name}
  pyfmt     %(name)s
  printf    %s %d %1$s %.2f %@ %ld
  dollar    ${name}
  ios_plural  %#@name@  (iOS stringsdict variable reference)
  percent   %name%  (Neon, JS, Windows style; needs 2+ name characters and no `%%` after it)
  chrome    $NAME$  (Chrome/Mozilla extension messages)
  dollarvar $name   (shell-like; not $5 or ${...} or $t(...))
  atat      @@name@@
  ejs       <% code %>  <%= value %>
  colon     :name   (Laravel; 2+ name characters, never after a letter, digit, ':', '/', '.' or '@',
                     so 10:30, host:8080, http://x and std::string are not placeholders)
  nest      $t(key)  (i18next nesting)
  tag       <b> </b> <br/> <0> </0> <a href="..">
  url       https://host:8080/x  www.example.com  user@example.com  (protected text, never altered; not a
            placeholder, so a translator may change it and the lint does not compare it)
  entity    &amp; &#8364;
  escape    backslash escapes (only when escapes=True)

mode: 'icu' (full ICU parse OK), 'mustache' ({{x}} style, regex scan), or
'regex' (ICU parse failed, `error` says why; arguments inside plural/select
blocks are then not recognised).

ICU apostrophe handling follows ICU4J's default DOUBLE_OPTIONAL: an apostrophe
only starts a quote when directly followed by { or } (or # | inside plural);
two apostrophes are a literal apostrophe.
"""
import sys
sys.dont_write_bytecode = True
import re
from collections import namedtuple

Seg = namedtuple("Seg", "kind text name")
Block = namedtuple("Block", "arg type selectors offset")
Parsed = namedtuple("Parsed", "segs blocks mode error")

PLURAL_TYPES = ("plural", "selectordinal")
OPAQUE_TYPES = ("number", "date", "time", "spellout", "ordinal", "duration", "choice")

_PRINTF = (r"(?<![A-Za-z0-9%])%(?:(\d+)\$)?[-+0#]*(?:\d+|\*)?(?:\.(?:\d+|\*))?"
           r"(?:hh|h|ll|l|L|z|j|t)?[diouxXeEfFgGaAcspn@]")
_RULES = [
    ("url", r"(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>\"'(){}\[\]]*[^\s<>\"'(){}\[\].,;:!?]"
            r"|(?<![\w.@/])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"),
    ("mustache", r"\{\{\s*([^{}]+?)\s*\}\}"),
    ("ruby", r"%\{([A-Za-z0-9_]+)\}"),
    ("pyfmt", r"%\(([A-Za-z0-9_]+)\)[-+#0]*\d*(?:\.\d+)?[sdifrx]"),
    ("dollar", r"\$\{([A-Za-z_][\w.]*)\}"),
    ("nest", r"\$t\([^()]*\)"),
    ("ios_plural", r"%#@([A-Za-z0-9_.]+)@"),
    ("percent", r"(?<![%\w])%([A-Za-z_][A-Za-z0-9_.]+)%(?!%)"),
    ("chrome", r"\$([A-Za-z_][A-Za-z0-9_]*)\$"),
    ("dollarvar", r"(?<![\w$])\$([A-Za-z_][A-Za-z0-9_]*)"),
    ("atat", r"@@([A-Za-z0-9_.\-]+)@@"),
    ("ejs", r"<%[-=_#]?.*?[-_]?%>"),
    ("colon", r"(?<![\w:/.@])(?<!\w:):([A-Za-z_][A-Za-z0-9_]+)"),
    ("tag", r"</?[A-Za-z][A-Za-z0-9:_-]*(?:\s+[^<>]*?)?/?>|</?\d+\s*/?>|<!--.*?-->"),
    ("entity", r"&(?:#\d+|#[xX][0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]*);"),
    ("printf", _PRINTF),
]
_ESCAPE = ("escape", r"\\(?:u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|x[0-9A-Fa-f]{2}|.)")
_SIMPLE_ARG = ("arg", r"\{\s*([A-Za-z0-9_.\-]+)\s*(?:,[^{}]*)?\}")
_HASH = ("hash", r"#")


def _compile(extra):
    rules = list(_RULES) + list(extra)
    return rules, re.compile("|".join("(?P<%s>%s)" % (k, p) for k, p in rules), re.S)


_SCANNERS = {}


def _scanner(escapes, simple_braces, in_plural):
    key = (escapes, simple_braces, in_plural)
    if key not in _SCANNERS:
        extra = []
        if escapes:
            extra.append(_ESCAPE)
        if simple_braces:
            extra.insert(0, _SIMPLE_ARG)
        if in_plural:
            extra.append(_HASH)
        rules, rx = _compile(extra)
        _SCANNERS[key] = (rules, rx)
    return _SCANNERS[key]


_INNER = {k: re.compile(p, re.S) for k, p in _RULES}


def _name_of(kind, m):
    if kind == "mustache":
        return m.group(0)[2:-2].split(",")[0].strip()
    if kind == "arg":
        return m.group(0)[1:-1].split(",")[0].strip()
    if kind in ("ruby", "pyfmt", "dollar", "ios_plural", "percent", "chrome", "dollarvar", "atat", "colon"):
        inner = _INNER[kind].fullmatch(m.group(0))     # bare name, without the syntax characters around it
        if inner:
            for g in inner.groups():
                if g:
                    return g
    return None


def scan_plain(text, escapes=False, simple_braces=False, in_plural=False):
    """Split text that contains no ICU braces into segments."""
    if not text:
        return []
    rules, rx = _scanner(escapes, simple_braces, in_plural)
    out, pos = [], 0
    for m in rx.finditer(text):
        kind = m.lastgroup
        if m.start() > pos:
            out.append(Seg("text", text[pos:m.start()], None))
        out.append(Seg(kind, m.group(0), _name_of(kind, m)))
        pos = m.end()
    if pos < len(text):
        out.append(Seg("text", text[pos:], None))
    return out


class _ICUError(Exception):
    pass


_NAME_END = " \t\r\n,{}"
_BRACE_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:_-]*(?:\s+(?:\"[^\"]*\"|'[^']*'|[^<>\"'])*)?>")
def _brace_tag(t, i):
    m = _BRACE_TAG.match(t, i)
    return m if m and "{" in m.group(0) else None


_ATTR_PH = re.compile(r"%\{([A-Za-z0-9_]+)\}|\$\{([A-Za-z_][\w.]*)\}|\{\{\s*([^{}]+?)\s*\}\}|\{\s*([A-Za-z0-9_.\-]+)\s*\}")
_SIGIL_ARG = re.compile(r"[%$]\{[A-Za-z_0-9][\w.]*\}")
_SIGIL_OK = {"%": r"%\{[A-Za-z0-9_]+\}", "$": r"\$\{[A-Za-z_][\w.]*\}"}   # same shapes as the ruby / dollar rules


class _ICU:
    def __init__(self, text, escapes):
        self.t = text
        self.escapes = escapes
        self.segs = []
        self.blocks = []

    def plain(self, buf, in_plural):
        self.segs.extend(scan_plain(buf, self.escapes, False, in_plural))

    def message(self, i, depth, in_plural):
        """Parse a message from i; return index of the closing '}' (depth>0) or len."""
        t, n = self.t, len(self.t)
        buf = []
        while i < n:
            c = t[i]
            if c == "'":
                nxt = t[i + 1] if i + 1 < n else ""
                if nxt == "'":
                    buf.append("''")
                    i += 2
                    continue
                if nxt in ("{", "}") or (in_plural and nxt in ("#", "|")):
                    j = i + 1
                    while True:
                        k = t.find("'", j)
                        if k < 0:
                            raise _ICUError("unterminated quote starting at column %d (an apostrophe "
                                            "directly before a brace starts quoted text in ICU)" % (i + 1))
                        if k + 1 < n and t[k + 1] == "'":
                            j = k + 2
                            continue
                        break
                    self.plain("".join(buf), in_plural)
                    buf = []
                    self.segs.append(Seg("quote", t[i:k + 1], None))
                    i = k + 1
                    continue
                buf.append(c)
                i += 1
            elif c == "<" and _brace_tag(t, i):
                # a tag whose attribute holds a placeholder (`<a href="{url}">`): one tag token, so the tag still pairs
                m = _brace_tag(t, i)
                self.plain("".join(buf), in_plural)
                buf = []
                self.segs.append(Seg("tag", m.group(0), None))
                i = m.end()
            elif c == "{":
                if buf and buf[-1] in ("%", "$"):
                    # `%{name}` (Ruby, i18n-js) and `${name}` (JS templates): one token, like the regex scanner
                    m = _SIGIL_ARG.match(t, i - 1)
                    if m and re.fullmatch(_SIGIL_OK[buf[-1]], m.group(0)):
                        buf.pop()
                        self.plain("".join(buf), in_plural)
                        buf = []
                        self.segs.extend(scan_plain(m.group(0), self.escapes, False, in_plural))
                        i = m.end()
                        continue
                self.plain("".join(buf), in_plural)
                buf = []
                i = self.argument(i, depth, in_plural)
            elif c == "}":
                if depth == 0:
                    raise _ICUError("unmatched '}' at column %d" % (i + 1))
                self.plain("".join(buf), in_plural)
                return i
            else:
                buf.append(c)
                i += 1
        if depth > 0:
            raise _ICUError("unclosed '{' (message ends inside an argument)")
        self.plain("".join(buf), in_plural)
        return i

    def skip_ws(self, i):
        while i < len(self.t) and self.t[i] in " \t\r\n":
            i += 1
        return i

    def argument(self, i, depth, in_plural):
        t, n = self.t, len(self.t)
        start = i
        j = self.skip_ws(i + 1)
        k = j
        while k < n and t[k] not in _NAME_END:
            k += 1
        name = t[j:k]
        if not name:
            raise _ICUError("empty argument name at column %d" % (i + 1))
        k = self.skip_ws(k)
        if k >= n:
            raise _ICUError("unclosed '{' at column %d" % (start + 1))
        if t[k] == "}":
            self.segs.append(Seg("arg", t[start:k + 1], name))
            return k + 1
        if t[k] != ",":
            raise _ICUError("unexpected %r after argument name at column %d" % (t[k], k + 1))
        k = self.skip_ws(k + 1)
        e = k
        while e < n and t[e] not in " \t\r\n,}":
            e += 1
        typ = t[k:e]
        e = self.skip_ws(e)
        if typ in OPAQUE_TYPES:
            depth_b, m = 1, start + 1
            while m < n and depth_b:
                if t[m] == "{":
                    depth_b += 1
                elif t[m] == "}":
                    depth_b -= 1
                m += 1
            if depth_b:
                raise _ICUError("unclosed '{' at column %d" % (start + 1))
            self.segs.append(Seg("arg", t[start:m], name))
            return m
        if typ not in PLURAL_TYPES + ("select",):
            raise _ICUError("unknown argument type %r at column %d" % (typ, k + 1))
        if e >= n or t[e] != ",":
            raise _ICUError("expected ',' after %r at column %d" % (typ, e + 1))
        is_plural = typ in PLURAL_TYPES
        sels, offset = [], 0
        syn = start
        p = self.skip_ws(e + 1)
        while True:
            if p >= n:
                raise _ICUError("unclosed '{' at column %d" % (start + 1))
            if t[p] == "}":
                self.segs.append(Seg("syntax", t[syn:p + 1], None))
                self.blocks.append(Block(name, typ, tuple(sels), offset))
                return p + 1
            q = p
            while q < n and t[q] not in " \t\r\n{}":
                q += 1
            sel = t[p:q]
            if not sel:
                raise _ICUError("missing selector at column %d" % (p + 1))
            if is_plural and sel.startswith("offset:"):
                try:
                    offset = int(sel[7:])
                except ValueError:
                    raise _ICUError("bad offset %r at column %d" % (sel, p + 1))
                p = self.skip_ws(q)
                continue
            sels.append(sel)
            q = self.skip_ws(q)
            if q >= n or t[q] != "{":
                raise _ICUError("expected '{' after selector %r at column %d" % (sel, q + 1))
            self.segs.append(Seg("syntax", t[syn:q + 1], None))
            end = self.message(q + 1, depth + 1, is_plural or in_plural)
            syn = end          # the branch's closing '}' starts the next syntax chunk
            p = self.skip_ws(end + 1)


_MUSTACHE = re.compile(r"\{\{\s*[^{}]+?\s*\}\}")


def parse(text, escapes=False):
    if _MUSTACHE.search(text):
        return Parsed(scan_plain(text, escapes, simple_braces=True), (), "mustache", None)
    p = _ICU(text, escapes)
    try:
        p.message(0, 0, False)
        segs = p.segs
        assert "".join(s.text for s in segs) == text, "tokenizer lost text"
        return Parsed(segs, tuple(p.blocks), "icu", None)
    except _ICUError as exc:
        return Parsed(scan_plain(text, escapes, simple_braces=True), (), "regex", str(exc))
    except AssertionError as exc:       # pragma: no cover - defensive
        return Parsed(scan_plain(text, escapes, simple_braces=True), (), "regex", str(exc))


def placeholder_keys(parsed):
    """Canonical comparison keys for placeholders (not tags)."""
    out = ["arg:%s" % b.arg for b in parsed.blocks]
    for s in parsed.segs:
        if s.kind in ("arg", "mustache", "ruby", "pyfmt", "dollar", "ios_plural", "percent", "chrome", "dollarvar",
                      "atat", "colon"):
            out.append("%s:%s" % (s.kind, s.name))
        elif s.kind == "tag" and "{" in s.text:        # placeholders inside attributes (`<a href="{url}">`)
            for m in _ATTR_PH.finditer(s.text):
                kind = ("ruby", "dollar", "mustache", "arg")[[i for i, g in enumerate(m.groups()) if g][0]]
                out.append("%s:%s" % (kind, [g for g in m.groups() if g][0]))
        elif s.kind == "ejs":
            out.append("ejs:" + s.text)
        elif s.kind == "printf":
            out.append("printf:" + s.text)
        elif s.kind == "nest":
            out.append("nest:" + s.text)
    return out


_VOID = {"br", "hr", "img", "input", "wbr", "meta", "link", "col", "area", "base", "source"}


def tag_events(parsed):
    """[(event, name)] with event in open|close|self for HTML-ish/numbered tags.

    Localazy's own rule (read in its code): a bracketed word is a tag only if it has an end
    tag in the same string, is void or self-closing (br hr img input wbr), or carries an attribute (`=`).
    So a literal `<Enter>` in prose is text, not a tag; numbered tags (`<0>`) always count.
    """
    raw = []
    for s in parsed.segs:
        if s.kind != "tag" or s.text.startswith("<!--"):
            continue
        m = re.match(r"<(/?)\s*([A-Za-z0-9:_-]+)", s.text)
        if not m:
            continue
        close, name = m.group(1), re.sub(r"^ns\d+:", "", m.group(2).lower())
        if close:
            raw.append(("close", name, True))
        elif s.text.rstrip().endswith("/>") or name in _VOID:
            raw.append(("self", name, True))
        else:
            numbered = name.isdigit()
            raw.append(("open", name, numbered or "=" in s.text))
    closed = {n for ev, n, _ in raw if ev == "close"}
    return [(ev, n) for ev, n, sure in raw if ev != "open" or sure or n in closed]


def tags_balanced(events):
    stack = []
    for ev, name in events:
        if ev == "open":
            stack.append(name)
        elif ev == "close":
            if not stack or stack.pop() != name:
                return False
    return not stack


def text_only(parsed):
    return "".join(s.text for s in parsed.segs if s.kind == "text")


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        r = parse(arg, escapes=True)
        print(r.mode, r.error or "")
        for s in r.segs:
            print("  %-8s %r %s" % (s.kind, s.text, s.name or ""))
