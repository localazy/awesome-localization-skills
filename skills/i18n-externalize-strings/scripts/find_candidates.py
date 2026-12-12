#!/usr/bin/env python3
"""Find hard-coded user-facing strings in JSX/TSX, Vue, Svelte, HTML/Angular templates and plain JS/TS.
Stdlib only. Heuristic and regex based: it proposes candidates, a human or agent confirms them.

Detected: text nodes between tags, user-facing attributes (placeholder, title, alt, aria-label, label,
tooltip), string arguments of alert/confirm/prompt/toast/notify-style calls (also React state setters such as
setErr('...') / setErrorMessage / setStatus), and message-like object
properties (title, label, message, text, description, blurb, caption, hint, summary ...). Already-translated text ({t('x')}, {{ $t('x') }},
v-t, i18n attributes, [attr] bindings), comments, <script>/<style>/<code>/<pre> bodies, classes, urls and
identifiers are skipped. Add `i18n-ignore` on a line to skip it.

Exit codes: 0 no candidates, 1 candidates found, 2 usage error, 3 unsupported file type given explicitly.
"""
import argparse
import json
import os
import re
import sys
sys.dont_write_bytecode = True

EXTS = {".jsx", ".tsx", ".js", ".ts", ".mjs", ".vue", ".svelte", ".html", ".htm"}
SKIP_DIRS = {"node_modules", "dist", "build", ".git", ".next", ".nuxt", "coverage", "vendor"}
TEST_RE = re.compile(r"\.(test|spec|stories)\.[a-z]+$")
ATTRS = ("placeholder", "title", "alt", "aria-label", "aria-description", "label", "tooltip")
SKIP_TAGS = {"script", "style", "code", "pre", "kbd", "samp", "svg", "path", "textarea"}
TRANSLATED_ATTR = re.compile(r"(?<![\w])(i18n|v-t|v-text|v-html|translate|data-i18n|x-text|\$t)(?![\w])")
INLINE_TAGS = {"a", "b", "strong", "i", "em", "u", "mark", "small", "span", "code", "abbr", "sub", "sup", "Link"}
SIMPLE_EXPR = re.compile(r"[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)*")
LETTER = re.compile(r"[^\W\d_]", re.UNICODE)

TEXT_RE = re.compile(r">([^<>]+)<")
ATTR_RE = re.compile(r"(?<![\[:@\w.-])(" + "|".join(re.escape(a) for a in ATTRS) +
                     r")\s*=\s*(?:\"([^\"{}]*)\"|'([^'{}]*)')")
STR = r"(\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"
CALL_RE = re.compile(r"(?:(?<![\w.$])|(?<=window\.))(alert|confirm|prompt|toast(?:\.\w+)?|notify|showToast|showMessage|"
                     r"message\.(?:success|error|info|warning)|"
                     r"set\w*?(?:Err|Error|Message|Msg|Status|Notice|Notification|Warning|Toast|Feedback|Hint)\w*)\s*\(\s*" + STR)
ASSIGN_RE = re.compile(r"(?<![\w$.])((?:this\.)?(?:err|error|errorMessage|errorText|message|msg|status|statusText|notice|warning|feedback|hint)\w*(?:\.value)?)\s*=\s*" + STR)
PROP_RE = re.compile(r"(?<![\w$.])(title|label|message|placeholder|text|description|tooltip|heading|subtitle|"
                     r"errorMessage|helperText|blurb|caption|hint|summary|tagline|subheading|cta|emptyText|buttonText|buttonLabel)\s*:\s*" + STR)
WRAP_RE = re.compile(r"(?:\$t|\bt|\.t|translate|formatMessage|gettext|_)\s*\(\s*$")


def blank(text, regex, flags=0, group=0):
    """Replace matches with spaces, keeping newlines so offsets and line numbers stay valid."""
    def sub(m):
        s = m.group(group)
        a = m.start(group) - m.start(0)
        body = re.sub(r"[^\n]", " ", s)
        return m.group(0)[:a] + body + m.group(0)[a + len(s):]
    return re.sub(regex, sub, text, flags=flags)


def strip_comments(text, html=True):
    text = blank(text, r"/\*.*?\*/", re.S)
    text = blank(text, r"(?<![:\"'\w/])//[^\n]*")
    if html:
        text = blank(text, r"<!--.*?-->", re.S)
    return text


