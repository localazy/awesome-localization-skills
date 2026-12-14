# Problem map

Plain-language problems to the skill that owns them. The health check (`scripts/check_health.py`) names the concern id; a
problem said in words maps here first. A need that no skill in this set covers says so: it is the job of the translation
tool the project uses, whichever it is.

## Problems with an owner

| The user says | Concern | Owner |
|---|---|---|
| "a translation shows `{name}` or HTML as text", "a placeholder is missing in German" | C1 | `i18n-lint-catalogs` |
| "keys are missing in some languages", "old keys are still in the translations" | C1 | `i18n-lint-catalogs` |
| "the singular says 1 in Russian", "plural forms are wrong" | C1, C2 | `i18n-write-plurals-icu` |
| "which keys are not used any more" | C1 | `i18n-lint-catalogs` (`--unused`) |
| "text is hard-coded in the components", "sentences are glued together" | C2 | `i18n-scan-patterns` |
| "move the hard-coded strings into the catalogs" | C2 | `i18n-externalize-strings` |
| "brand names get translated", "the same term is translated three ways" | C3 | `i18n-extract-glossary` |
| "the tone differs between languages", "formal or informal address" | C4 | `i18n-write-style-guide` |
| "nothing in CI fails when a translation breaks" | C8 | `i18n-lint-catalogs` (its CI section) |

## Concerns without an owner in this set

| Concern | What to say |
|---|---|
| C5 translator context | Add a translator note, in the catalog format's own note syntax, to short or ambiguous strings; notes kept in a translation tool cannot be seen in repo files. |
| C6 credentials in translation-tool files | This check does not open translation-tool files; make sure they hold no token and that a keys file is not tracked. |
| C7 what ships | Keep the list of languages each environment ships in the repository (an env file, a build script or the i18n config), so a check can tell which catalog defects reach users. |

## Manual steps

The fixed step printed instead of a ready command when the command cannot be both runnable and safe (a path that may not be
printed, a folder whose walk found a translation-tool file or was incomplete, an input the script does not take, an older
skill). A lint without `--no-config` adds: update the skill set: this lint would read a translation-tool config.

| Owner | Manual step |
|---|---|
| `i18n-lint-catalogs` | lint each catalog set by hand: name the source file, its language and the target files, and pass --no-config |
| `i18n-scan-patterns` | scan the code folders of this package that hold no translation-tool file, naming each folder |
| `i18n-externalize-strings` | run the candidate finder on the code folders of this package that hold no translation-tool file |
| `i18n-extract-glossary` | extract the glossary pool from the source catalog files themselves, with the source language named |
| `i18n-write-style-guide` | collect the style evidence from a folder that holds only JSON catalogs, with the source language named |
| `i18n-write-plurals-icu` | rewrite the plural messages one at a time, when a plural form is missing or hand-rolled |

## Needs outside this set

| Need | Answer |
|---|---|
| Setting up a translation tool, uploading and downloading catalogs (sync) | No skill in this set; this is your translation tool's job. |
| Machine translation of the catalogs | No skill in this set; this is your translation tool's job. |
| Release, over-the-air or CDN delivery of translations | No skill in this set; this is your translation tool's job. |
| Screenshots and visual context for translators | No skill in this set; this is your translation tool's job. |
| Reviewing translation quality | No skill in this set; this is your translation tool's job. |
| Migrating from one translation tool to another | No skill in this set; this is your translation tool's job. |
