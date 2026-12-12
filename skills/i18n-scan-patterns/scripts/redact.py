"""Keep credentials out of what the scanner prints (stdlib only; imported by scan.py, not run).

Two layers. redact_finding(message, snippet) is what scan.py calls for every finding:
- a source line that holds a credential field (a key, attribute, variable, flag or query parameter whose name reads as a
  secret: password, passwd, pwd, secret, token, api key, auth, credential, private key, bearer, session, cookie, jwt, ...,
  in any case and with any separator; a password control such as type="password" or name="password", whatever the order
  of its attributes; an HTTP scheme with a credential; a key, token or JWT shape) is never quoted: its snippet is replaced
  by HIDDEN, and every quoted string and attribute value of that line (except the visible text of placeholder, title,
  label and similar attributes) is masked in the message, so no quoting, escaping or concatenation form can leak a part of
  the value;
- every other line is quoted after redact(), which masks the whole value of a credential assignment in every quoting form
  (double, single and back quotes with escapes, quotes escaped inside a string, triple quotes, string prefixes, JSX braces,
  XML elements, value attributes, flags, unquoted values to the end of the line) and every credential-shaped token.
"""
import sys
sys.dont_write_bytecode = True
import re

MASK = "[redacted]"
HIDDEN = "[snippet hidden: this line holds a credential field]"
SECRET_WORDS = {"password", "passwords", "passwd", "pwd", "passphrase", "secret", "secrets", "token", "tokens", "auth", "authorization",
                "credential", "credentials", "bearer", "session", "sessionid", "sid", "cookie", "cookies", "jwt", "apikey", "privatekey",
                "accesskey", "secretkey", "otp", "passcode"}
SECRET_PAIRS = {("api", "key"), ("private", "key"), ("access", "key"), ("secret", "key"), ("client", "secret"), ("session", "id"),
                ("auth", "key"), ("signing", "key"), ("encryption", "key")}
NAME = r"[A-Za-z_$@:][\w.$:@-]*"
# a name, the quote that may close it ("key": / \"key\": / 'key':), a separator, an optional JSX brace
ASSIGN_RX = re.compile(r"(?<![\w.$-])(" + NAME + r")(?:\\*[\"'`])?\s*(?:=>|:=|=|:)(?!=)\s*\{?\s*")
FLAG_RX = re.compile(r"(?<![\w-])--?([\w-]+)(?:\s+|=)(?=[^\s-])")
TAG_RX = re.compile(r"<[A-Za-z][\w:.-]*\b[^<>]*>?")
ATTR_RX = re.compile(r"(?<![\w.-])([:@]?[A-Za-z_][\w:.-]*)\s*=\s*(\{?\s*\\*([\"'`])|\{)")
OPEN_RX = re.compile(r"(?:[rRbBuUfF]{1,2}|[@$])?(\\*)([\"'`])")
XML_VALUE_RX = re.compile(r"<(?:string|item|entry|add)\b[^>]*\b(?:name|key)\s*=\s*\\?[\"']([^\"']*)\\?[\"'][^>]*>|<([\w:.-]+)(?:\s[^>]*)?>")
SCHEME_RX = re.compile(r"(?i)\b(?:Bearer|Basic|Token|Digest)\s+(?=[A-Za-z0-9._~+/=-]{6,})")
SHAPE_RX = re.compile(r"(?<![A-Za-z0-9])(?:\d+-[0-9a-f]{64}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}|(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}"
                      r"|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|glpat-[A-Za-z0-9_-]{20,}"
                      r"|npm_[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}|[0-9a-fA-F]{32,}"
                      r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)(?![A-Za-z0-9])")
LONG_TOKEN_RX = re.compile(r"(?<![A-Za-z0-9_+/=-])(?=[A-Za-z0-9_+/=-]*\d)(?=[A-Za-z0-9_+/=-]*[A-Za-z])[A-Za-z0-9_+/=-]{32,}(?![A-Za-z0-9_+/=-])")
PASSWORD_CONTROL_RX = re.compile(r"(?i)\btype\s*=\s*\{?\s*\\?[\"'`]?password\b")
# attributes whose value is the visible text or the structure of a control, never its content
SAFE_ATTRS = {"placeholder", "title", "label", "aria-label", "alt", "tooltip", "text", "message", "description", "hint",
              "helpertext", "helper-text", "errormessage", "error-message", "heading", "caption", "type", "class", "classname", "id",
              "for", "htmlfor", "role", "autocomplete", "name", "key", "ref", "style", "href", "src", "lang", "dir", "tabindex"}
VISIBLE_ATTRS = {"placeholder", "title", "label", "aria-label", "alt", "tooltip", "text", "message", "description", "hint", "helpertext",
                 "helper-text", "errormessage", "error-message", "heading", "caption"}
