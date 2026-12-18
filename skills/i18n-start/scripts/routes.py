"""The tables of i18n-start: the four states, the first hand-off per state, the translation-tool file names, the languages and
the vocabulary of what the output may print. references/routes.json is generated from them (check_health.py --dump-routes)
and the tests compare the two. A library of check_health.py: no command line of its own.

What the output may print (one rule for JSON, text, stdout and stderr): counts, states, flags, concern ids, rule names and
fixed sentences from these tables; locale codes that match LOCALE_RX; repository-relative paths whose every component is
permitted by its role (a conventional folder name, a locale folder, a conventional file name, `<locale>.<catalog
extension>`, a translation-tool file name). Any other component is printed as `<dir>` or `<file>` (a known extension is
kept: `<file>.json`). Never a key, a string value, a code literal, an absolute path, a URL or a host.
"""
import sys
sys.dont_write_bytecode = True
import os
import re

STATES = (
    ("nothing-to-classify", "no UI code, no i18n library, no catalog"),
    ("not-internationalized", "UI code, no i18n library, no catalog"),
    ("source-only", "an i18n library or a source catalog, no target catalog"),
    ("translated", "at least one target catalog"),
)
STATE_NAMES = tuple(s for s, _ in STATES)
# states that rest on something NOT being found: a scan that hit a cap marks them `incomplete evidence`
ABSENCE_STATES = ("nothing-to-classify", "not-internationalized", "source-only")
# the first hand-off of each state (the health check adds the owners of its findings)
STATE_NEXT = {
    "nothing-to-classify": [],
    "not-internationalized": [
        {"skill": "i18n-scan-patterns", "why": "confirm which strings are user-facing before anything moves"},
        {"skill": "i18n-externalize-strings", "why": "move them into the i18n library's catalogs"},
    ],
    "source-only": [
        {"skill": "i18n-extract-glossary", "why": "terminology before translation starts"},
        {"skill": "i18n-write-style-guide", "why": "tone and forms of address before translation starts"},
    ],
    "translated": [
        {"skill": "i18n-lint-catalogs", "why": "check the translated catalogs against the source"},
    ],
}
QUESTIONS = (
    "What are you building, and where is the application code? Point me at its folder.",
    "Is this the root of the repository? Run from the root so every package is seen.",
)

