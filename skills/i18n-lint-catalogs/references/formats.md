# Supported formats and how they are read

| Format | Extension | Notes |
|---|---|---|
| JSON | `.json` | flat or nested (keys joined with `.`), arrays as `key[0]`, i18next plural suffixes, plural objects. Keys starting `@@localazy:` or `@@localazy.` are skipped (Localazy file note syntax; the lint also skips `@meta:`, but `@meta:<key>` belongs to the Import API only: in an uploaded JSON file Localazy treats it as an ordinary string key). Line numbers are approximate for nested keys |
| ARB | `.arb` | JSON; `@key` metadata skipped; language from `@@locale` (Localazy itself reads `@@locale` only if the project sets `arb_locale_lang`/`arb_locale_full`, otherwise the language comes from the CLI path/file rules) |
| PO / POT | `.po`, `.pot` | source role reads `msgid`, target role `msgstr`; `msgctxt` becomes `ctx|msgid`; plural entries compared by count against `nplurals`; the header supplies `Language:`. **[V]** Localazy ignores `Plural-Forms` and maps `msgstr[N]` by position; `fuzzy` entries import as normal translations (use `--profile localazy` to check against Localazy's form count) |
| Android | `strings.xml` | `<string>`, `<plurals>`, `<string-array>`; comments ignored; `translatable="false"` skipped in the source; language from `values-xx[-rYY]` |
| iOS strings | `.strings` | `"key" = "value";` with `/* */` and `//` comments; language from `xx.lproj` |
| iOS stringsdict | `.stringsdict` | plist; plural variables with `NSStringPluralRuleType` |
| YAML | `.yml`, `.yaml` | simple subset; a single top-level language key (`en:`/`de:`) is unwrapped and used as the language; anchors and lists of mappings exit 3 |
| Properties | `.properties` | `key=value`, `key: value`, `\` continuations, `\uXXXX`; language from `messages_de.properties` |
| XLIFF | `.xlf`, `.xliff` | 1.2 `trans-unit` and 2.0 `unit/segment`; inline source is used when `--source` is absent; empty `<target>` is `value-empty` |

Not supported (exit 3): `.toml`, `.csv`, `.json5`, `.ts` catalogs, TMX, Flutter `.dart`, nested YAML lists of mappings. Use the file's own tooling or convert first; the script never guesses a format.

## Language detection order
1. File content (`@@locale`, PO `Language:`, XLIFF `target-language`/`trgLang`, YAML top key)
2. Path: `values-xx(-rYY)/`, `xx.lproj/`, `xx/LC_MESSAGES/`
3. File name tokens (`messages.de.json`, `strings_cs.arb`, `pt-BR.json`) and parent directory names matching a known language
4. `--lang` (single target) or `--source-lang` override all of these. If nothing matches the language is `null` and plural completeness for it is skipped.

## Project context and library awareness
The lint walks up from the catalog (to the repository root, at most nine levels) for `localazy.json` (`upload.features` only) and `package.json`. vue-i18n is recognised by a `vue-i18n` / `@intlify/*` / `@nuxtjs/i18n` dependency, the `plural_pipeline` upload feature, or by the catalog itself (three or more pipe plurals with a count placeholder, or an `@:` linked message). Under vue-i18n the tokenizer treats an apostrophe as an ordinary character, ICU plural/select blocks are not parsed, `icu-parse-error` and `icu-missing-other` are not emitted, and `key_one`/`key_two` keys are plural suffixes only when `localazy.json` has `plural_postfix_*` / `plural_i18next` or a sibling `_other`/`_many`/`_few`/`_zero` exists. A plural object whose six values are bare category names (`{"one": "One", "few": "Few", ...}`) is a label table, not a plural. `xxa`..`xxg` (Developer English) count as English. `--library`, `--plural-suffix` and `--config` override the detection.