def only_blocks(text, tag):
    """Keep only the inside of <tag>...</tag>; blank everything else."""
    keep = [(m.start(1), m.end(1)) for m in re.finditer(rf"<{tag}\b[^>]*>(.*?)</{tag}>", text, re.S | re.I)]
    out = list(re.sub(r"[^\n]", " ", text))
    for a, b in keep:
        out[a:b] = text[a:b]
    return "".join(out)


def drop_blocks(text, tags):
    for t in tags:
        text = blank(text, rf"<{t}\b[^>]*>(.*?)</{t}>", re.S | re.I, group=1)
    return text


def split_exprs(raw):
    """Split raw text into literal text and expressions: {x}, {{ x }}, ${x}. Braces may nest."""
    parts, i, buf = [], 0, []
    while i < len(raw):
        ch = raw[i]
        if ch == "{" or (ch == "$" and raw[i + 1:i + 2] == "{"):
            j = i + (1 if ch == "$" else 0)
            depth, k = 0, j
            while k < len(raw):
                depth += raw[k] == "{"
                depth -= raw[k] == "}"
                k += 1
                if depth == 0:
                    break
            if depth == 0:
                inner = raw[j + 1:k - 1].strip()
                if inner.startswith("{") and inner.endswith("}"):  # {{ expr }} (Vue, Angular)
                    inner = inner[1:-1].strip()
                parts.append(("lit", "".join(buf)))
                buf = []
                parts.append(("expr", inner))
                i = k
                continue
        buf.append(ch)
        i += 1
    parts.append(("lit", "".join(buf)))
    return parts


def norm(raw):
    """Return (text with {name} placeholders, placeholder names)."""
    names, out = [], []
    norm.complex = []
    for kind, val in split_exprs(raw):
        if kind == "lit":
            out.append(val)
            continue
        lm = re.fullmatch(r"""\s*(['"])((?:(?!\1).)*)\1\s*""", val)
        if lm:   # {' '} or {"text"}: a string literal in braces is text, not a value
            out.append(lm.group(2))
            continue
        if not SIMPLE_EXPR.fullmatch(val.split("|")[0].strip()):
            norm.complex.append(val.strip())
        ids = re.findall(r"[A-Za-z_$][\w$]*", re.sub(r"'[^']*'|\"[^\"]*\"", " ", val.split("|")[0]))
        # last identifier of the first argument-free expression, e.g. user.firstName -> firstName
        name = ids[-1] if ids else "value"
        base, n = name, 1
        while name in names:
            n += 1
            name = f"{base}{n}"
        names.append(name)
        out.append("{" + name + "}")
    return re.sub(r"\s+", " ", "".join(out)).strip(), names


def has_words(text):
    lit = "".join(v for k, v in split_exprs(re.sub(r"&#?\w+;", " ", text)) if k == "lit")
    return len(LETTER.findall(lit)) >= 2


def lineno(text, pos):
    return text.count("\n", 0, pos) + 1


def line_text(text, pos):
    a = text.rfind("\n", 0, pos) + 1
    b = text.find("\n", pos)
    return text[a:b if b != -1 else len(text)]


def looks_like_code(text, m, raw):
    """A `>...<` span that is really JavaScript: a TS generic or arrow `=>` closing before it, a call `f(`, a leading
    `)` or `}`, unbalanced braces, or a `{{ ... }}` / `{ ... }` expression that contains the `>`."""
    before = text[max(0, m.start() - 1):m.start() + 1]
    if before[:1] in ("=", "-") and before[1:] == ">":      # => and ->
        return True
    stripped = raw.strip()
    if re.fullmatch(r"%[\w.-]+%", stripped):   # %sveltekit.head%: a framework slot
        return True
    if stripped[:1] == "," or re.fullmatch(r"[,\s\w]*:", stripped):   # `, privacy:` between JSX values of an object
        return True
    lit = "".join(v for k, v in split_exprs(raw) if k == "lit")
    if stripped[:1] in (")", "}", "]") or re.search(r"[\w\]]\(", lit) or re.search(r"\)\s*[:?]|\)\.", lit):
        return True
    if "{" in lit or "}" in lit:
        return True
    head = text[:m.start()]
    line_start = head.rfind("\n") + 1
    line = head[line_start:]
    # inside an open {{ ... }} or { ... } of the same line (the `>` belongs to an expression)
    if line.count("{{") > line.count("}}"):
        return True
    return False