# The health check: eight concerns, checked for every scope in source-only or translated. `owners` is in order (first =
# primary); a concern no skill in this set owns has `"owners": []` and a fixed `advice` sentence instead. skills/catalog.json
# carries the same list (tools/lint_skillset.py compares every field with references/routes.json).
CONCERNS = [
    {"id": "C1", "name": "Catalog integrity", "owners": ["i18n-lint-catalogs", "i18n-write-plurals-icu"],
     "probe": "per target catalog against its source: missing keys per language (each over its own source keys, whole absent "
              "files counted), keys the source no longer has, placeholder and tag mismatches as N (html, other) with "
              "html-in-translation by the lint's rule, plural-literal-one source strings, and an estimate of unused keys; each "
              "defect placed in the languages that scope's production ships (C7)",
     "severity_rule": "high: any placeholder or tag mismatch or html-in-translation in a language the scope's production ships, "
                      "or when its production languages are not found; medium: the same only in languages production does not "
                      "ship (staging/dev only), keys the source no longer has or plural-literal-one; low: only missing keys; ok: "
                      "none; unknown: no catalog pair readable",
     "report": ["placeholder and tag mismatches as N (html, other), with the files that hold them",
                "missing keys per language over its own source keys (whole absent files counted) and keys the source no longer has",
                "plural-literal-one with its count, a real finding and never noise",
                "the unused-key estimate, and the list from the lint's --unused run"]},
    {"id": "C2", "name": "Strings in code", "owners": ["i18n-scan-patterns", "i18n-externalize-strings", "i18n-write-plurals-icu"],
     "probe": "capped regex counts over the UI and script files: literal UI text, concatenation around t(), manual plural "
              "conditionals; a pointer, not a scan",
     "severity_rule": "high: 50 or more hits; medium: 10 or more; low: 1 to 9; unknown: no cheap signal",
     "report": ["the counts per kind and the files with the most hits", "the scan's top rules with their counts"]},
    {"id": "C3", "name": "Terminology", "owners": ["i18n-extract-glossary"],
     "probe": "glossary or terminology files in the repository; brand-like terms (CamelCase, capitalised mid-sentence, acronyms) "
              "used twice or more in the source strings, counted and never printed",
     "severity_rule": "ok: a glossary file is in the repository; medium: none and 5 or more brand-like terms; low: none and fewer",
     "report": ["whether a glossary file is in the repository", "the count of brand-like terms; the judged shortlist comes from the "
                "glossary skill"]},
    {"id": "C4", "name": "Style and tone", "owners": ["i18n-write-style-guide"],
     "probe": "a style-guide file in the repository (STYLE*.md, *style-guide*, docs/**/style*); the number of target languages",
     "severity_rule": "ok: a style-guide file is in the repository; medium: none and two or more target languages; low: none and "
                      "fewer",
     "report": ["whether a style-guide file is in the repository", "the number of target languages that share one tone"]},
    {"id": "C5", "name": "Translator context", "owners": [], "must_state": ["repo files"],
     "advice": "Add a translator note, in the catalog format's own note syntax, to short or ambiguous strings; notes kept in a "
               "translation tool cannot be seen in repo files.",
     "probe": "translator notes in repo files, in the format's own syntax (PO #., XLIFF note, ARB @key description, Android and "
              ".strings comments, Xcode String Catalog comment), against the source strings; label-like strings (three words or "
              "fewer, no placeholder); a format without note syntax (plain JSON, YAML, properties) is unknown, never zero",
     "severity_rule": "high: no notes in repo files and 20 or more label-like strings; medium: notes cover under 10% of the "
                      "label-like strings, or none at all with 10 or more strings; low: otherwise; unknown: no format with note "
                      "syntax",
     "report": ["notes found in repo files against the source strings, per format; a format without note syntax is unknown",
                "the label-like strings, the likeliest to be mistranslated without a note"]},
    {"id": "C6", "name": "Credentials in translation-tool files", "owners": [],
     "advice": "This check does not open translation-tool files; make sure they hold no token and that a keys file is not tracked.",
     "probe": "translation-tool files are recognised by name and never opened: only their absence is checked",
     "severity_rule": "ok when no translation-tool file is seen by name; unknown when one is: a file name cannot show whether a credential is inside",
     "report": ["none found by name when no translation-tool file is seen, else the number seen and the fixed advice sentence"]},
    {"id": "C7", "name": "What ships", "owners": [], "must_state": ["file:line"],
     "advice": "Keep the list of languages each environment ships in the repository (an env file, a build script or the i18n "
               "config), so a check can tell which catalog defects reach users.",
     "probe": "the languages each environment enables, per scope, with file:line: .env* files, inline assignments in package "
              "scripts and CI files, the locales list of an i18n, nuxt, next, astro or vite config; evidence at the repository "
              "root applies to a scope only when the repository has one scope",
     "severity_rule": "ok: a language list is found for the scope (context for C1); unknown: none is found, and C1 keeps its full "
                      "severity",
     "report": ["the languages each environment enables and which production ships, per scope, with file:line"]},
    {"id": "C8", "name": "CI checks", "owners": ["i18n-lint-catalogs"],
     "probe": "whether a CI workflow, or a package script a workflow runs, checks the catalogs (a catalog lint, a missing- or "
              "unused-key check)",
     "severity_rule": "ok: a check runs in CI; low: CI is configured and nothing in it checks the catalogs; unknown: no CI "
                      "configuration found",
     "report": ["the CI files found and whether one checks the catalogs", "the lint's CI section as the way to add the check"]},
]
CONCERN_BY_ID = {c["id"]: c for c in CONCERNS}
# Do first: severity first (high, medium, low), then this rank within a severity. C6 is never in Do first.
CONCERN_RANK = ["C1", "C5", "C2", "C3", "C4", "C8", "C7"]

