# Skills

Every skill is one folder under [`skills/`](../skills) with a `SKILL.md`, helper scripts and references. Begin with `i18n-start`, the entry point: it checks where your localization stands and names the skill to run next. You do not need the other names: ask your agent about localization or translations and it picks the skill that fits.

Each skill names the skill that usually comes next (its `Next:` line), and your agent suggests it when it fits. "Writes?" says whether a skill can change files; those that can ask for your explicit yes first.

| Skill | Ask your agent | What you get | Writes? |
|---|---|---|---|
| `i18n-start` | "Where does our localization stand?" | A health check of the whole repository and what to fix first | No |
| `i18n-scan-patterns` | "Which strings will break translation?" | Concatenated sentences, plural conditionals, hard-coded text and date formats, with file and line; also on a diff only | No |
| `i18n-lint-catalogs` | "Check our translation files" | Broken placeholders and tags, missing and unused keys, wrong plural forms in JSON, YAML, PO, XLIFF, Android XML, `.strings`, ARB and properties files | No |
| `i18n-externalize-strings` | "Make this component translatable" | Hard-coded text moved into your existing catalog, from a written plan, one file at a time | After your yes |
| `i18n-write-plurals-icu` | "Which plural forms does Polish need?" | The plural categories of each language, and correct ICU or library plurals | After your yes |
| `i18n-extract-glossary` | "Build a glossary for our translators" | A shortlist of names, acronyms and jargon with evidence; you approve each term | After your yes |
| `i18n-write-style-guide` | "Write a style guide for our translations" | Tone, formality and forms of address per language, from the strings you already have | After your yes |

Back to the [README](../README.md).