STRLIT = r"""(?:'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")"""
TERNARY_RE = re.compile(r"\?\s*(" + STRLIT + r")\s*:\s*(" + STRLIT + r")")


def ternary_words(raw):
    """String pairs of `cond ? 'message' : 'messages'` inside {...} / {{ ... }} of a text node."""
    pairs = []
    for kind, val in split_exprs(raw):
        if kind != "expr":
            continue
        for m in TERNARY_RE.finditer(val):
            a, b = m.group(1)[1:-1], m.group(2)[1:-1]
            if LETTER.search(a + b):
                pairs.append([a, b])
    return pairs


def expression_text_candidates(raw, start):
    """Sentences hidden in expressions of a text node: `{'Showing ' + n + ' of 50'}` and `{`Updated ${d} by ${u}`}`."""
    found = []
    for kind, val in split_exprs(raw):
        if kind != "expr" or TERNARY_RE.search(val):
            continue
        parts = None
        if re.fullmatch(r"\s*`(?:\\.|[^`\\])*`\s*", val) and "${" in val:
            parts = re.sub(r"\$\{([^{}]*)\}", lambda m: "{" + (re.findall(r"[A-Za-z_$][\w$]*", m.group(1)) or ["value"])[-1] + "}", val.strip()[1:-1])
        elif re.fullmatch(r"\s*" + STRLIT + r"(?:\s*\+\s*(?:" + STRLIT + r"|[A-Za-z_$][\w$.?]*(?:\([^()]*\))?))+\s*", val) or \
                re.fullmatch(r"\s*[A-Za-z_$][\w$.]*\s*(?:\+\s*(?:" + STRLIT + r"|[A-Za-z_$][\w$.]*)\s*)+", val) and re.search(STRLIT, val):
            out = []
            for tok in re.split(r"\s*\+\s*(?=(?:[^'\"]*['\"][^'\"]*['\"])*[^'\"]*$)", val.strip()):
                if re.fullmatch(STRLIT, tok):
                    out.append(tok[1:-1])
                else:
                    out.append("{" + (re.findall(r"[A-Za-z_$][\w$]*", tok) or ["value"])[-1] + "}")
            parts = "".join(out)
        if parts and len(LETTER.findall(re.sub(r"\{[^{}]*\}", "", parts))) >= 2:
            value = re.sub(r"\s+", " ", parts).strip()
            names = re.findall(r"\{([^{}]+)\}", value)
            found.append({"pos": start, "kind": "concat", "hint": "expression", "text": value, "placeholders": names,
                          "confidence": "high", "concatenated_sentence": True})
    return found