# Ready commands: the first runnable step of each owner, in the form tools/lint_skillset.py checks (every flag exists in the
# owner's script and its --help). check_health.py builds the real argument lists and prints one only when it is runnable and
# safe; otherwise the owner's fixed MANUAL step. `<skills>` is printed as "$I18N_SKILLS" ({skills} in JSON).
COMMANDS = {
    "i18n-lint-catalogs": [{"scope": "scope", "template": "python3 -B <skills>/i18n-lint-catalogs/scripts/lint_catalog.py --no-config "
                            "--source {src} --source-lang {lang} --targets {targets} --unused {code} --missing-keys --format text"}],
    "i18n-scan-patterns": [{"scope": "scope", "template": "python3 -B <skills>/i18n-scan-patterns/scripts/scan.py --no-all-scopes {paths} "
                            "--source-lang {lang} --format text"}],
    "i18n-externalize-strings": [{"scope": "scope", "template": "python3 -B <skills>/i18n-externalize-strings/scripts/find_candidates.py "
                                  "{paths} --format text"}],
    "i18n-extract-glossary": [{"scope": "scope", "template": "python3 -B <skills>/i18n-extract-glossary/scripts/extract_terms.py {src} "
                               "--source-lang {lang} --format json --no-project-signals"}],
    "i18n-write-style-guide": [{"scope": "scope", "template": "python3 -B <skills>/i18n-write-style-guide/scripts/collect_evidence.py "
                                "{catalogs} --source-lang {lang}"}],
}
SCRIPTS = {"i18n-lint-catalogs": "lint_catalog.py", "i18n-scan-patterns": "scan.py", "i18n-externalize-strings": "find_candidates.py",
           "i18n-extract-glossary": "extract_terms.py", "i18n-write-style-guide": "collect_evidence.py", "i18n-write-plurals-icu": None}
# The fixed manual step of each owner, printed instead of a command that cannot be both runnable and safe (problem-map.md has the
# same sentences).
MANUAL = {
    "i18n-lint-catalogs": "lint each catalog set by hand: name the source file, its language and the target files, and pass --no-config",
    "i18n-scan-patterns": "scan the code folders of this package that hold no translation-tool file, naming each folder",
    "i18n-externalize-strings": "run the candidate finder on the code folders of this package that hold no translation-tool file",
    "i18n-extract-glossary": "extract the glossary pool from the source catalog files themselves, with the source language named",
    "i18n-write-style-guide": "collect the style evidence from a folder that holds only JSON catalogs, with the source language named",
    "i18n-write-plurals-icu": "rewrite the plural messages one at a time, when a plural form is missing or hand-rolled",
}
LINT_UPDATE = "update the skill set: this lint would read a translation-tool config"
# A run on a sub-folder below the repository root prints no command: the paths would be relative to that folder, the commands
# run from the root
SUBFOLDER_STEP = "rerun this check from the repository root: a sub-folder run prints no command"
# A command whose input catalog does not parse would fail: this fixed step instead
REPAIR_STEP = "repair the catalog files that do not parse, then rerun this check"
PREREQUISITE = "Run from the repository root with I18N_SKILLS set to the folder that holds the skills."
NOTHING_FIRST = "nothing to fix first"

# Translation-tool files are recognised by NAME and never opened. The same table, matched the same way, is
# lint_catalog.TOOL_FILES of i18n-lint-catalogs (a test compares the two when both skills are installed).
TOOL_FILES = {
    ".phrase.yml": "Phrase",
    ".tx/config": "Transifex",
    ".weblate": "Weblate",
    ".weblate.ini": "Weblate",
    "crowdin.yaml": "Crowdin",
    "crowdin.yml": "Crowdin",
    "localazy.json": "Localazy",
    "localazy.keys.json": "Localazy",
    "weblate.ini": "Weblate",
}
TOOL_FILE_NAMES = tuple(sorted(TOOL_FILES))


def tool_file(path):
    """The TOOL_FILES name of `path` (its name, or for `.tx/config` its last two parts, in any letter case), else None."""
    parts = path.replace(os.sep, "/").replace("\\", "/").lower().split("/")
    if parts[-1] in TOOL_FILES:
        return parts[-1]
    two = "/".join(parts[-2:])
    return two if two in TOOL_FILES else None


LANGS = set("""aa ab af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el
en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv ka
kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn
no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te
tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu fil yue haw ceb""".split())
# synthetic codes some tools use for a source written by developers (xxa) or custom locales: a language like any other here
PSEUDO_LANGS = {"xxa", "xxb", "xxc", "xxd", "xxe", "xxf", "xxg"}
SCRIPT_SUBTAGS = {"hans", "hant", "latn", "cyrl", "arab", "deva", "hebr", "jpan", "kore", "thai", "grek", "beng", "guru", "taml",
                  "armn", "geor", "ethi", "khmr", "laoo", "mong", "tibt", "sinh", "orya", "telu", "knda", "mlym", "gujr"}
LANG_RX = re.compile(r"^([A-Za-z]{2,3})(?:[-_](?:[A-Za-z]{4}|[A-Za-z]{2}|[0-9]{3}))*$")
# what the output prints as a locale: a language subtag with at most one script or region subtag
LOCALE_RX = re.compile(r"^[A-Za-z]{2,3}([-_]([A-Za-z]{4}|[A-Za-z]{2}|[0-9]{3}))?$")
# folders whose presence above a locale-shaped folder makes that folder a catalog's language folder (the scan's layout rule)
HINT_DIRS = {"locales", "locale", "lang", "langs", "languages", "i18n", "translations", "messages", "l10n", "res",
             "intl", "strings", "resources", "lproj", "values"}
