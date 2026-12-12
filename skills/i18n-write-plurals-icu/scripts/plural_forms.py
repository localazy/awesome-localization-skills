#!/usr/bin/env python3
"""Which plural categories does a language need, and which number selects which?

Examples:
  plural_forms.py ru pl ar                 # categories + example numbers
  plural_forms.py ru --number 1 2 5 21 1.5 # category of specific numbers
  plural_forms.py ru --skeleton count      # ICU skeleton with every required category
  plural_forms.py en fr --ordinal          # ordinal (selectordinal) categories, small table
  plural_forms.py cs pl ru --gettext       # gettext Plural-Forms header + what each msgstr[N] index means
  plural_forms.py ru fr he --profile localazy   # the forms Localazy itself stores (old CLDR data)

--profile cldr (default) is current CLDR (hand-written rules verified against CLDR 48, plus category-only entries
for ~100 more languages). --profile localazy is Localazy's own default forms from localazy_plural_forms.json
(Localazy's default plural data, 2024-06 snapshot): ru uk pl be have no `other`, cs sk lt fr es it pt ca no `many`,
he has an extra `many`, mt has no `two`, and a language without data gets `other` only. A project's Custom plurals
can change that; the authoritative forms are returned by GET /projects/{id}/plurals.

Exit codes: 0 ok, 2 usage error, 3 unknown language (no guess is made; unknown to the active profile's tables).
Rules come from cldr_plurals.py (see its header).
"""
import argparse
import json
import os
import re
import sys
sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cldr_plurals  # noqa: E402

# Ordinal categories for a few languages. [?] hand-transcribed; other languages are reported as unknown.
ORDINALS = {
    "en": (("one", "two", "few", "other"),
           lambda n: "one" if n % 10 == 1 and n % 100 != 11 else "two" if n % 10 == 2 and n % 100 != 12
           else "few" if n % 10 == 3 and n % 100 != 13 else "other"),
    "fr": (("one", "other"), lambda n: "one" if n == 1 else "other"),
    "sv": (("one", "other"), lambda n: "one" if n % 10 in (1, 2) and n % 100 not in (11, 12) else "other"),
    "it": (("many", "other"), lambda n: "many" if n in (11, 8, 80, 800) else "other"),
    "hu": (("one", "other"), lambda n: "one" if n in (1, 5) else "other"),
}
for _c in ("de", "es", "pt", "ru", "pl", "cs", "ja", "zh", "ko", "nl", "tr", "ar", "da", "fi", "id", "th", "he", "el", "nb", "no"):
    ORDINALS[_c] = (("other",), lambda n: "other")
# More ordinal rules, checked against Node Intl.PluralRules({type: "ordinal"}) for 0..1000 (CLDR 48, 2026-11-29).
ORDINALS["uk"] = (("few", "other"), lambda n: "few" if n % 10 == 3 and n % 100 != 13 else "other")
ORDINALS["be"] = (("few", "other"), lambda n: "few" if n % 10 in (2, 3) and n % 100 not in (12, 13) else "other")
for _c in ("vi", "ro", "ms", "fil", "tl", "ga", "lo", "ne"):
    ORDINALS[_c] = (("one", "other"), lambda n: "one" if n == 1 else "other")
ORDINALS["ne"] = (("one", "other"), lambda n: "one" if 1 <= n <= 4 else "other")
ORDINALS["ca"] = (("one", "two", "few", "other"), lambda n: "one" if n in (1, 3) else "two" if n == 2 else "few" if n == 4 else "other")
ORDINALS["mk"] = (("one", "two", "many", "other"),
                  lambda n: "one" if n % 10 == 1 and n % 100 != 11 else "two" if n % 10 == 2 and n % 100 != 12
                  else "many" if n % 10 in (7, 8) and n % 100 not in (17, 18) else "other")
ORDINALS["sq"] = (("one", "many", "other"), lambda n: "one" if n == 1 else "many" if n % 10 == 4 and n % 100 != 14 else "other")
ORDINALS["ka"] = (("one", "many", "other"),
                  lambda n: "one" if n == 1 else "many" if n == 0 or 2 <= n % 100 <= 20 or n % 100 in (40, 60, 80) else "other")
ORDINALS["kk"] = (("many", "other"), lambda n: "many" if n % 10 == 6 or n % 10 == 9 or (n % 10 == 0 and n != 0) else "other")
ORDINALS["az"] = (("one", "few", "many", "other"),
                  lambda n: "one" if n % 10 in (1, 2, 5, 7, 8) or n % 100 in (20, 50, 70, 80)
                  else "few" if n % 10 in (3, 4) or n in (100, 200, 300, 400, 500, 600, 700, 800, 900)
                  else "many" if n == 0 or n % 10 == 6 or n % 100 in (40, 60, 90) else "other")
