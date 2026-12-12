#!/usr/bin/env python3
# Canonical file: shared/cldr_plurals.py. Copies are written by tools/sync_shared.py. Never edit a copy.
"""Plural categories for common languages, in two profiles (stdlib only).

PROFILES
  cldr      (default) current CLDR cardinal rules. Hand-written number rules for the
            languages in LANGS below, verified against Node `Intl.PluralRules`
            (CLDR 48, ICU 78) on 2026-11-29 with an exhaustive 0..200 + decimal sweep,
            after fixing ff, hy, kab (`i = 0,1`), lb (`n = 1`) and is (decimal rule).
            Languages without a hand-written rule (the generated block CLDR48_CATEGORIES
            at the end of the table) are category-only: `lookup()` finds them, their
            `category(number)` returns None. Anything else is unknown, never guessed.
  localazy  the plural forms Localazy itself stores per language: data file
            localazy_plural_forms.json (next to this module), Localazy's default
            plural data (2024-06 snapshot; its provenance is in the file). It is OLD-CLDR style
            data: ru uk pl be have no `other`; cs sk lt have no `many`; fr es it pt pt-PT ca
            have no `many`; he has an extra `many`; mt has no `two`; 374 of 566 base
            languages have no data and default to `other` only. A project can override
            these with Custom plurals; GET /projects/{id}/plurals returns the
            authoritative per-project forms. Number selection under this profile is
            the CLDR rule mapped onto Localazy's forms (a category Localazy lacks falls
            back to `other`, or to the last listed form when `other` is absent [code
            reading]); he, mt and is use Localazy's older rules.

Canonical copy: shared/cldr_plurals.py (identical copies live in the skills that import
it, next to localazy_plural_forms.json; `tools/sync_shared.py --check` fails on drift).

Importable API:
    lookup(code, profile="cldr") -> LangRule | None
    category(code, number, profile="cldr") -> str | None   (number as int or str, e.g. "1.5")
    examples(code, per_category=4, profile="cldr") -> {category: [numbers]}
    localazy_forms(code) -> (forms tuple, "data" | "default") | None
"""
import sys
sys.dont_write_bytecode = True
import json
import os
import re

CATEGORIES = ("zero", "one", "two", "few", "many", "other")


def operands(x):
    """CLDR operands n, i, v, f, t for a number given as int/float/str."""
    s = str(x).strip().lstrip("+-")
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        raise ValueError("not a number: %r (use digits with a decimal point, for example 1.5, not 1,5)" % str(x))
    if "." in s:
        ip, fp = s.split(".", 1)
    else:
        ip, fp = s, ""
    i = int(ip or "0")
    v = len(fp)
    f = int(fp) if fp else 0
    ft = fp.rstrip("0")
    t = int(ft) if ft else 0
    n = float(s) if fp else i
    return n, i, v, f, t


def _in(x, lo, hi):
    return lo <= x <= hi


# ---- rule functions: (n, i, v, f, t) -> category ---------------------------

def _other(n, i, v, f, t):
    return "other"


def _one_i1v0(n, i, v, f, t):          # en, de, nl, sv, fi, et ...
    return "one" if i == 1 and v == 0 else "other"


def _one_n1(n, i, v, f, t):            # es(one), tr, hu, el, bg, eu, nb ...
    return "one" if n == 1 else "other"


def _one_i01(n, i, v, f, t):           # hi, bn, fa, gu, kn, zu, am, as
    return "one" if i == 0 or n == 1 else "other"


def _one_i_0_1(n, i, v, f, t):         # ff, hy, kab: i = 0,1 (so 1.1 .. 1.9 are `one`)
    return "one" if i in (0, 1) else "other"


def _many_million(i, v):
    return i != 0 and i % 1000000 == 0 and v == 0


def _fr(n, i, v, f, t):                # fr
    if i in (0, 1):
        return "one"
    return "many" if _many_million(i, v) else "other"


def _pt(n, i, v, f, t):                # pt (Brazil/default)
    if i in (0, 1):
        return "one"
    return "many" if _many_million(i, v) else "other"