FOLDER_CATALOG_EXT = (".json", ".arb", ".po", ".properties", ".yml", ".yaml", ".xlf", ".xliff")


def lang_token(tok):
    """`tok` as a language code (`pt-BR`, `zh-Hans`, `xxa`), or None: a known language, optional script, region or number."""
    m = LANG_RX.match(tok or "")
    if not m:
        return None
    if any(len(x) == 4 and x.isalpha() and x.lower() not in SCRIPT_SUBTAGS for x in re.split(r"[-_]", tok)[1:]):
        return None                       # `en-home`, `en-only`: a folder name, not a language
    if m.group(1).lower() not in LANGS and tok.lower() not in PSEUDO_LANGS:
        return None
    return tok.replace("_", "-")


def show_locale(code):
    return code if isinstance(code, str) and LOCALE_RX.match(code) else "<locale>"


def printable_locale(code):
    """A known language with at most one script or region subtag: the only locale a path component may show."""
    return bool(code) and bool(LOCALE_RX.match(code)) and bool(lang_token(code))


def language_folder(parts):
    """The index of a catalog file's own language folder (`locales/de/common.json`, `locale/de/LC_MESSAGES/x.po`), read the
    way the scan reads the layout; None when the file is not such a catalog or names its language itself."""
    name = parts[-1]
    stem, ext = os.path.splitext(name)
    if ext.lower() not in FOLDER_CATALOG_EXT:
        return None
    dirs = parts[:-1]
    hint = any(d.lower() in HINT_DIRS for d in dirs)
    if lang_token(stem) and (hint or "-" in stem or "_" in stem):
        return None                                   # the language is the file name
    m = re.match(r"^(.+?)[._]([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4})?)$", stem)
    if m and hint and lang_token(m.group(2)):
        return None                                   # the language is a suffix of the file name
    for i in range(len(dirs) - 1, -1, -1):
        if lang_token(dirs[i]) and any(d.lower() in HINT_DIRS for d in dirs[:i]):
            return i
    return None


# ---- the path vocabulary ----------------------------------------------------------------------------------------------

DIR_WORDS = set("""src source sources app apps application packages package lib libs web www ui client frontend front backend
server mobile ios android desktop native shared common core components component pages page views view screens screen
layouts layout templates template partials public static assets resources resource res values main java kotlin swift dart
js ts scripts config configs conf settings docs doc documentation site website blog admin dashboard portal api services
service modules module features feature plugins plugin widgets widget extensions locales locale lang langs language
languages i18n l10n intl translations translation messages strings text texts content contents copy .github workflows
.gitlab .circleci ci tools routes router store stores hooks utils util helpers models controllers lc_messages po xliff
flutter emails email mail notifications base styles theme themes style docs-site guides guide marketing landing shell
infra deploy storybook i18next vue react next nuxt svelte angular .tx""".split())
CATALOG_EXT = (".json", ".arb", ".po", ".pot", ".properties", ".yml", ".yaml", ".xml", ".strings", ".stringsdict", ".xlf",
               ".xliff", ".xcstrings", ".toml")
KNOWN_EXT = set(CATALOG_EXT) | {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".html", ".htm", ".astro",
                                ".md", ".py", ".rb", ".php", ".java", ".kt", ".swift", ".dart", ".go", ".cs", ".erb", ".twig",
                                ".txt", ".csv", ".tsv", ".ini", ".sh", ".gradle", ".kts", ".lock"}
ENV_WORDS = ("production", "prod", "staging", "stage", "development", "dev", "local", "test", "preview", "example", "sample",
             "defaults", "ci")