ORDINALS["hi"] = (("one", "two", "few", "many", "other"),
                  lambda n: "one" if n == 1 else "two" if n in (2, 3) else "few" if n == 4 else "many" if n == 6 else "other")
ORDINALS["gu"] = ORDINALS["hi"]
ORDINALS["bn"] = (("one", "two", "few", "many", "other"),
                  lambda n: "one" if n in (1, 5, 7, 8, 9, 10) else "two" if n in (2, 3) else "few" if n == 4 else "many" if n == 6 else "other")
ORDINALS["mr"] = (("one", "two", "few", "other"), lambda n: "one" if n == 1 else "two" if n in (2, 3) else "few" if n == 4 else "other")
ORDINALS["cy"] = (("zero", "one", "two", "few", "many", "other"),
                  lambda n: "zero" if n in (0, 7, 8, 9) else "one" if n == 1 else "two" if n == 2 else "few" if n in (3, 4)
                  else "many" if n in (5, 6) else "other")
ORDINALS["gd"] = (("one", "two", "few", "other"),
                  lambda n: "one" if n in (1, 11) else "two" if n in (2, 12) else "few" if n in (3, 13) else "other")


# gettext Plural-Forms headers as printed in the GNU gettext manual ("Plural forms" chapter) for languages whose rule is
# stable; languages whose gettext grouping differs from CLDR (lv, cy, mt) are left out on purpose. [?] re-check against `msginit`/`pybabel init` for your toolchain. The test suite evaluates each expression and
# checks that the index grouping agrees with the CLDR table, so a typo here cannot ship silently.
# value: (header, [CLDR category each msgstr index serves, in index order])
GETTEXT = {}
for _c in ("en", "de", "nl", "sv", "fi", "et", "es", "it", "el", "hu", "bg", "da", "nb", "no", "nn", "tr", "eo", "af", "gl", "ca", "eu", "ka", "sq"):
    GETTEXT[_c] = ("nplurals=2; plural=(n != 1);", ["one", "other"])
GETTEXT["fr"] = ("nplurals=2; plural=(n > 1);", ["one", "other"])
GETTEXT["pt"] = ("nplurals=2; plural=(n > 1);", ["one", "other"])         # CLDR `pt` is the Brazilian rule (0 and 1 are `one`)
GETTEXT["pt-PT"] = ("nplurals=2; plural=(n != 1);", ["one", "other"])
GETTEXT["pt-BR"] = ("nplurals=2; plural=(n > 1);", ["one", "other"])
for _c in ("ja", "zh", "ko", "vi", "th", "id", "ms"):
    GETTEXT[_c] = ("nplurals=1; plural=0;", ["other"])
for _c in ("ru", "uk", "be"):
    GETTEXT[_c] = ("nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);",
                   ["one", "few", "many"])
for _c in ("hr", "sr", "bs"):
    GETTEXT[_c] = ("nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);",
                   ["one", "few", "other"])
GETTEXT["pl"] = ("nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);", ["one", "few", "many"])
for _c in ("cs", "sk"):
    GETTEXT[_c] = ("nplurals=3; plural=(n==1) ? 0 : (n>=2 && n<=4) ? 1 : 2;", ["one", "few", "other"])
GETTEXT["sl"] = ("nplurals=4; plural=(n%100==1 ? 0 : n%100==2 ? 1 : n%100==3 || n%100==4 ? 2 : 3);", ["one", "two", "few", "other"])
GETTEXT["lt"] = ("nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && (n%100<10 || n%100>=20) ? 1 : 2);", ["one", "few", "other"])
GETTEXT["ro"] = ("nplurals=3; plural=(n==1 ? 0 : (n==0 || (n%100 > 0 && n%100 < 20)) ? 1 : 2);", ["one", "few", "other"])
GETTEXT["ar"] = ("nplurals=6; plural=n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5;",
                 ["zero", "one", "two", "few", "many", "other"])
GETTEXT["ga"] = ("nplurals=5; plural=n==1 ? 0 : n==2 ? 1 : (n>2 && n<7) ? 2 :(n>6 && n<11) ? 3 : 4;", ["one", "two", "few", "many", "other"])
GETTEXT["gd"] = ("nplurals=4; plural=(n==1 || n==11) ? 0 : (n==2 || n==12) ? 1 : (n > 2 && n < 20) ? 2 : 3;", ["one", "two", "few", "other"])