def _pt_pt(n, i, v, f, t):             # pt-PT
    if i == 1 and v == 0:
        return "one"
    return "many" if _many_million(i, v) else "other"


def _es(n, i, v, f, t):                # es
    if n == 1:
        return "one"
    return "many" if _many_million(i, v) else "other"


def _it_ca(n, i, v, f, t):             # it, ca
    if i == 1 and v == 0:
        return "one"
    return "many" if _many_million(i, v) else "other"


def _da(n, i, v, f, t):
    return "one" if n == 1 or (t != 0 and i in (0, 1)) else "other"


def _is(n, i, v, f, t):                # CLDR 48
    return "one" if (t == 0 and i % 10 == 1 and i % 100 != 11) or (t % 10 == 1 and t % 100 != 11) else "other"


def _is_localazy(n, i, v, f, t):       # Localazy's older data: any decimal is `one`
    return "one" if (t == 0 and i % 10 == 1 and i % 100 != 11) or t != 0 else "other"


def _he_localazy(n, i, v, f, t):       # old CLDR he: `many` = 20, 30, ... 100, 1000 ...
    if i == 1 and v == 0:
        return "one"
    if i == 2 and v == 0:
        return "two"
    return "many" if v == 0 and not _in(n, 0, 10) and n % 10 == 0 else "other"


def _mt_localazy(n, i, v, f, t):       # old CLDR mt: no `two` (2 is `few`)
    if n == 1:
        return "one"
    if n == int(n) and n != 1:
        m100 = int(n) % 100
        if n == 0 or _in(m100, 2, 10):
            return "few"
        if _in(m100, 11, 19):
            return "many"
    return "other"


def _mk(n, i, v, f, t):
    if (v == 0 and i % 10 == 1 and i % 100 != 11) or (f % 10 == 1 and f % 100 != 11):
        return "one"
    return "other"


def _he(n, i, v, f, t):
    if (i == 1 and v == 0) or (i == 0 and v != 0):
        return "one"
    return "two" if i == 2 and v == 0 else "other"


def _cs_sk(n, i, v, f, t):
    if i == 1 and v == 0:
        return "one"
    if _in(i, 2, 4) and v == 0:
        return "few"
    return "many" if v != 0 else "other"


def _pl(n, i, v, f, t):
    if i == 1 and v == 0:
        return "one"
    if v == 0 and _in(i % 10, 2, 4) and not _in(i % 100, 12, 14):
        return "few"
    if v == 0 and ((i != 1 and i % 10 in (0, 1)) or _in(i % 10, 5, 9) or _in(i % 100, 12, 14)):
        return "many"
    return "other"


def _ru_uk(n, i, v, f, t):
    if v == 0 and i % 10 == 1 and i % 100 != 11:
        return "one"
    if v == 0 and _in(i % 10, 2, 4) and not _in(i % 100, 12, 14):
        return "few"
    if v == 0 and (i % 10 == 0 or _in(i % 10, 5, 9) or _in(i % 100, 11, 14)):
        return "many"
    return "other"


def _be(n, i, v, f, t):
    if n == int(n):
        m10, m100 = int(n) % 10, int(n) % 100
        if m10 == 1 and m100 != 11:
            return "one"
        if _in(m10, 2, 4) and not _in(m100, 12, 14):
            return "few"
        if m10 == 0 or _in(m10, 5, 9) or _in(m100, 11, 14):
            return "many"
    return "other"


def _sl(n, i, v, f, t):
    if v == 0 and i % 100 == 1:
        return "one"
    if v == 0 and i % 100 == 2:
        return "two"
    if (v == 0 and _in(i % 100, 3, 4)) or v != 0:
        return "few"
    return "other"


def _hr_sr_bs(n, i, v, f, t):
    if (v == 0 and i % 10 == 1 and i % 100 != 11) or (f % 10 == 1 and f % 100 != 11):
        return "one"
    if (v == 0 and _in(i % 10, 2, 4) and not _in(i % 100, 12, 14)) or \
       (_in(f % 10, 2, 4) and not _in(f % 100, 12, 14)):
        return "few"
    return "other"


