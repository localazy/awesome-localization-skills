"""What ships: the languages each environment enables, the context of concern C7 and of C1's severity. Read-only and bounded.

  locales_per_environment(scan)  from `.env*` files (VITE_AVAILABLE_LOCALES, NEXT_PUBLIC_LOCALES and any *_LOCALES,
                                 *_LANGUAGES or *_LANGS key), inline assignments in package.json scripts, shell scripts and CI
                                 files, and the `locales: [...]` list of an i18n, nuxt, next, astro or vite config.
  summarise_environments(entries)  production per folder (its own .env.production, else its .env), the languages per
                                 environment, every language enabled anywhere.

Paths in the entries are repository-relative; the caller prints them through routes.show_path. A library of check_health.py.
"""
import sys
sys.dont_write_bytecode = True
import os
import re

LANG_TOKEN = r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4})*"
LANG_TOKEN_RX = re.compile(r"^" + LANG_TOKEN + r"$")
ENV_LINE_RX = re.compile(r"^\s*(?:export\s+)?([A-Za-z][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
LOCALE_LIST_KEY_RX = re.compile(r"(?:^|_)(?:LOCALES|LANGUAGES|LANGS)$", re.I)
INLINE_ASSIGN_RX = re.compile(
    r"\b([A-Z][A-Z0-9_]*_(?:LOCALES|LANGUAGES|LANGS))\b[\"']?\s*[=:]\s*[\"']?(" + LANG_TOKEN +
    r"(?:\s*,\s*" + LANG_TOKEN + r")*)")
CONFIG_NAME_RX = re.compile(
    r"^(?:nuxt|next|astro|vite|vue|svelte|angular|gatsby|remix|i18n|i18next|next-i18next|lingui|intlayer)(?:[.-][\w.-]*)?\.(?:[cm]?[jt]s|json)$",
    re.I)
CONFIG_LIST_RX = re.compile(
    r"\b(?:availableLocales|supportedLocales|supportedLngs|availableLanguages|supportedLanguages|locales)\b[\"']?\s*[:=]\s*\[(.{0,800}?)\]", re.S)
CODE_FIELD_RX = re.compile(r"\bcode\s*:\s*[\"']([^\"']+)[\"']")
QUOTED_RX = re.compile(r"[\"']([^\"'\s]{2,12})[\"']")
MAX_CONFIG_BYTES = 200000
CI_HINTS = (".github/workflows/", ".gitea/workflows/", ".forgejo/workflows/", ".gitlab-ci", ".gitlab/ci/", "jenkinsfile",
            "bitbucket-pipelines", "azure-pipelines", ".circleci/", ".travis", ".drone", "codemagic", "buildspec")
ENV_WORDS = (("production", re.compile(r"prod|release", re.I)), ("staging", re.compile(r"stag", re.I)),
             ("development", re.compile(r"dev", re.I)), ("test", re.compile(r"e2e|test", re.I)))
# The names a `.env.<name>` file may print with: these fixed words (and the aliases they stand for). Any other name can be a
# host, a customer or a branch, so the report calls it OTHER_ENV and never prints it.
ENV_NAMES = {"production": "production", "prod": "production", "staging": "staging", "stage": "staging",
             "development": "development", "dev": "development", "test": "test", "testing": "test", "e2e": "e2e",
             "local": "local", "preview": "preview", "ci": "ci", "qa": "qa", "uat": "uat", "demo": "demo"}
OTHER_ENV = "another environment"


def norm_lang(tok):
    return tok.strip().replace("_", "-")


def lang_in(lang, langs):
    """`en-US` counts as shipped when `en` is; a bare `en` when only `en-US` is; two explicit regions or scripts only when they
    are the same (`pt-BR` is not shipped by `pt-PT`)."""
    low = lang.lower()
    base = low.split("-")[0]
    return any(x.lower() == low or (x.lower().split("-")[0] == base and ("-" not in x or "-" not in low)) for x in langs)


def env_of_file(rel):
    """The environment of a `.env*` file name, one of ENV_NAMES' words or OTHER_ENV, or None (an example, sample or template
    file ships nothing)."""
    base = os.path.basename(rel)
    if not (base == ".env" or base.startswith(".env.")) or re.search(r"\.(example|sample|template|dist)$", base):
        return None
    if base == ".env":
        return "default"
    rest = base[len(".env."):]
    if rest.endswith(".local"):
        rest = rest[:-len(".local")]
    if not rest:
        return "local override"
    return ENV_NAMES.get(rest.lower(), OTHER_ENV)


def _split_value(val):
    val = re.sub(r"\s+#.*$", "", val).strip().strip("\"'")
    toks = [t for t in re.split(r"[\s,;|]+", val) if t]
    if toks and all(LANG_TOKEN_RX.match(t) for t in toks):
        return [norm_lang(t) for t in toks]
    return None


def _env_guess(line, fallback):
    for name, rx in ENV_WORDS:
        if rx.search(line):
            return name
    return fallback


def _env_file_entry(scan, rel, env):
    text = scan.read(rel, 100000)
    for i, line in enumerate((text or "").splitlines(), 1):
        m = ENV_LINE_RX.match(line)
        if m and not line.lstrip().startswith("#") and LOCALE_LIST_KEY_RX.search(m.group(1)):
            toks = _split_value(m.group(2))
            if toks:
                return {"env": env, "dir": os.path.dirname(rel), "file": rel, "line": i, "locales": toks, "kind": "env"}
    return None


def locales_per_environment(scan):
    """[{env, dir, file, line, locales, kind}]: every language list the repository shows (kind env, script, ci or config)."""
    entries = []
    for rel in scan.files:
        base = os.path.basename(rel)
        env = env_of_file(rel)
        if env is not None:
            e = _env_file_entry(scan, rel, env)
            if e:
                entries.append(e)
            continue
        low = rel.lower()
        is_ci = any(h in low for h in CI_HINTS)
        is_script = base == "package.json" or base.lower().startswith(("makefile", "dockerfile")) or base.endswith((".sh", ".bash"))
        if is_ci or is_script:
            text = scan.read(rel, 400000) or ""
            up = text.upper()
            if "LOCALES" in up or "LANGUAGES" in up or "LANGS" in up:
                for i, line in enumerate(text.splitlines(), 1):
                    m = INLINE_ASSIGN_RX.search(line)
                    if m and not line.lstrip().startswith("#"):
                        kind = "script" if is_script else "ci"
                        entries.append({"env": _env_guess(line, kind), "dir": os.path.dirname(rel), "file": rel, "line": i,
                                        "locales": [norm_lang(t) for t in re.split(r"\s*,\s*", m.group(2))], "kind": kind})
            continue
        if CONFIG_NAME_RX.match(base):
            text = scan.read(rel, MAX_CONFIG_BYTES) or ""
            m = CONFIG_LIST_RX.search(text)
            if not m:
                continue
            toks = CODE_FIELD_RX.findall(m.group(1)) or [t for t in QUOTED_RX.findall(m.group(1)) if LANG_TOKEN_RX.match(t)]
            toks = [norm_lang(t) for t in toks if LANG_TOKEN_RX.match(t)]
            if toks:
                entries.append({"env": "all (config)", "dir": os.path.dirname(rel), "file": rel,
                                "line": text[:m.start()].count("\n") + 1, "locales": toks, "kind": "config"})
    return entries


def summarise_environments(entries):
    """{"entries", "production": [langs] or None, "production_at": [(file, line, inherited)], "enabled_anywhere", "by_env"}."""
    by_env, enabled = {}, []
    for e in entries:
        lst = by_env.setdefault(e["env"], [])
        for t in e["locales"]:
            if t not in lst:
                lst.append(t)
            if t not in enabled:
                enabled.append(t)
    prod, at = [], []
    for d in sorted({e["dir"] for e in entries if e["kind"] == "env"}):
        own = [e for e in entries if e["dir"] == d and e["kind"] == "env" and e["env"] == "production"]
        base = [e for e in entries if e["dir"] == d and e["kind"] == "env" and e["env"] == "default"]
        pick = own or base                      # Vite, Next and Nuxt read `.env` in every mode
        if pick:
            prod.extend(t for t in pick[0]["locales"] if t not in prod)
            at.append((pick[0]["file"], pick[0]["line"], not own))
    if not prod:
        for e in entries:
            if e["kind"] in ("script", "ci") and e["env"] == "production":
                prod.extend(t for t in e["locales"] if t not in prod)
                at.append((e["file"], e["line"], False))
    return {"entries": entries, "production": prod or None, "production_at": at, "enabled_anywhere": enabled, "by_env": by_env}
