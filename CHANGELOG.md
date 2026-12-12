# Changelog

All notable changes to this repository are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). `VERSION` is the one source of the version.

## [Unreleased]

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

[Unreleased]: https://github.com/localazy/awesome-localization-skills/commits/main
[1.0.0]: https://github.com/localazy/awesome-localization-skills/releases/tag/v1.0.0