def scan_template(text, orig, kind_ok=True):
    out = []
    for m in TEXT_RE.finditer(text):
        raw = m.group(1)
        if not raw.strip():
            continue
        start = m.start(1) + (len(raw) - len(raw.lstrip()))
        lt = text.rfind("<", 0, m.start())
        tag_src = text[lt:m.start() + 1] if lt != -1 else ""
        tagm = re.match(r"<(/?)([A-Za-z][\w.:-]*)", tag_src)
        tag = tagm.group(2).lower() if tagm else ""
        if tagm and not tagm.group(1) and tag in SKIP_TAGS:
            continue
        if TRANSLATED_ATTR.search(tag_src):
            continue
        lit_only = "".join(v for k, v in split_exprs(raw) if k == "lit")   # operators inside {...} are expressions, not leaked code
        if any(x in lit_only for x in ("=>", "&&", "||", ";", "?.")) or re.search(r"\s\?\s", lit_only):
            continue
        if looks_like_code(text, m, raw):
            continue
        if not has_words(raw):
            if "i18n-ignore" not in line_text(orig, start):
                out.extend(expression_text_candidates(raw, start))   # {'Showing ' + n + ' items'}: the words sit inside the braces
            continue
        if "i18n-ignore" in line_text(orig, start):
            continue
        value, names = norm(raw)
        cplx = list(norm.complex)
        cand = {"pos": start, "kind": "text", "hint": "" if (tagm and tagm.group(1)) else tag,
                "text": value, "placeholders": names, "confidence": "high"}
        # sentence split around inline markup: the fragments must become ONE message
        before = text[:lt].rstrip() if lt != -1 else ""
        after = text[m.end() - 1:]
        split = False
        if tagm and tagm.group(1) and tag in INLINE_TAGS:            # text right after </a>
            split = True
        elif re.match(r"<(?:%s)\b" % "|".join(INLINE_TAGS), after):     # text right before <a>
            split = True
        elif tagm and not tagm.group(1) and tag in INLINE_TAGS:       # text inside <a> with text around it
            close = re.search(rf"</{re.escape(tagm.group(2))}\s*>\s*(.?)", text[m.end():])
            lead = re.search(r"[>}]([^<>{}]*)$", before)
            prose_before = bool(lead and LETTER.search(lead.group(1)))
            split = prose_before or bool(close and close.group(1) not in ("<", ""))
        if split:
            cand["split_by_markup"] = True
        if cplx:
            cand["complex_expressions"] = cplx
        tern = ternary_words(raw)
        if tern:
            cand["conditional_text"] = tern   # a plural or state faked with ?: inside the sentence
        out.append(cand)
        out.extend(expression_text_candidates(raw, start))
    for m in ATTR_RE.finditer(text):
        if text.rfind("<", 0, m.start()) <= text.rfind(">", 0, m.start()):
            continue  # not inside a tag
        attr = m.group(1)
        val = m.group(2) if m.group(2) is not None else m.group(3)
        tag_src = text[text.rfind("<", 0, m.start()):text.find(">", m.start()) + 1 or None]
        if f"i18n-{attr}" in tag_src or not has_words(val):
            continue
        if "i18n-ignore" in line_text(orig, m.start()):
            continue
        value, names = norm(val)
        out.append({"pos": m.start(2 if m.group(2) is not None else 3), "kind": "attribute", "hint": attr,
                    "text": value, "placeholders": names, "confidence": "high"})
    return out


def unquote(lit):
    q, body = lit[0], lit[1:-1]
    if q == "`":
        return body
    return re.sub(r"\\(.)", lambda m: {"n": " ", "t": " "}.get(m.group(1), m.group(1)), body)


def scan_js(text, orig):
    out = []
    for rx, kind, conf in ((CALL_RE, "js-call", "medium"), (ASSIGN_RE, "js-call", "medium"), (PROP_RE, "js-prop", "low")):
        for m in rx.finditer(text):
            raw = unquote(m.group(2))
            if WRAP_RE.search(text[max(0, m.start() - 12):m.start()]):
                continue
            if not has_words(raw):
                continue
            if kind == "js-prop" and " " not in raw.strip() and not raw.strip()[:1].isupper():
                continue  # lowercase single token: an enum or identifier, not prose
            if re.fullmatch(r"[\w./:#@?&=%-]+", raw) and " " not in raw and kind == "js-call" and (raw.islower() or re.search(r"[.:/_]", raw)):
                continue   # a key such as newsletter:errors.invalidEmail, a route or an enum
            if "i18n-ignore" in line_text(orig, m.start()):
                continue
            value, names = norm(raw)
            cand = {"pos": m.start(2), "kind": kind, "hint": m.group(1), "text": value,
                    "placeholders": names, "confidence": conf}
            if norm.complex:
                cand["complex_expressions"] = list(norm.complex)
            out.append(cand)
    return out


def scan_embedded_html(text, orig):
    """HTML inside template literals: an Angular `template: `...``, `el.innerHTML = `...``, lit `html`...``. The literal's
    contents are scanned like a template (everything outside it is blanked, offsets and line numbers stay valid)."""
    out = []
    for m in re.finditer(r"`((?:\\.|[^`\\])*)`", text):
        body = m.group(1)
        if not re.search(r"<[A-Za-z][\w-]*[\s>/]", body):
            continue
        keep = list(re.sub(r"[^\n]", " ", text))
        keep[m.start(1):m.end(1)] = body
        out.extend(scan_template("".join(keep), orig))
    return out


