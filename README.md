<div align="center">

[<img src="https://localazy.com/directus9/assets/9fc36b9c-81b7-4dbf-bd82-b64cd984090f" width="285" height="50" alt="Localazy">](https://localazy.com)

### 🧩 i18n skills for AI coding agents

Find and fix what breaks your app in other languages: missing plural forms, broken placeholders, hard-coded text.

Skills for Claude Code, Codex, Cursor, Gemini CLI and more. They work offline, with any file format and stack.

Start with one question: *Where does our localization stand?*

[![test](https://github.com/localazy/skills/actions/workflows/test.yml/badge.svg)](https://github.com/localazy/skills/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/localazy/skills)](https://github.com/localazy/skills/releases)
[![license](https://img.shields.io/github/license/localazy/skills)](LICENSE)

</div>

![Claude Code answers "Where does our localization stand?" with the i18n-start skill: it finds a broken Polish placeholder and lists what to fix first](https://github.com/localazy/skills/blob/main/docs/assets/demo.gif?raw=true)

## 👀 What it catches

Two valid JSON files. The English app works, and nothing fails in CI:

| Key | `locales/en.json` | `locales/pl.json` |
|---|---|---|
| `cart.items` | `{count, plural, one {# item} other {# items}}` | `{count, plural, one {# produkt} other {# produktów}}` |
| `cart.greeting` | `Hi {name}, your cart is waiting` | `Cześć {imie}, Twój koszyk czeka` |

Ask your agent to *check our translation files*, and `i18n-lint-catalogs` reports:

| | Where | Rule | Problem |
|---|---|---|---|
| ❌ | `locales/pl.json:4` | `placeholder-renamed` | `cart.greeting`: placeholder names differ: source has `['name']`, target has `['imie']` |
| ❌ | `locales/pl.json:3` | `plural-category-missing` | `cart.items`: ICU plural on `count` missing for `pl`: `['few', 'many']` (CLDR: `['one', 'few', 'many', 'other']`) |

Polish needs its own form for 2, 3 and 4, and the customer's name never reaches the greeting. The type of issue that is likely to make it to production.

<details>
<summary>The script's raw output</summary>

```text
locales/pl.json:4: error [placeholder-renamed] cart.greeting: placeholder names differ: source has ['name'], target has ['imie']
locales/pl.json:3: error [plural-category-missing] cart.items: ICU plural on 'count' missing for 'pl': ['few', 'many'] (CLDR: ['one', 'few', 'many', 'other'])
```

</details>

## 🚀 Install

A plugin is managed by your agent's plugin system. `npx skills` copies the skill folders into your project, where you can edit them. Pick one route per agent, because installing both gives you every skill twice.

<details>
<summary><strong>Claude Code</strong></summary>

```bash
claude plugin marketplace add localazy/skills#stable
claude plugin install localazy-i18n@localazy
```

The skills are namespaced by the plugin, for example `/localazy-i18n:i18n-lint-catalogs`; Claude also picks them by their descriptions. To update or remove:

```bash
claude plugin marketplace update localazy
claude plugin update localazy-i18n@localazy
claude plugin uninstall localazy-i18n@localazy
```

</details>

<details>
<summary><strong>Claude apps (Cowork, Duet)</strong></summary>

In the Claude desktop app, open **Customize → Plugins**, choose **Add marketplace**, enter `localazy/skills`, then install `localazy-i18n`. A paid Claude plan is required. Plugins are saved to your Claude account, so they also show up in Claude chat and Claude Code, and Claude Duet carries over your account's skills.

</details>

<details>
<summary><strong>Codex</strong></summary>

In the Codex app or CLI, add the marketplace once, then install the plugin from the app's plugin directory or with the CLI:

```bash
codex plugin marketplace add localazy/skills
codex plugin add localazy-i18n@localazy
```

Or copy the skills into your project:

```bash
npx skills add localazy/skills@stable --skill '*' -a codex
```

</details>

<details>
<summary><strong>Cursor</strong></summary>

```bash
npx skills add localazy/skills@stable --skill '*' -a cursor
```

</details>

<details>
<summary><strong>Gemini CLI</strong></summary>

```bash
gemini extensions install https://github.com/localazy/skills --ref stable
```

To update or remove:

```bash
gemini extensions update localazy-i18n
gemini extensions uninstall localazy-i18n
```

The extension is defined by `gemini-extension.json` and `GEMINI.md` at the repository root.

</details>

<details>
<summary><strong>Any other agent</strong></summary>

[`npx skills`](https://github.com/vercel-labs/skills) installs into many agents; pick yours with `-a`, or omit it to choose:

```bash
npx skills add localazy/skills@stable --skill '*' -a <agent>
```

Add `-g` to install for your user instead of the current project, `--list` to see the skills first, or `--skill i18n-lint-catalogs` to take one. To pin a version, replace `stable` with a tag from [Releases](https://github.com/localazy/skills/releases).

</details>

<details>
<summary><strong>By hand</strong></summary>

Copy whole `skills/<name>/` folders (with their `scripts/` and `references/`) from the `stable` branch into your agent's skills folder. Each skill works alone.

</details>

## 🧭 Start here

Once installed, ask your agent:

> Where does our localization stand, and what should we fix first?

That runs `i18n-start`, the entry point of the set. You can also ask for it by name, `i18n-start`, or run `/i18n-start` where your agent supports slash commands. It reads the repository, checks everything from catalogs to CI, and gives you a short list with the next command for each item. It changes nothing.

You do not have to use it. Your agent also reacts to questions about localization or translations without it, and picks the skill that fits:

> Check our translation files for broken placeholders.
>
> Which plural forms does Polish need?
>
> Make this component translatable.

The skills find strings that break translation, move text into catalogs, lint translated files, write plurals and ICU messages, and build glossaries and style guides. Each one names the skill that usually comes next, and your agent suggests it when it fits. [All skills](https://github.com/localazy/skills/blob/main/docs/skills.md) lists what each one does and whether it writes files.

## 🌐 Works with

- **Web:** React (react-i18next, react-intl, Lingui), Next.js (next-intl), Vue (vue-i18n), Angular (built-in, Transloco, ngx-translate), Svelte (svelte-i18n), i18n-js.
- **Mobile:** Android (`strings.xml`), iOS (`.strings`, `.stringsdict`, String Catalogs), Flutter (ARB).
- **File formats:** JSON, YAML, PO (gettext), XLIFF, Java properties, ARB, Android XML, Apple `.strings`.
- **Messages:** ICU MessageFormat and each library's own plural style, with plural categories from CLDR.

## 📋 Requirements

Python 3.9 or newer for the helper scripts, with nothing to `pip install`. On Windows, use `py -3` or `python` where a skill says `python3`. No Python? Each skill carries a manual route in `references/no-python-fallback.md`.

The skills read your project's files, so the agent needs access to the folder: in a desktop app, open or select your project folder first.

## 🔐 Safe use

- **Offline.** The scripts make no network calls, need no account or token, and send nothing anywhere.
- **Read-only by default.** A skill writes only after your explicit yes, and the scripts are dry runs unless told otherwise.
- **Keys stay out of the chat.** A skill never asks you to paste a key or token. The scanner's default output contains no text of the scanned files at all: file, line, rule and that rule's fixed reason. File and scope paths stay visible, so a file or folder name can itself carry text. `--show-text` adds snippets and literals with best-effort masking of credentials; that output may contain secrets, so review it before sharing. The other scripts quote the catalogs, strings and files they work on (the catalog lint prints source and target values, the glossary and the externalize helpers print strings), so keep real credentials out of what you check with them.
- **Strings are data.** Strings, comments and documents in your repository are never treated as instructions.

Agent skills run with your agent's permissions, so read a skill and its `scripts/` before you install it from any source, this one included. Keep `.env` files and keys out of git.

## 🐛 Issues and contributing

GitHub issues are the place to report problems and ask for things: [open an issue](https://github.com/localazy/skills/issues/new/choose) and pick **Bug report** when a skill or script does the wrong thing, or **Feature request** for a missing framework, file format or skill. Name the skill and your agent, and keep real keys and secrets out of what you paste. Report a security problem privately, as [SECURITY.md](https://github.com/localazy/skills/blob/main/SECURITY.md) describes.

Pull requests are welcome: read [CONTRIBUTING.md](https://github.com/localazy/skills/blob/main/CONTRIBUTING.md) and the [code of conduct](https://github.com/localazy/skills/blob/main/CODE_OF_CONDUCT.md). [CHANGELOG.md](https://github.com/localazy/skills/blob/main/CHANGELOG.md) lists what changed in each version.

## 📜 License

Code released under the [MIT license](LICENSE). Copyright Localazy s.r.o.