def _lt(n, i, v, f, t):
    if n != int(n):
        return "many"
    m10, m100 = int(n) % 10, int(n) % 100
    if m10 == 1 and not _in(m100, 11, 19):
        return "one"
    if _in(m10, 2, 9) and not _in(m100, 11, 19):
        return "few"
    return "other"


def _lv(n, i, v, f, t):
    m10, m100 = int(n) % 10, int(n) % 100
    if n == int(n) and (m10 == 0 or _in(m100, 11, 19)):
        return "zero"
    if v == 2 and _in(f % 100, 11, 19):
        return "zero"
    if (n == int(n) and m10 == 1 and m100 != 11) or \
       (v == 2 and f % 10 == 1 and f % 100 != 11) or (v != 2 and f % 10 == 1):
        return "one"
    return "other"


def _ro(n, i, v, f, t):
    if i == 1 and v == 0:
        return "one"
    if v != 0 or n == 0 or (n != 1 and n == int(n) and _in(int(n) % 100, 1, 19)):
        return "few"
    return "other"


def _ar(n, i, v, f, t):
    if n != int(n):
        return "other"
    m100 = int(n) % 100
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if _in(m100, 3, 10):
        return "few"
    if _in(m100, 11, 99):
        return "many"
    return "other"


def _fil(n, i, v, f, t):               # fil, tl
    if v == 0:
        return "one" if i in (1, 2, 3) or i % 10 not in (4, 6, 9) else "other"
    return "one" if f % 10 not in (4, 6, 9) else "other"


def _mt(n, i, v, f, t):
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if n == int(n) and (n == 0 or _in(n % 100, 3, 10)):
        return "few"
    return "many" if n == int(n) and _in(n % 100, 11, 19) else "other"


def _gd(n, i, v, f, t):
    if n != int(n):
        return "other"
    if n in (1, 11):
        return "one"
    if n in (2, 12):
        return "two"
    return "few" if _in(n, 3, 10) or _in(n, 13, 19) else "other"


def _n01(n, i, v, f, t):               # ak, ln, mg, pa, ti, wa, nso, guw, bho
    return "one" if n in (0, 1) else "other"


def _cy(n, i, v, f, t):
    return {0: "zero", 1: "one", 2: "two", 3: "few", 6: "many"}.get(n, "other") if n == int(n) else "other"


def _ga(n, i, v, f, t):
    if n != int(n):
        return "other"
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if _in(n, 3, 6):
        return "few"
    return "many" if _in(n, 7, 10) else "other"


class LangRule:
    def __init__(self, code, cats, fn, optional=(), note="", profile="cldr", allowed=None):
        self.code = code
        self.profile = profile
        self.categories = tuple(c for c in CATEGORIES if c in cats)
        self.fn = fn                           # None: category set only, no number rule transcribed
        self.optional = tuple(optional)        # categories only reachable by fractions / huge numbers
        self.required = tuple(c for c in self.categories if c not in self.optional)
        self.note = note
        # categories that are acceptable in a catalog although `categories` does not list them
        self.allowed = tuple(c for c in CATEGORIES if c in (allowed if allowed is not None else self.categories))

    def category(self, number):
        """Category of a number, or None when this entry has no number rule (category set only)."""
        return self.fn(*operands(number)) if self.fn else None


OTHER_ONLY = ("ja", "zh", "ko", "vi", "th", "id", "ms", "my", "lo", "km", "jv", "yue")
ONE_I1V0 = ("en", "de", "nl", "sv", "fi", "et", "gl", "ur", "ia", "sc", "sw", "fy", "yi", "ast")
ONE_N1 = ("tr", "hu", "el", "bg", "eu", "ka", "sq", "az", "kk", "ky", "mn", "ta",
          "te", "uz", "ml", "ne", "nb", "no", "nn", "mr", "af", "ps", "ha", "so", "ku", "or", "xh", "eo", "ug", "tk", "lb")