SPACE_RX = re.compile(r"(?<!\\)\s")                     # an escaped space belongs to the value
NOT_CREDENTIAL_RX = re.compile(r"[^A-Za-z0-9._~+/=-]")
QUERY_END_RX = re.compile(r"[&#\s\"'`<>]")


def words(name):
    """The lower-case components of a name: camelCase, snake_case, kebab-case, dotted, $prefixed."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name))
    return [w for w in re.split(r"[^A-Za-z0-9]+", name.lower()) if w]


def is_secret_name(name):
    ws = words(name)
    joined = "".join(ws)
    return (any(w in SECRET_WORDS for w in ws) or any(p in SECRET_PAIRS for p in zip(ws, ws[1:]))
            or joined in SECRET_WORDS or joined.endswith(("password", "passwd", "secret", "token", "apikey", "privatekey")))


def line_end(text, i):
    j = text.find("\n", i)
    return len(text) if j < 0 else j


def value_span(text, i, stop=None, stop_at_tag=False):
    """(start, end) of the value that begins at i: inside its quotes when quoted, else to the end of the line (to the first
    character `stop` matches for a flag, a scheme's credential or a query parameter, to the next tag for an XML element)."""
    m = OPEN_RX.match(text, i)
    if not m:
        if stop_at_tag:
            j = text.find("<", i)
            return i, (line_end(text, i) if j < 0 else j)
        if stop is not None:
            j = stop.search(text, i)
            return i, (len(text) if j is None else j.start())
        return i, line_end(text, i)
    esc, q, start = m.group(1), m.group(2), m.end()
    if not esc and text.startswith(q * 2, start):                     # a triple-quoted string
        j = text.find(q * 3, start + 2)
        return start + 2, (len(text) if j < 0 else j)
    if esc:                                                           # quotes escaped inside another string: \"...\"
        j = text.find(esc + q, start)
        return start, (len(text) if j < 0 else j)
    j = start
    while j < len(text):
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == q:
            if text.startswith(q, j + 1) and q == '"' and m.group(0).startswith("@"):
                j += 2                                                # C# verbatim: "" is a quote inside the value
                continue
            return start, j
        j += 1
    return start, len(text)                                           # unterminated: everything after the quote


def attr_value(tag, a):
    """(start, end) of an attribute's value inside a tag: inside its quotes, or inside the braces of a JSX expression."""
    i = a.start(2)
    while i < len(tag) and tag[i] in "{ \t":
        i += 1
    if a.group(3):
        return value_span(tag, i)
    j = tag.find("}", i)
    return i, (len(tag) if j < 0 else j)


def secret_spans(text):
    """(start, end) of every credential value that can be isolated, and whether the text holds a credential field at all."""
    spans, field = [], False
    for m in ASSIGN_RX.finditer(text):
        if is_secret_name(m.group(1)):
            field = True
            before = text[max(0, m.start() - 1):m.start()]
            spans.append(value_span(text, m.end(), stop=QUERY_END_RX if before in ("?", "&") else None))
    for m in FLAG_RX.finditer(text):
        if is_secret_name(m.group(1)):
            field = True
            spans.append(value_span(text, m.end(), stop=SPACE_RX))
    for m in XML_VALUE_RX.finditer(text):
        name = m.group(1) if m.group(1) is not None else m.group(2)
        if name and is_secret_name(name):
            field = True
            spans.append(value_span(text, m.end(), stop_at_tag=True))
    for m in TAG_RX.finditer(text):                                   # a password control: every content attribute, any order
        tag = m.group(0)
        attrs = list(ATTR_RX.finditer(tag))
        control = PASSWORD_CONTROL_RX.search(tag) or any(
            is_secret_name(a.group(1)) or (a.group(1).lower().lstrip(":@") in ("name", "id", "autocomplete", "v-model", "formcontrolname",
                                                                               "ng-model", "data-testid")
                                         and is_secret_name(tag[slice(*attr_value(tag, a))]))
            for a in attrs)
        if control:
            field = True
            for a in attrs:
                if a.group(1).lower().lstrip(":@") not in SAFE_ATTRS:
                    s, e = attr_value(tag, a)
                    spans.append((m.start() + s, m.start() + e))
    for m in SCHEME_RX.finditer(text):
        field = True
        spans.append(value_span(text, m.end(), stop=NOT_CREDENTIAL_RX))
    for m in SHAPE_RX.finditer(text):
        field = True
        spans.append((m.start(), m.end()))
    return spans, field


def apply_spans(text, spans):
    out, pos = [], 0
    for s, e in sorted(spans):
        if e <= pos or e <= s:
            continue
        s = max(s, pos)
        out.append(text[pos:s] + MASK)
        pos = e
    return "".join(out) + text[pos:]


def redact(text):
    """The text with the whole value of every credential assignment, and every credential-shaped token, replaced by MASK."""
    spans, _field = secret_spans(text)
    return LONG_TOKEN_RX.sub(MASK, apply_spans(text, spans))


WORD_RX = re.compile(r"[A-Za-z0-9_$@%+/=.-]*[A-Za-z0-9]")


def visible_words(text):
    """The words a credential line shows to its users: the values of placeholder, title, label and similar attributes, and the
    text between tags, minus every word of a credential value."""
    out = set()
    for tag in TAG_RX.finditer(text):
        for a in ATTR_RX.finditer(tag.group(0)):
            if a.group(1).lower().lstrip(":@") in VISIBLE_ATTRS:
                s, e = attr_value(tag.group(0), a)
                out.update(WORD_RX.findall(tag.group(0)[s:e]))
    for m in re.finditer(r">([^<>{}]+)<", text):
        out.update(WORD_RX.findall(m.group(1)))
    spans, _field = secret_spans(text)
    for s, e in spans:
        out.difference_update(WORD_RX.findall(text[s:e]))
    return out


def redact_finding(message, snippet):
    """(message, snippet) of a finding as the scanner may print them. A credential line is hidden, and every word of its message
    that also occurs in the line, except the line's visible text, is masked: whatever quoting or escaping the value used, no
    word of it is repeated. Any other line is quoted after redact()."""
    spans, field = secret_spans(snippet)
    if field or PASSWORD_CONTROL_RX.search(snippet):
        values = [m.group(2) for m in re.finditer(r"([\"'`])((?:\\.|(?!\1).)*)\1", snippet)] + [snippet[s:e] for s, e in spans]
        values += re.findall(r"(?:=|:)\s*([^\s\"'`,;{}()<>][^,;{}()<>]*)", snippet)    # unquoted values (YAML, .env, properties)
        line_words = {w for v in values for w in WORD_RX.findall(v)} - visible_words(snippet)
        message = WORD_RX.sub(lambda m: MASK if m.group(0) in line_words else m.group(0), message)
        return redact(message), HIDDEN
    return redact(message), redact(re.sub(r"\s+", " ", snippet.strip()))


# ---- the default output: no text of the scanned files at all (--show-text keeps the raw diagnostic and the masking above) ----
TEXT_NOTE = ("source text hidden: the default output holds no text of the scanned files, only each rule's fixed reason "
             "(open the reported lines to read them); --show-text prints snippets and literals with best-effort masking, and "
             "such output may contain secrets: review it before sharing")
NAME_HIDDEN = "(name hidden)"
LOCALE_LIST_REASON = "hard-coded list of locales"


def default_message(f, rules):
    """A finding's message in the default output: the rule's fixed title from rules.json and typed counts, never a string the
    scan derived from the file (the raw diagnostic is not read, let alone filtered)."""
    extra = []
    if isinstance(f.get("count"), int) and f["count"] > 1:
        extra.append("%d items" % f["count"])
    if isinstance(f.get("call_sites"), int):
        extra.append("a locale-pinned helper with %d call site(s) in %d file(s)" % (f["call_sites"], int(f.get("call_files") or 0)))
    return rules[f["rule"]]["title"] + (" (%s)" % "; ".join(extra) if extra else "")


def text_free(findings, fmt, dynamic, notes, rules):
    """The report without a byte of the scanned files: each message is its rule's template (default_message), no snippet, no
    helper name, no key prefix, and no order that depends on a name. (findings, fmt, dynamic) are changed in place and returned;
    TEXT_NOTE joins the notes."""
    for f in findings:
        f["message"], f["snippet"] = default_message(f, rules), ""
        if "helper" in f:
            f["helper"] = NAME_HIDDEN
    fmt["helpers"] = sorted(fmt.get("helpers", []), key=lambda h: (h["scope"], h["file"], h["line"]))
    for h in fmt["helpers"]:
        h["helper"] = NAME_HIDDEN
    fmt["helpers_by_name"] = sorted(fmt.get("helpers_by_name", []), key=lambda d: [(x["scope"], x["file"], x["line"]) for x in d["defined_in"]])
    for i, d in enumerate(fmt["helpers_by_name"], 1):
        d["helper"] = "(helper %d, name hidden)" % i
    for x in fmt.get("locale_lists", []):
        x["message"] = LOCALE_LIST_REASON
    if dynamic:
        dynamic = type(dynamic)({"(%d prefix(es), hidden)" % len(dynamic): sum(dynamic.values())})
    notes.append(TEXT_NOTE)
    return findings, fmt, dynamic