def scan_file(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8") as fh:
        orig = fh.read()
    if ext in (".jsx", ".tsx"):
        t = strip_comments(orig, html=False)
        found = scan_template(t, orig) + scan_js(t, orig)
    elif ext in (".js", ".ts", ".mjs"):
        t = strip_comments(orig, html=False)
        found = scan_js(t, orig) + scan_embedded_html(t, orig)
    elif ext in (".vue", ".svelte"):
        t = strip_comments(orig)
        tpl = drop_blocks(t, ["script", "style"])
        found = scan_template(tpl, orig) + scan_js(only_blocks(t, "script"), orig)
    else:  # html
        t = drop_blocks(strip_comments(orig), ["script", "style"])
        found = scan_template(t, orig)
    for f in found:
        f["file"] = path
        f["line"] = lineno(orig, f["pos"])
    return found


CATALOG_WORDS = {"messages", "message", "i18n", "locales", "locale", "translations", "translation", "lang", "langs", "resources",
                 "strings", "dictionary", "copy", "texts", "labels"}
CATALOG_DIRS = {"locales", "locale", "messages", "translations", "lang", "langs", "l10n"}
LOCALE_STEM = re.compile(r"^[a-z]{2,3}([-_][A-Za-z]{2,4})?$")
CATALOG_NOTES = []


def catalog_like(path):
    """A TS/JS module whose whole job is holding message text (messages.ts, i18n.ts, locales/en.ts) is the catalog,
    not hard-coded UI. Setup code (i18n.client.ts, locale-cookie.ts, lang-service.ts) is still scanned."""
    if os.path.splitext(path)[1].lower() not in (".ts", ".js", ".mjs"):
        return False
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    if stem in CATALOG_WORDS:
        return True
    parent = os.path.basename(os.path.dirname(os.path.normpath(path))).lower()
    return parent in CATALOG_DIRS and bool(LOCALE_STEM.match(stem) or stem in ("index", "messages"))


def collect(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for d, dirs, names in os.walk(p):
                dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
                for n in sorted(names):
                    full = os.path.join(d, n)
                    if os.path.splitext(n)[1].lower() not in EXTS or TEST_RE.search(n):
                        continue
                    if catalog_like(full):
                        CATALOG_NOTES.append(full)   # message text kept in code: it is the catalog, not hard-coded UI
                        continue
                    files.append(full)
        else:
            files.append(p)
    return files


def flat(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).startswith(("@@localazy:", "@meta:")):
                continue
            out.update(flat(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, str):
        out[prefix] = obj
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] + " See the module docstring for scope.")
    ap.add_argument("paths", nargs="+", help="files or directories")
    ap.add_argument("--catalog", help="source catalog JSON; candidates whose text equals a value get existing_key")
    ap.add_argument("--min-confidence", choices=["low", "medium", "high"], default="low")
    ap.add_argument("--format", choices=["json", "text"], default="json")
    a = ap.parse_args(argv)
    values = {}
    if a.catalog:
        try:
            with open(a.catalog, encoding="utf-8") as fh:
                for k, v in flat(json.load(fh)).items():
                    values.setdefault(v, k)
        except (OSError, ValueError) as e:
            print(f"cannot read catalog: {e}", file=sys.stderr)
            return 2
    rank = {"low": 0, "medium": 1, "high": 2}
    cands = []
    missing = [p for p in a.paths if not os.path.exists(p)
               and (os.path.splitext(p)[1].lower() in EXTS or not os.path.splitext(p)[1])]   # an unsupported extension is exit 3 below
    if missing:
        print("no such file or directory: " + ", ".join(missing), file=sys.stderr)
        return 2
    for f in collect(a.paths):
        if os.path.splitext(f)[1].lower() not in EXTS:
            print(f"unsupported file type: {f}", file=sys.stderr)
            return 3
        try:
            cands += scan_file(f)
        except (OSError, UnicodeDecodeError) as e:
            print(f"cannot read {f}: {e}", file=sys.stderr)
            return 2
    for f in CATALOG_NOTES:
        print(f"skipped (looks like a message catalog kept in code, name it explicitly to scan it): {f}", file=sys.stderr)
    cands = [c for c in cands if rank[c["confidence"]] >= rank[a.min_confidence]]
    cands.sort(key=lambda c: (c["file"], c["pos"]))
    for c in cands:
        del c["pos"]
        c["existing_key"] = values.get(c["text"])
    if a.format == "json":
        print(json.dumps({"candidates": cands}, ensure_ascii=False, indent=2))
    else:
        for c in cands:
            print(f"{c['file']}:{c['line']}  {c['kind']:<9} {c['confidence']:<6} {c['text']!r}")
    return 1 if cands else 0


if __name__ == "__main__":
    sys.exit(main())