ONE_I01 = ("hi", "bn", "fa", "gu", "kn", "zu", "am", "as")
ONE_I_0_1 = ("hy", "kab", "ff")
ONE_N01 = ("ak", "ln", "mg", "pa", "ti", "wa", "nso")

LANGS = {}


def _add(code, cats, fn, optional=(), note=""):
    LANGS[code] = LangRule(code, cats, fn, optional, note)


for _c in OTHER_ONLY:
    _add(_c, ("other",), _other)
for _c in ONE_I1V0:
    _add(_c, ("one", "other"), _one_i1v0)
for _c in ONE_N1:
    _add(_c, ("one", "other"), _one_n1)
for _c in ONE_I01:
    _add(_c, ("one", "other"), _one_i01)
for _c in ONE_I_0_1:
    _add(_c, ("one", "other"), _one_i_0_1)
for _c in ONE_N01:
    _add(_c, ("one", "other"), _n01)
for _c in ("fil", "tl"):
    _add(_c, ("one", "other"), _fil)
_add("mt", ("one", "two", "few", "many", "other"), _mt)
_add("gd", ("one", "two", "few", "other"), _gd)
_add("da", ("one", "other"), _da)
_add("is", ("one", "other"), _is)
_add("mk", ("one", "other"), _mk)
_add("fr", ("one", "many", "other"), _fr, optional=("many",), note="many = round millions only")
_add("pt", ("one", "many", "other"), _pt, optional=("many",), note="many = round millions only")
_add("pt-PT", ("one", "many", "other"), _pt_pt, optional=("many",), note="many = round millions only")
_add("es", ("one", "many", "other"), _es, optional=("many",), note="many = round millions only")
_add("it", ("one", "many", "other"), _it_ca, optional=("many",), note="many = round millions only")
_add("ca", ("one", "many", "other"), _it_ca, optional=("many",), note="many = round millions only")
_add("he", ("one", "two", "other"), _he)
_add("cs", ("one", "few", "many", "other"), _cs_sk, optional=("many",), note="many = fractions only")
_add("sk", ("one", "few", "many", "other"), _cs_sk, optional=("many",), note="many = fractions only")
_add("pl", ("one", "few", "many", "other"), _pl)
_add("ru", ("one", "few", "many", "other"), _ru_uk)
_add("uk", ("one", "few", "many", "other"), _ru_uk)
_add("be", ("one", "few", "many", "other"), _be)
_add("sl", ("one", "two", "few", "other"), _sl)
for _c in ("hr", "sr", "bs"):
    _add(_c, ("one", "few", "other"), _hr_sr_bs)
_add("lt", ("one", "few", "many", "other"), _lt, optional=("many",), note="many = fractions only")
_add("lv", ("zero", "one", "other"), _lv)
_add("ro", ("one", "few", "other"), _ro)
_add("ar", ("zero", "one", "two", "few", "many", "other"), _ar)
_add("cy", ("zero", "one", "two", "few", "many", "other"), _cy)
_add("ga", ("one", "two", "few", "many", "other"), _ga)

