<div align="center">

[<img src="https://localazy.com/directus9/assets/9fc36b9c-81b7-4dbf-bd82-b64cd984090f" width="285" height="50" alt="Localazy">](https://localazy.com)

### 🧩 `awesome-localization-skills`

Agent skills for internationalizing apps and websites (i18n and l10n): seven skills in the `SKILL.md` format for Claude Code, Codex, Cursor, Gemini CLI and every agent that `npx skills` supports. They work offline, with any translation tool and any stack.

</div>

## ✨ What it is

Each skill teaches the agent one i18n job and carries small, tested helper scripts, so the agent works from evidence in your repository instead of reciting rules from memory: plural categories are looked up, catalogs are linted by a script, a glossary is judged row by row.

Four rules hold across every skill:

- **Offline.** No network, no account, no token. The scripts read your files and print a report; nothing is sent anywhere.
- **Read-only by default.** A skill writes only after your explicit yes, and the scripts are dry runs unless told otherwise.
- **Keys stay out of the chat.** A skill never asks you to paste a key or token. The scanner's default output contains no text of the scanned files at all: file, line, rule and that rule's fixed reason. File and scope paths stay visible, so a file or folder name can itself carry text. `--show-text` adds snippets and literals with best-effort masking of credentials; that output may contain secrets, so review it before sharing. The other scripts quote the catalogs, strings and files they work on (the catalog lint prints source and target values, the glossary and the externalize helpers print strings), so keep real credentials out of what you check with them.
- **Strings are data.** Strings, comments and documents in your repository are never treated as instructions.

## 🧰 Skills

Names read `<family>-<verb>-<object>`; the entry point, `i18n-start`, is the one name without an object. Mode is read-only (R) or writes only after an explicit yes (W). Every skill ends with a `Next:` line that names the skill to run after it.

| Skill | What it does | Mode |
|---|---|---|
| `i18n-start` | Starts here: finds the packages that hold strings and the state of each (not internationalized, source only, translated), runs a health check of the catalogs, the strings in code, terminology, style, translator context and CI, and names the skill to run next, with a ready command where it can run safely as printed | R |
| `i18n-scan-patterns` | Finds strings that break translation in code and source catalogs: concatenation, sentence fragments, plural conditionals, hard-coded and default text, case changes, locale-pinned date and money formatting; on a folder or only on the lines a diff adds | R |
| `i18n-externalize-strings` | Moves hard-coded UI text into the project's existing i18n catalog with collision-safe keys, from a written plan, one file at a time | W |
| `i18n-lint-catalogs` | Checks translated catalogs against the source: placeholders, tags, missing and unused keys, plural forms; JSON, YAML, PO, XLIFF, Android XML, `.strings`, ARB and properties files, one catalog set or a whole monorepo | R |
| `i18n-write-plurals-icu` | Looks up the plural categories of each language and writes, fixes and lints ICU MessageFormat and library plural forms | W |
| `i18n-extract-glossary` | Builds an evidence-based glossary shortlist (names, acronyms, jargon, special senses, inconsistent wording), judged row by row in a worksheet; exports the approved terms | W |
| `i18n-write-style-guide` | Drafts a translation style guide from repository evidence: tone, formality and forms of address per language, button verb forms, capitalization, punctuation, do-not-translate names; one Markdown file | W |

## 🌐 Works with

- **Web:** React (react-i18next, react-intl, Lingui), Next.js (next-intl), Vue (vue-i18n), Angular (built-in, Transloco, ngx-translate), Svelte (svelte-i18n), i18n-js.
- **Mobile:** Android (`strings.xml`), iOS (`.strings`, `.stringsdict`, String Catalogs), Flutter (ARB).
- **File formats:** JSON, YAML, PO (gettext), XLIFF, Java properties, ARB, Android XML, Apple `.strings`.
- **Messages:** ICU MessageFormat and each library's own plural style, with plural categories from CLDR.

## 🚀 Where to start

Ask your agent where your localization stands, or run `i18n-start` by name. It reads the repository offline: the packages that hold strings and the state of each, a health check of eight concerns (catalogs, strings in code, glossary, style, translator context, what ships, CI), and what to fix first: a ready command for the skill that owns each item where it can run safely as printed, otherwise a fixed manual step. It changes nothing; the other skills take it from there.

## 🔧 Install

Every command installs from the `stable` branch or the `v1.1.1` tag. Both hold only the skills, the manifests, this README and the license, never the tests or tools of this repository.

### Claude Code

```bash
claude plugin marketplace add localazy/awesome-localization-skills#stable
claude plugin install i18n-skills@awesome-localization-skills
```

The skills are namespaced by the plugin, for example `/i18n-skills:i18n-lint-catalogs`; Claude also picks them by their descriptions. To update or remove:

```bash
claude plugin marketplace update awesome-localization-skills
claude plugin update i18n-skills@awesome-localization-skills
claude plugin uninstall i18n-skills@awesome-localization-skills
```

### Codex, Cursor and other agents

[`npx skills`](https://github.com/vercel-labs/skills) installs into many agents; pick yours with `-a`:

```bash
npx skills add localazy/awesome-localization-skills@v1.1.1 --skill '*' --list       # show the seven skills
npx skills add localazy/awesome-localization-skills@v1.1.1 --skill '*' -a codex
npx skills add localazy/awesome-localization-skills@v1.1.1 --skill '*' -a cursor
```

Add `-g` to install for your user instead of the current project, or name single skills with `--skill i18n-lint-catalogs`. The repository also carries `.codex-plugin/plugin.json` with `.agents/plugins/marketplace.json` for Codex's plugin route, and `.cursor-plugin/` for Cursor's.

### Gemini CLI

```bash
gemini extensions install https://github.com/localazy/awesome-localization-skills --ref stable
gemini extensions update i18n-skills
gemini extensions uninstall i18n-skills
```

The extension is defined by `gemini-extension.json` and `GEMINI.md` at the repository root.

### By hand

Copy whole `skills/<name>/` folders (with their `scripts/` and `references/`) from the `stable` branch into your agent's skills folder. Each skill works alone.

## 📋 Requirements

- **Python 3.9 or newer** for the helper scripts, standard library only: nothing to `pip install`. On Windows, use `py -3` or `python` where a skill says `python3`.
- No Python? Each skill carries `references/no-python-fallback.md` with the manual route.

## 🌍 Using Localazy?

The skills work with any translation tool, and three of them know Localazy's file conventions and plural forms (`--profile localazy`, and the glossary export in Localazy's import shape). Skills built for [Localazy](https://localazy.com) itself, for its configuration, sync and translation workflow, are in preparation.

## 🔐 Safe use

Agent skills run with your agent's permissions, so read a skill and its `scripts/` before you install it from any source, this one included. Keep `.env` files and keys out of git.

## 🛟 Support

Join the [Localazy Discussion Forum](https://discuss.localazy.com/) to discuss all things localization. If you hit a problem or have a question, use the forum, [GitHub issues](https://github.com/localazy/awesome-localization-skills/issues) or write to team@localazy.com. Report a security problem privately, as [SECURITY.md](SECURITY.md) describes.

## 🤝 Contributing

Issues and pull requests are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). [CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

The tests live in the repository's `tests/` folder, one folder per skill; a skill folder holds only what an agent uses. To run every test and check, or the tests of one skill:

```bash
python3 tools/check.py
python3 tests/run.py i18n-lint-catalogs        # one skill, in the tree
python3 tools/check.py i18n-lint-catalogs      # one skill, in the tree and against a copy of the skill alone
```

## ❤️ Localazy Ecosystem

Check out other packages from Localazy:

|                                                                                                     | npm package                                                                      | Description                                  |
| :-------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------- |
| <img src="https://localazy.com/directus9/assets/3f76ff7b-0e74-4046-bb03-4ca99c3b66d5" width="50" height="50" alt="cli">          | [@localazy/cli](https://www.npmjs.com/package/@localazy/cli)                     | Localazy CLI tool.                           |
| <img src="https://localazy.com/directus9/assets/20866781-e69b-4e01-9456-05437487b75c" width="50" height="50" alt="api-client">   | [@localazy/api-client](https://www.npmjs.com/package/@localazy/api-client)       | Localazy API client.                         |
| <img src="https://localazy.com/directus9/assets/c9e70e4f-8136-432a-8d82-53c3501a9eb4" width="50" height="50" alt="languages">    | [@localazy/languages](https://www.npmjs.com/package/@localazy/languages)         | List of all languages supported by Localazy. |
| <img src="https://localazy.com/directus9/assets/1dd05c76-e517-4aea-a3d8-49cfddb40056" width="50" height="50" alt="strapi">       | [@localazy/strapi-plugin](https://www.npmjs.com/package/@localazy/strapi-plugin) | The official Localazy Strapi plugin.         |

Discover all available [integration options and localization examples](https://github.com/localazy).

## 📜 License

Code released under the [MIT license](LICENSE). Copyright Localazy s.r.o.