FILE_NAMES = set("""package.json pubspec.yaml build.gradle build.gradle.kts settings.gradle composer.json pyproject.toml Gemfile
go.mod Cargo.toml translation.json translations.json messages.json common.json messages.po messages.pot django.po
djangojs.po strings.xml arrays.xml plurals.xml Localizable.strings Localizable.stringsdict InfoPlist.strings
Localizable.xcstrings l10n.yaml i18n.js i18n.ts i18n.mjs i18n.json i18n.config.js i18n.config.ts i18n.config.mjs
next.config.js next.config.mjs next.config.ts nuxt.config.js nuxt.config.ts vite.config.js vite.config.ts astro.config.mjs
next-i18next.config.js i18next.config.js README.md .env .gitlab-ci.yml Jenkinsfile config.yml bitbucket-pipelines.yml
azure-pipelines.yml .travis.yml buildspec.yml pnpm-workspace.yaml turbo.json nx.json lerna.json rush.json Makefile
ci.yml ci.yaml test.yml tests.yml build.yml deploy.yml release.yml lint.yml main.yml i18n.yml translations.yml check.yml
checks.yml pr.yml STYLE.md STYLEGUIDE.md style-guide.md styleguide.md style.md glossary.csv glossary.tsv glossary.json
glossary.md glossary.yml glossary.yaml terminology.csv terminology.md project.pbxproj""".split())
FILE_NAMES.update(".env.%s" % w for w in ENV_WORDS)
FILE_NAMES.update(n.split("/")[-1] for n in TOOL_FILES)
FILE_NAMES_LOWER = {n.lower() for n in FILE_NAMES}


def dir_ok(part, language_folder=False, platform_folder=False):
    """A folder name the output may print: a conventional name; a locale only where the catalog layout expects its language
    folder (a locale-shaped package folder is `<dir>`); the platform forms `values-<qualifier>` and `<locale>.lproj` only as
    the folder of their own catalog file (platform_folder), with a valid qualifier."""
    low = part.lower()
    if low in DIR_WORDS:
        return True
    if language_folder:
        return printable_locale(part)
    if platform_folder and low.startswith("values-"):
        return _android_locale(part[7:])
    if platform_folder and low.endswith(".lproj"):
        return part[:-6] == "Base" or printable_locale(part[:-6])
    return False


# An Android locale qualifier: `ll`, `ll-rRR`, or the BCP 47 form `b+ll[+Scrp][+RR|+NNN]`
ANDROID_QUALIFIER_RX = re.compile(r"^(?:([a-z]{2,3})(?:-r[A-Z]{2})?|b\+([a-z]{2,3})(?:\+([A-Z][a-z]{3}))?(?:\+(?:[A-Z]{2}|[0-9]{3}))?)$")


def _android_locale(q):
    """A known language, and a script subtag only from SCRIPT_SUBTAGS (`b+fr+Home` is not printed)."""
    m = ANDROID_QUALIFIER_RX.match(q)
    return bool(m) and (m.group(1) or m.group(2)) in LANGS and (not m.group(3) or m.group(3).lower() in SCRIPT_SUBTAGS)


def platform_folder(parts):
    """The index of the platform resource folder that holds the file itself (`values-<qualifier>/<name>.xml`,
    `<locale>.lproj/<name>.strings` or `.stringsdict`), else None."""
    if len(parts) < 2:
        return None
    ext, d = os.path.splitext(parts[-1])[1].lower(), parts[-2].lower()
    if (d.startswith("values-") and ext == ".xml") or (d.endswith(".lproj") and ext in (".strings", ".stringsdict")):
        return len(parts) - 2
    return None


def file_ok(part):
    if part.lower() in FILE_NAMES_LOWER:
        return True
    stem, ext = os.path.splitext(part)
    return ext.lower() in CATALOG_EXT and printable_locale(stem)


def show_part(part, is_file, language_folder=False, platform=False):
    if part in ("", ".", ".."):
        return part
    if is_file:
        if file_ok(part):
            return part
        ext = os.path.splitext(part)[1]
        return "<file>" + (ext if ext.lower() in KNOWN_EXT else "")
    return part if dir_ok(part, language_folder, platform) else "<dir>"


def show_path(rel, is_file=True):
    """A repository-relative path as the output may print it: every component permitted by its role, else redacted."""
    if not rel or rel == ".":
        return "."
    parts = rel.replace(os.sep, "/").split("/")
    lf, pf = (language_folder(parts), platform_folder(parts)) if is_file else (None, None)
    return "/".join(show_part(p, is_file and i == len(parts) - 1, i == lf, i == pf) for i, p in enumerate(parts))


def path_permitted(rel, is_file=True):
    return show_path(rel, is_file) == (rel.replace(os.sep, "/") if rel else ".")


def routes_dump():
    return {"states": [{"state": s, "evidence": e} for s, e in STATES], "absence_states": list(ABSENCE_STATES),
            "state_next": STATE_NEXT, "tool_files": TOOL_FILES, "concerns": CONCERNS, "concern_rank": CONCERN_RANK,
            "commands": COMMANDS, "manual": MANUAL}
