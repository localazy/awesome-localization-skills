"""The one frontmatter parser of the repo tools (a module, no command line): tools/lint_skillset.py, tools/validate_skills.py
and tools/check_manifests.py read a SKILL.md frontmatter through it.

The rules:
  - the opening is `---\\n` at the very start of the text; the closing is the first later line that is exactly `---`, with
    or without a final newline;
  - a top-level key is `^[A-Za-z0-9_-]+:`, the grammar tools/check_manifests.py always used (a key that starts with a digit,
    an underscore or a hyphen is still seen, so a validator can report it as non-standard; `- item` is not a key);
  - values: plain (stripped), double quoted (with `\\"` and `\\\\`), single quoted (with `''`), and the block scalars `>`,
    `>-`, `|`, `|-` (the indented lines that follow; folded with spaces or kept with newlines, blank lines dropped);
    a repeated key: the last one wins; a line that is not `key: value` is skipped.
This is a small YAML subset, not YAML: tools/check_manifests.py adds a strict YAML parse when PyYAML is installed.
"""
import sys
sys.dont_write_bytecode = True
import re

OPEN = "---\n"
KEY_RX = re.compile(r"^([A-Za-z0-9_-]+):\s*(.*)$")
BLOCK_SCALARS = (">", "|", ">-", "|-")


def split(text):
    """(head, closer, body, error). `head` is the text between the opening line and the closing line (empty, or ending with a
    newline); `closer` is "---\\n", or "---" when the closing line is the last line and has no newline. Without an error,
    always `text == "---\\n" + head + closer + body`. `error` is None, "no frontmatter" or "frontmatter not closed"; with an
    error, `head` and `closer` are None and `body` is the whole text."""
    if not text.startswith(OPEN):
        return None, None, text, "no frontmatter"
    pos = len(OPEN)
    while True:
        nl = text.find("\n", pos)
        line = text[pos:] if nl < 0 else text[pos:nl]
        if line == "---":
            head = text[len(OPEN):pos]
            if nl < 0:
                return head, "---", "", None
            return head, "---\n", text[nl + 1:], None
        if nl < 0:
            return None, None, text, "frontmatter not closed"
        pos = nl + 1


def _unquote(val):
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", val[1:-1])
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    return val


def parse(head):
    """The `key: value` pairs of a frontmatter head, as a dict in file order (see the module docstring for the value rules)."""
    lines = (head or "").splitlines()
    data, i = {}, 0
    while i < len(lines):
        m = KEY_RX.match(lines[i])
        if not m:
            i += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in BLOCK_SCALARS:
            block = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            data[key] = (" " if val.startswith(">") else "\n").join(b for b in block if b)
            continue
        data[key] = _unquote(val)        # a repeated key: the last value wins
        i += 1
    return data


def keys(head):
    """The top-level keys of a frontmatter head, in file order, each once."""
    out = []
    for line in (head or "").splitlines():
        m = KEY_RX.match(line)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def load(text):
    """(fields, body, error): split, then parse. With an error, fields is None and body is the whole text."""
    head, _closer, body, error = split(text)
    if error:
        return None, text, error
    return parse(head), body, None
