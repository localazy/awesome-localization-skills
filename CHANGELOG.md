# Changelog

All notable changes to this repository are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). `VERSION` is the one source of the version. From 1.2.0 on, each section is made from the titles of the merged pull requests when the version is released.

## [1.2.1] - 2026-12-18

### 🐛 Bug Fixes

- the no-Python fallback no longer mentions a Localazy API token ([#7](https://github.com/localazy/skills/pull/7))

## [1.2.0] - 2026-12-17

### ✨ Features

- new README, the plugin is now localazy-i18n, and better i18n-start checks ([#1](https://github.com/localazy/skills/pull/1))

### 🧰 Other Changes

- Add install blocks for the Claude and Codex apps, and keep Start here agent-neutral ([#5](https://github.com/localazy/skills/pull/5))

## [1.1.1] - 2026-12-14

The README in Localazy's layout. The skills and their scripts are unchanged.

### Changed

- README: the Localazy header, sections for support and the Localazy ecosystem, and the install commands at `v1.1.1`.

## [1.1.0] - 2026-12-14

The entry point: `i18n-start` checks where a repository's localization stands and what to fix first.

### Added

- `i18n-start`: reads a repository offline and reports the packages that hold strings and the state of each, a health check of eight concerns (catalog integrity, strings in code, terminology, style and tone, translator context, credentials in translation-tool files, what ships, CI checks), Do first with the first step for each finding: a ready command for the skill that owns it where that command can run safely as printed, otherwise a fixed manual step, and a one-page summary with its checker. Translation-tool files are recognised by name and never opened. Reads only.
- `i18n-lint-catalogs --no-config`: reads no translation-tool config; such a file is never opened, also through a link, and cannot be combined with `--all` or `--config`.

### Changed

- The manifests describe the set as vendor-neutral i18n skills that start with a health check of the repository, without a count; Codex's first starter prompt asks for that health check.

## [1.0.0] - 2026-12-11

The first public release: one plugin, `i18n-skills`, with six vendor-neutral i18n skills for AI coding agents. They work offline with any translation tool, and their helper scripts need only Python 3.9 or newer.

### Added

- `i18n-scan-patterns`: finds strings that break translation in code and source catalogs (concatenation, fragments, plural conditionals, hard-coded text, locale-pinned formatting), on a folder or on the lines a diff adds. Reads only.
- `i18n-externalize-strings`: moves hard-coded UI text into the project's existing catalog with collision-safe keys, from a written plan, one file at a time. Asks before writing.
- `i18n-lint-catalogs`: checks translated catalogs against the source (placeholders, tags, missing and unused keys, plural forms), in JSON, YAML, PO, XLIFF, Android XML, `.strings`, ARB and properties files. Reads only.
- `i18n-write-plurals-icu`: looks up the plural categories of each language and writes and lints ICU MessageFormat. Asks before writing.
- `i18n-extract-glossary`: builds an evidence-based glossary shortlist, has it judged row by row, checks the report and exports the approved terms as a neutral CSV or in Localazy's glossary import shape. Asks before writing.
- `i18n-write-style-guide`: drafts a translation style guide from the repository's evidence (tone, formality, forms of address, capitalization, punctuation, do-not-translate names) as a Markdown file. Asks before writing.
- Manifests for Claude Code (marketplace `awesome-localization-skills`), Codex, Cursor and Gemini CLI, and installs from the `stable` branch and the `v1.0.0` tag.
- The tests of every skill, run against the skill alone and against an installed copy, and the repository checks behind `python3 tools/check.py`.

[1.2.1]: https://github.com/localazy/skills/releases/tag/v1.2.1
[1.2.0]: https://github.com/localazy/skills/releases/tag/v1.2.0
[1.1.1]: https://github.com/localazy/awesome-localization-skills/releases/tag/v1.1.1
[1.1.0]: https://github.com/localazy/awesome-localization-skills/releases/tag/v1.1.0
[1.0.0]: https://github.com/localazy/awesome-localization-skills/releases/tag/v1.0.0