def gettext_info(code):
    norm = cldr_plurals.normalize(code)
    if not norm:
        return None
    for cand in (norm, norm.split("-")[0]):
        for k in GETTEXT:
            if k.lower() == cand.lower():
                return GETTEXT[k]
    return None


def eval_plural_expr(expr, n):
    """Evaluate a gettext `plural=` C expression for integer n (tiny recursive-descent evaluator; tests only)."""
    toks = re.findall(r"\d+|n|&&|\|\||==|!=|<=|>=|[()?:%<>!]", expr)
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def eat():
        pos[0] += 1
        return toks[pos[0] - 1]

    def ternary():
        c = oror()
        if peek() == "?":
            eat()
            a = ternary()
            eat()                                  # ':'
            b = ternary()
            return a if c else b
        return c

    def oror():
        v = andand()
        while peek() == "||":
            eat()
            r = andand()
            v = 1 if (v or r) else 0
        return v

    def andand():
        v = cmp_()
        while peek() == "&&":
            eat()
            r = cmp_()
            v = 1 if (v and r) else 0
        return v

    def cmp_():
        v = add()
        while peek() in ("==", "!=", "<", ">", "<=", ">="):
            op = eat()
            r = add()
            v = int({"==": v == r, "!=": v != r, "<": v < r, ">": v > r, "<=": v <= r, ">=": v >= r}[op])
        return v

    def add():
        v = unary()
        while peek() == "%":
            eat()
            v = v % unary()
        return v

    def unary():
        t = eat()
        if t == "!":
            return int(not unary())
        if t == "(":
            v = ternary()
            eat()
            return v
        return n if t == "n" else int(t)

    return ternary()


def ordinal_info(code):
    p = (cldr_plurals.normalize(code) or "").split("-")[0]
    return ORDINALS.get(p)


def skeleton(arg, rule, everything=False):
    cats = list(rule.categories if everything else rule.required)
    if "other" not in cats:
        cats.append("other")             # ICU requires `other` even where Localazy's forms lack it
    parts = " ".join("%s {# ...}" % c for c in cats)
    return "{%s, plural, %s}" % (arg, parts)