# BEGIN GENERATED CLDR48_CATEGORIES (generated once; refresh by hand against Intl.PluralRules of a newer CLDR)
# category sets from Node Intl.PluralRules (CLDR 48); languages with a hand-written rule are not listed
CLDR48_CATEGORIES = {
    "an": "one,other", "ars": "zero,one,two,few,many,other", "asa": "one,other", "bal": "one,other",
    "bem": "one,other", "bez": "one,other", "bh": "one,other", "bho": "one,other", "bm": "other", "bo": "other",
    "br": "one,two,few,many,other", "brx": "one,other", "ce": "one,other", "ceb": "one,other", "cgg": "one,other",
    "chr": "one,other", "ckb": "one,other", "cv": "zero,one,other", "doi": "one,other", "dsb": "one,two,few,other",
    "dv": "one,other", "dz": "other", "ee": "one,other", "fo": "one,other", "fur": "one,other", "gom": "one,other",
    "gsw": "one,other", "guw": "one,other", "gv": "one,two,few,many,other", "haw": "one,other",
    "hsb": "one,two,few,other", "ig": "other", "ii": "other", "in": "other", "io": "one,other",
    "iu": "one,two,other", "iw": "one,two,other", "jbo": "other", "jgo": "one,other", "ji": "one,other",
    "jmc": "one,other", "jw": "other", "kaj": "one,other", "kcg": "one,other", "kde": "other", "kea": "other",
    "kkj": "one,other", "kl": "one,other", "kok": "one,other", "ks": "one,other", "ksb": "one,other",
    "ksh": "zero,one,other", "kw": "zero,one,two,few,many,other", "lag": "zero,one,other", "lg": "one,other",
    "lij": "one,other", "lkt": "other", "lld": "one,many,other", "mas": "one,other", "mgo": "one,other",
    "mo": "one,few,other", "nah": "one,other", "naq": "one,two,other", "nd": "one,other", "nnh": "one,other",
    "nqo": "other", "nr": "one,other", "ny": "one,other", "nyn": "one,other", "om": "one,other", "os": "one,other",
    "osa": "other", "pap": "one,other", "pcm": "one,other", "prg": "zero,one,other", "rm": "one,other",
    "rof": "one,other", "root": "other", "rwk": "one,other", "sah": "other", "saq": "one,other",
    "sat": "one,two,other", "scn": "one,many,other", "sd": "one,other", "sdh": "one,other", "se": "one,two,other",
    "seh": "one,other", "ses": "other", "sg": "other", "sgs": "one,two,few,many,other", "sh": "one,few,other",
    "shi": "one,few,other", "si": "one,other", "sma": "one,two,other", "smi": "one,two,other",
    "smj": "one,two,other", "smn": "one,two,other", "sms": "one,two,other", "sn": "one,other", "ss": "one,other",
    "ssy": "one,other", "st": "one,other", "su": "other", "syr": "one,other", "teo": "one,other", "tig": "one,other",
    "tn": "one,other", "to": "other", "tpi": "other", "ts": "one,other", "tzm": "one,other", "ve": "one,other",
    "vec": "one,many,other", "vo": "one,other", "vun": "one,other", "wae": "one,other", "wo": "other",
    "xog": "one,other", "yo": "other",
}
# END GENERATED CLDR48_CATEGORIES

for _c, _cats in CLDR48_CATEGORIES.items():
    if _c not in LANGS:
        _add(_c, tuple(_cats.split(",")), None, note="category set only: no number rule transcribed")

# gettext nplurals for the Plural-Forms header, only where well known.
GETTEXT_NPLURALS = {
    "en": 2, "de": 2, "nl": 2, "sv": 2, "fr": 2, "es": 2, "it": 2, "pt": 2,
    "cs": 3, "sk": 3, "pl": 3, "ru": 3, "uk": 3, "ar": 6, "ja": 1, "zh": 1,
    "ko": 1, "vi": 1, "tr": 2, "sl": 4, "ro": 3, "lt": 3, "lv": 3, "hr": 3,
    "gd": 4, "mt": 4, "ga": 5,
}

_TAG = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*$")


def normalize(code):
    """'pt_BR' -> 'pt-BR'; returns None for an unusable code."""
    if not code or not _TAG.match(code):
        return None
    parts = code.replace("_", "-").split("-")
    return "-".join([parts[0].lower()] + parts[1:])


# ---- Localazy profile -------------------------------------------------------

_LZ_FILE = "localazy_plural_forms.json"
_LZ = []


def localazy_data():
    """The parsed localazy_plural_forms.json next to this module, or None when it is absent."""
    if not _LZ:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), _LZ_FILE)
        try:
            with open(path, encoding="utf-8") as fh:
                _LZ.append(json.load(fh))
        except (OSError, ValueError):
            _LZ.append(None)
    return _LZ[0]


