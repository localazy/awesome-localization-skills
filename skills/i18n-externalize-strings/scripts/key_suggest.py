#!/usr/bin/env python3
"""Propose i18n keys for candidates from find_candidates.py. Stdlib only, deterministic.

Convention: <namespace>.<element>.<slug>
  namespace  snake_case of the component/file name (LoginForm.vue -> login_form; index.* -> parent folder)
  element    button, link, label, title, text, placeholder, aria_label, alt, message ...
  slug       first words of the text, lowercase ASCII, at most 4 words / 30 chars; no placeholder names
--case snake|camel|kebab picks the segment style (default: detected from the leaf keys of --catalog, snake_case without one):
an app whose keys read `buttons.viewDestination` gets `newsletter.subscribeButton`-style keys, not `newsletter_form.button.subscribe`.
Candidates flagged split_by_markup, complex_expressions, conditional_text (a plural or state faked with ?: inside a
sentence) or concatenated_sentence ('a ' + n + ' b' or a template literal) are passed through: handle them by hand
(one rich-text message; compute the expression before t(); a real plural message instead of two words).
Rules: one key per distinct text (same text reuses the key); the same key for different text gets a
numeric suffix (_2, _3); a key that already exists in --catalog with a different value is never reused
or overwritten; a candidate whose text already exists in the catalog reuses that key; a key may not be a
prefix of another key when --sep is "." (nested files): Localazy (and JSON/YAML) cannot hold a key that is both
a string and an object (user.welcome next to user.welcome.text): on download Localazy omits the parent string and keeps the
children (code reading).
A candidate whose text is over 4,096 characters (4 kB) gets "too_long": the docs say similar-text suggestions degrade [D, not in code]
above that, and the importer skips content over 65,535 characters of serialised JSON (the public docs
say 32 kB). Splitting is advisable above 4,096 characters and necessary only above the hard limit; the record carries
"length" (characters). Keys containing `__llsg_` are skipped by Localazy on import (reserved for segmentation): use
--check-key KEY (repeatable) to validate keys you chose yourself (reserved marker, over 4,096 characters, text-vs-parent
collision with --catalog); exit 1 on a problem.
Exit codes: 0 ok, 2 usage error or unreadable input.
"""
import argparse
import hashlib
import json
import os
import re
import sys
sys.dont_write_bytecode = True
import unicodedata

ELEMENT = {"button": "button", "a": "link", "label": "label", "legend": "label", "th": "column", "option": "option",
           "li": "item", "h1": "title", "h2": "title", "h3": "title", "h4": "title", "h5": "title", "h6": "title",
           "title": "title", "summary": "title", "figcaption": "caption", "td": "cell", "dt": "term", "dd": "text"}
HINT_ELEMENT = {"alert": "message", "confirm": "message", "prompt": "message", "notify": "message",
                "showToast": "message", "showMessage": "message", "errorMessage": "error", "helperText": "hint",
                "aria-label": "aria_label", "aria-description": "aria_description"}


TRAILING = set("a an the to of for with you your we our it is are and or but if as".split())


def snake(s):
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def style(seg, case):
    """Re-case one key segment written in snake_case."""
    parts = [p for p in seg.split("_") if p]
    if case == "camel":
        return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:]) if parts else seg
    if case == "kebab":
        return "-".join(parts)
    return seg


def detect_case(existing):
    """camel when most leaf segments of the catalog are lowerCamelCase, kebab for hyphens, else snake."""
    leaves = [k.rsplit(".", 1)[-1] for k in existing]
    if not leaves:
        return "snake"
    camel = sum(1 for l in leaves if re.search(r"[a-z][A-Z]", l) and "_" not in l and "-" not in l)
    kebab = sum(1 for l in leaves if "-" in l)
    snake_n = sum(1 for l in leaves if "_" in l)
    if camel >= 3 and camel > 2 * max(kebab, snake_n):      # a couple of keys is not a convention
        return "camel"
    if kebab >= 3 and kebab > 2 * max(camel, snake_n):
        return "kebab"
    return "snake"


def namespace(path):
    parts = path.replace("\\", "/").split("/")
    stem = parts[-1].split(".")[0]
    if stem.lower() in ("index", "main", "app") and len(parts) > 1 and parts[-2] not in ("", ".", "src"):
        stem = parts[-2]
    return snake(stem) or "common"


def element(c):
    hint = c.get("hint") or ""
    if c["kind"] == "concat":
        return "text"
    if c["kind"] == "text":
        return ELEMENT.get(hint, "text")
    if c["kind"] in ("js-call",):
        return HINT_ELEMENT.get(hint.split(".")[0], "message")
    return HINT_ELEMENT.get(hint, snake(hint) or "text")


def slug(text):
    plain = re.sub(r"\{[^{}]*\}", " ", text)
    first = re.split(r"[.!?:;\n]", plain.strip(), maxsplit=1)[0]   # first sentence only
    if re.search(r"[a-zA-Z]{2}", first):
        plain = first
    plain = unicodedata.normalize("NFKD", plain).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", plain.lower())[:4]
    while len(words) > 1 and words[-1] in TRAILING:   # "invalid credentials you" -> "invalid credentials"
        words.pop()
    out = ""
    for w in words:
        nxt = f"{out}_{w}" if out else w
        if len(nxt) > 30 and out:
            break
        out = nxt[:30]
    return out or "text_" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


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