def describe(code, per, profile="cldr"):
    rule = cldr_plurals.lookup(code, profile)
    fallback = False
    if rule is None and profile == "localazy":
        rule, fallback = cldr_plurals.lookup(code), True       # unknown to Localazy's table: CLDR, said so
        profile = "cldr"
    if rule is None:
        return None
    d = {
        "language": code,
        "rule": rule.code,
        "categories": list(rule.categories),
        "required": list(rule.required),
        "optional": list(rule.optional),
        "note": rule.note or None,
        "examples": cldr_plurals.examples(code, per, profile),
        "gettext_nplurals": cldr_plurals.GETTEXT_NPLURALS.get(rule.code.split("-")[0]),
    }
    if fallback:
        d["note"] = "not in Localazy's plural tables; showing CLDR"
    if profile == "localazy":
        d["profile"] = "localazy"
        cl = cldr_plurals.lookup(code)
        d["cldr_categories"] = list(cl.categories) if cl else None
        d["differs_from_cldr"] = bool(cl) and list(cl.categories) != list(rule.categories)
        d["gettext_nplurals"] = len(rule.categories)
        d["localazy_msgstr_by_position"] = list(rule.categories)
        d["authoritative"] = "GET /projects/{projectId}/plurals"
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description="Plural categories per language (CLDR cardinal rules, or Localazy's own forms with --profile localazy).",
                                 epilog="Exit codes: 0 ok, 2 usage error, 3 unknown language.")
    ap.add_argument("--profile", choices=["cldr", "localazy"], default="cldr",
                    help="cldr (default) or localazy: the plural forms Localazy stores per language (see the module docstring)")
    ap.add_argument("languages", nargs="+", metavar="LANG", help="BCP 47 tags, e.g. en ru pt-PT ar")
    ap.add_argument("--format", choices=["text", "json"], default="text")
    ap.add_argument("--examples", type=int, default=4, metavar="N", help="example numbers per category (default 4)")
    ap.add_argument("--number", nargs="+", metavar="N", help="print the category each language gives these numbers")
    ap.add_argument("--skeleton", metavar="ARG", help="print an ICU plural skeleton for ARG with the required categories")
    ap.add_argument("--all-categories", action="store_true", help="skeleton: include optional categories too")
    ap.add_argument("--gettext", action="store_true",
                    help="print the gettext Plural-Forms header and which CLDR category each msgstr[N] index serves "
                         "(a few dozen well-known languages; others exit 3)")
    ap.add_argument("--ordinal", action="store_true", help="show ordinal categories (small table; unknown languages exit 3)")
    args = ap.parse_args(argv)

    unknown, out = [], []
    for code in args.languages:
        if args.gettext:
            info = gettext_info(code)
            if info is None:
                unknown.append(code)
                continue
            entry = {"language": code, "plural_forms_header": "Plural-Forms: " + info[0],
                     "msgstr_index_to_category": {str(i): c for i, c in enumerate(info[1])}, "gettext": True}
            if args.profile == "localazy":
                lz = cldr_plurals.lookup(code, "localazy")
                if lz is not None:
                    entry["localazy_import_by_position"] = {str(i): c for i, c in enumerate(lz.categories)}
            out.append(entry)
            continue
        if args.ordinal:
            info = ordinal_info(code)
            if info is None:
                unknown.append(code)
                continue
            cats, fn = info
            ex = {c: [] for c in cats}
            for n in list(range(0, 130)):
                c = fn(n)
                if len(ex[c]) < args.examples:
                    ex[c].append(str(n))
            out.append({"language": code, "ordinal_categories": list(cats), "examples": ex})
            continue
        d = describe(code, args.examples, args.profile)
        if d is None:
            unknown.append(code)
            continue
        if args.number:
            prof = d.get("profile", "cldr")
            try:
                d["numbers"] = {n: cldr_plurals.category(code, n, prof) or "n/a (category set only, no number rule transcribed)"
                                for n in args.number}
            except ValueError as exc:
                print("error: %s" % exc, file=sys.stderr)
                return 2
        if args.skeleton:
            d["skeleton"] = skeleton(args.skeleton, cldr_plurals.lookup(code, d.get("profile", "cldr")), args.all_categories)
        out.append(d)

    if args.format == "json":
        print(json.dumps({"results": out, "unknown": unknown}, indent=2, ensure_ascii=False))
    else:
        for d in out:
            if d.get("gettext"):
                print("%s: %s" % (d["language"], d["plural_forms_header"]))
                print("    " + "  ".join("msgstr[%s] = %s" % kv for kv in d["msgstr_index_to_category"].items()))
                if "localazy_import_by_position" in d:
                    print("    Localazy ignores this header on import and maps msgstr[N] by position to its own forms: "
                          + "  ".join("msgstr[%s] = %s" % kv for kv in d["localazy_import_by_position"].items()))
                continue
            if args.ordinal:
                print("%s ordinal: %s" % (d["language"], ", ".join("%s (%s)" % (c, " ".join(d["examples"][c])) for c in d["ordinal_categories"])))
                continue
            print("%s%s: %s" % (d["language"], " [localazy]" if d.get("profile") == "localazy" else "",
                                ", ".join("%s%s (%s)" % (c, "*" if c in d["optional"] else "", " ".join(d["examples"][c]) or "-")
                                          for c in d["categories"])))
            if d.get("profile") == "localazy":
                if d["differs_from_cldr"]:
                    print("    differs from CLDR 48 (%s): Localazy's data is older CLDR" % ", ".join(d["cldr_categories"]))
                print("    Localazy's default forms; a Custom plural can change them; authoritative per project: " + d["authoritative"])
            elif d["note"] and not d["optional"]:
                print("    " + d["note"])
            if d["optional"]:
                print("    * optional category (%s)" % (d["note"] or "rare numbers"))
            if "numbers" in d:
                print("    " + "  ".join("%s -> %s" % kv for kv in d["numbers"].items()))
            if "skeleton" in d:
                print("    " + d["skeleton"])
                if "other" not in d["categories"]:
                    print("    (Localazy's default forms for %s have no `other`; ICU libraries require it, so it is appended)"
                          % d["language"])
        for code in unknown:
            hint = ""
            if args.profile == "cldr" and cldr_plurals.lookup(code, "localazy") is not None:
                hint = " (Localazy knows it and defaults to `other` only: try --profile localazy)"
            elif args.profile == "cldr":
                hint = " (not in the CLDR table of this skill; check the CLDR chart or ask which rule it should follow)"
            print("unknown language (no rule in the built-in table, not guessing): %s%s" % (code, hint), file=sys.stderr)
    return 3 if unknown else 0


if __name__ == "__main__":
    sys.exit(main())