def localazy_forms(code):
    """Localazy's default forms for a language tag: (forms, "data"|"default") or None if the language is unknown.

    Mirrors Localazy's lookup order (code reading): `lang_region`, then `lang`.
    A language Localazy knows but has no plural data for gets ("other",) only.
    """
    data = localazy_data()
    norm = normalize(code)
    if data is None or not norm:
        return None
    parts = norm.lower().split("-")
    forms = data["forms"]
    cands = []
    if len(parts) > 1 and not (len(parts[1]) == 4 and parts[1].isalpha()):   # script subtags are ignored
        cands.append("%s_%s" % (parts[0], parts[1]))
    cands.append(parts[0])
    for cand in cands:
        if cand in forms:
            return tuple(forms[cand]), "data"
    if parts[0] in data["base_languages"]["without_data"]:
        return tuple(data["default_forms_without_data"]), "default"
    return None


def _localazy_fn(code, forms, base):
    special = {"he": _he_localazy, "iw": _he_localazy, "mt": _mt_localazy, "is": _is_localazy}.get(code)
    if special:
        return special
    if len(forms) == 1:
        return _other
    if base is None or base.fn is None:
        return None

    def fn(n, i, v, f, t, _b=base.fn, _forms=forms):
        c = _b(n, i, v, f, t)
        if c in _forms:
            return c
        if c == "other":
            return _forms[-1]               # last listed form is the default [code reading]
        return "other" if "other" in _forms else _forms[-1]
    return fn


def _localazy_rule(code):
    got = localazy_forms(code)
    if got is None:
        return None
    forms, how = got
    norm = normalize(code)
    primary = norm.split("-")[0].lower()
    base = lookup(code, "cldr")
    key = norm if norm in LANGS else primary
    cldr_cats = base.categories if base else ()
    note = ("Localazy default forms (%s); a Custom plural or GET /projects/{id}/plurals gives the project's real forms"
            % ("no plural data for this language: other only" if how == "default" else "plural_forms data"))
    fn = _localazy_fn(primary if primary in ("he", "iw", "mt", "is") else key, forms, base)
    return LangRule(key, forms, fn, (), note, profile="localazy", allowed=tuple(set(forms) | set(cldr_cats)))


_TAG_OK = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*$")


def lookup(code, profile="cldr"):
    """Find the rule for a language tag: full tag first (pt-PT), then primary subtag."""
    if profile == "localazy":
        return _localazy_rule(code)
    if profile != "cldr":
        raise ValueError("unknown profile %r (use cldr or localazy)" % profile)
    norm = normalize(code)
    if not norm:
        return None
    parts = norm.split("-")
    if len(parts) > 1:
        for cand in ("-".join([parts[0], parts[1].upper()]), norm):
            if cand in LANGS:
                return LANGS[cand]
    return LANGS.get(parts[0])


def category(code, number, profile="cldr"):
    rule = lookup(code, profile)
    if rule is None:
        raise KeyError("unknown language: %s" % code)
    return rule.category(number)


_INTS = list(range(0, 201)) + [1000, 1000000, 1000001]
_DECIMALS = ["0.0", "0.1", "0.5", "1.0", "1.5", "2.5", "10.5"]


def examples(code, per_category=4, profile="cldr"):
    rule = lookup(code, profile)
    if rule is None:
        raise KeyError("unknown language: %s" % code)
    out = {c: [] for c in rule.categories}
    if rule.fn is None:                     # category set only: show Localazy's own samples when we have them
        data = localazy_data()
        sm = ((data or {}).get("samples") or {}).get(code.replace("-", "_").lower(), {}) if profile == "localazy" else {}
        for c in rule.categories:
            vals = (sm.get(c, {}).get("integer", []) + sm.get(c, {}).get("decimal", []))[:per_category]
            out[c] = list(vals)
        return out
    for x in _INTS + _DECIMALS:
        c = rule.category(x)
        if c in out and len(out[c]) < per_category:
            out[c].append(str(x))
    return out


if __name__ == "__main__":
    import sys
    prof = "localazy" if "--localazy" in sys.argv else "cldr"
    for code in [a for a in sys.argv[1:] if not a.startswith("--")]:
        print(code, examples(code, profile=prof))