def nest(flat_map, sep):
    if sep != ".":
        return dict(flat_map)
    root = {}
    for k, v in flat_map.items():
        node, parts = root, k.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = v
    return root


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("candidates", nargs="?", help="candidates JSON from find_candidates.py, or - for stdin "
                    "(optional with --check-key)")
    ap.add_argument("--check-key", action="append", default=[], metavar="KEY",
                    help="validate a key you chose yourself instead of suggesting one (repeatable)")
    ap.add_argument("--catalog", help="existing source catalog JSON (flat or nested): collisions and reuse")
    ap.add_argument("--sep", default=".", help="key separator (default '.'); use _ for flat catalogs")
    ap.add_argument("--case", choices=["snake", "camel", "kebab"], help="key segment style (default: detected from --catalog, else snake)")
    ap.add_argument("--placeholder-style", choices=["single", "double"], default="single",
                    help="{name} (vue-i18n, ICU, react-intl; default) or {{name}} (i18next)")
    ap.add_argument("--format", choices=["json", "catalog", "text"], default="json",
                    help="catalog prints only the additions for the source catalog file")
    a = ap.parse_args(argv)
    if not a.candidates and not a.check_key:
        ap.error("give a candidates file (or - for stdin), or --check-key KEY")
    try:
        cands = []
        if a.candidates:
            data = json.load(sys.stdin if a.candidates == "-" else open(a.candidates, encoding="utf-8"))
            cands = data["candidates"] if isinstance(data, dict) else data
        existing = {}
        if a.catalog:
            with open(a.catalog, encoding="utf-8") as fh:
                existing = flat(json.load(fh))
    except (OSError, ValueError, KeyError) as e:
        hint = ""
        if a.catalog and os.path.splitext(a.catalog)[1].lower() in (".ts", ".js", ".mjs", ".tsx"):
            hint = (" (--catalog reads JSON only; messages kept in a TS/JS object are not readable: copy the object to a scratch JSON "
                    "file outside the repo, or pass only --check-key for the keys you choose)")
        print(f"cannot read input: {e}{hint}", file=sys.stderr)
        return 2
    case = a.case or detect_case(existing)

    taken = dict(existing)          # key -> value (existing plus new)
    by_text = {}                    # text -> key for keys created in this run
    for k, v in existing.items():
        by_text.setdefault(v, k)
    sep = a.sep

    def conflicts(key):
        if key in taken:
            return True
        return any(o.startswith(key + sep) or key.startswith(o + sep) for o in taken)

    if a.check_key:
        bad = 0
        for key in a.check_key:
            problems = []
            if "__llsg_" in key:
                problems.append("contains `__llsg_`: reserved for segmentation, Localazy skips such keys on import")
            if len(key) > 4096:
                problems.append("longer than 4,096 characters (Localazy's key limit)")
            for o in taken:
                if o != key and (o.startswith(key + sep) or key.startswith(o + sep)):
                    problems.append("collides with catalog key %r: a key cannot be both text and a parent in a nested file" % o)
                    break
            print("%s: %s" % (key, "; ".join(problems) if problems else "ok"))
            bad += bool(problems)
        if not cands:
            return 1 if bad else 0

    additions, out = {}, []
    for c in cands:
        text = c["text"]
        value = re.sub(r"\{(\w+)\}", r"{{\1}}", text) if a.placeholder_style == "double" else text
        if text in by_text:
            key, reused = by_text[text], True
        else:
            ns, el, sl = (style(x, case) for x in (namespace(c["file"]), element(c), slug(text)))
            # Try the convention, then fold the element into the slug (an existing key may be a LEAF at
            # ns.element, which would make every key beneath it invalid), then fold everything into one
            # segment. Suffixes _2.. only resolve exact collisions, so each shape gets a bounded number of tries.
            glue = "-" if case == "kebab" else "" if case == "camel" else "_"
            fold = (el + sl[:1].upper() + sl[1:]) if case == "camel" else f"{el}{glue}{sl}"
            shapes = [sep.join([ns, el, sl]), sep.join([ns, fold]), f"{ns}{glue}{fold}" if case != "camel" else ns + fold[:1].upper() + fold[1:]]
            key = None
            for base in shapes:
                for n in range(1, 50):
                    cand = base if n == 1 else f"{base}_{n}"
                    if not conflicts(cand):
                        key = cand
                        break
                if key:
                    break
            if key is None:  # practically unreachable: fall back to a hash so the run never loops
                key = f"{ns}_{el}_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"
            taken[key] = text
            by_text[text] = key
            additions[key] = value
            reused = False
        rec = {"file": c["file"], "line": c["line"], "kind": c["kind"], "text": text, "key": key,
               "reused": reused, "value": value, "placeholders": c.get("placeholders", [])}
        rec.update({f: c[f] for f in ("split_by_markup", "complex_expressions", "conditional_text", "concatenated_sentence") if f in c})
        if len(text) > 4096:
            rec["too_long"] = True
            rec["length"] = len(text)
        out.append(rec)
    if a.format == "catalog":
        print(json.dumps(nest(additions, sep), ensure_ascii=False, indent=2))
    elif a.format == "text":
        for o in out:
            print(f"{o['file']}:{o['line']}  {o['key']}{'  (reused)' if o['reused'] else ''}{'  (over 4 kB, %d characters: docs say suggestions degrade; split it, hard limit 65,535)' % o['length'] if o.get('too_long') else ''}  {o['text'][:100]!r}{'...' if len(o['text']) > 100 else ''}")
    else:
        print(json.dumps({"suggestions": out, "catalog_additions": nest(additions, sep)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
