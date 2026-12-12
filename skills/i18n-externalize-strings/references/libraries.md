# Detecting the library and its call shape

Check `package.json` dependencies first, then imports. General library knowledge, not Localazy facts.

| Library | Detect | Call in code / template | Interpolation | Notes |
|---|---|---|---|---|
| react-i18next / i18next | `react-i18next`, `i18next` | `const { t } = useTranslation(); t('ns.key', { name })`; rich text: `<Trans i18nKey=... components={{ b: <b/> }} />` | `{{name}}` | Namespaces via `useTranslation('ns')`; plural keys `key_one`/`key_other` |
| vue-i18n | `vue-i18n` | `{{ $t('key', { name }) }}`, `:placeholder="$t('key')"`, script: `t()` from `useI18n()`; rich text: `<i18n-t keypath=...>` | `{name}` | `v-t` is the directive form |
| react-intl | `react-intl` | `formatMessage({ id, defaultMessage }, { name })`, `<FormattedMessage id=... />` | ICU `{name}` | Messages carry `defaultMessage`; extraction tooling may exist |
| Lingui | `@lingui/core`, `@lingui/macro` | `t\`...\``, `<Trans>...</Trans>` macros | ICU | Source text is the id by default; keep the project's mode |
| next-intl | `next-intl` | `const t = useTranslations('ns'); t('key', { name })` | ICU `{name}` | Server and client component variants differ |
| Angular (built-in) | `@angular/localize` | `i18n` attribute, `$localize\`...\`` | `{{ }}` in templates | Extraction is by tooling; ask before changing approach. See "Per-library recipes" below |
| Transloco | `@ngneat/transloco`, `@jsverse/transloco` | `{{ 'key' \| transloco: { name } }}`, `*transloco` | `{{name}}` | |
| ngx-translate | `@ngx-translate/core` | `{{ 'KEY' \| translate: { name } }}`, `translate` directive | `{{name}}` | |
| svelte-i18n | `svelte-i18n` | `$_('key', { values: { name } })` | ICU `{name}` | No rich-text component: see below |
| i18n-js | `i18n-js` | `const i18n = new I18n({ en: {...} }); i18n.t('key', { name, count })` | `%{name}` | Plural object `{ one, other }` with `count`; not ICU |
| Flutter | `flutter_localizations`, `intl` | `AppLocalizations.of(context).key` | ICU in ARB | Keys live in `.arb` files; edit the template ARB only |

## Per-library recipes (what the playground runs needed)

- **Pick the key style the catalog already has** (`buttons.viewDestination` camelCase, `snake_case`, flat dotted keys, `@@` ids): `key_suggest.py --case camel|snake|kebab` (detected from `--catalog` when there is one) and `--sep` for flat files; rewrite the suggestions by hand where the project's own names read better. The `namespace.element.slug` shape is only the fallback.
- **Messages kept in code** (a TS/JS object: next-intl `messages.ts`, Nuxt `i18n.config.ts`, svelte-i18n `addMessages`, an inline i18n-js object): `--catalog` and `i18n-lint-catalogs` read files only. Copy the `en` object to a scratch JSON file outside the repo to check reuse and collisions, and edit the object literal in place keeping its quotes, indentation and order. If other locales live in the same object, say so in the report: they will show raw keys (next-intl, Nuxt without `fallbackLocale`) or fall back to English (i18next with `fallbackLng`) until translated.
- **A sentence around markup** becomes ONE message, link text inside the message: react-i18next `<Trans i18nKey="consent" components={{ terms: <a href="/terms" />, privacy: <a href="/privacy" /> }} />` with `"consent": "I agree to the <terms>Terms</terms> and <privacy>Privacy</privacy>."`; vue-i18n `<i18n-t keypath="consent" tag="p"><template #terms><a href="/terms">{{ t('termsLabel') }}</a></template></i18n-t>` (named slots; the link text is a separate key because slots hold components); next-intl `t.rich('consent', { terms: (chunks) => <a href="/terms">{chunks}</a> })` with `<terms>...</terms>` in the message; Angular `<p i18n="@@consent">...<a href="/terms">Terms</a>...</p>` (the `<a>` becomes a `{$START_LINK}` placeholder). svelte-i18n and i18n-js have no rich-text component: `{@html $_('consent', { values: { termsUrl } })}` or `innerHTML` with the URLs passed as values, only when every value is a constant or escaped (these libraries do not escape values; a user-supplied value is an XSS hole).
- **A plural or a state faked with `?:`** (`n === 1 ? 'message' : 'messages'`, `n === 1 ? 'is' : 'are'`) is one message with a plural, never two words: react-i18next `greeting_one` / `greeting_other` with `count`; vue-i18n a pipe message called `t('key', { count }, n)` (the number is the third argument; `{count}` and `{n}` are filled in implicitly; 0 selects the last choice with two choices); next-intl / svelte-i18n / react-intl ICU `{unread, plural, one {# unread message} other {# unread messages}}`; i18n-js `{ one: ..., other: ... }` with `count`; Angular ICU `{unread, plural, one {...} other {...}}` in the template. The count is the number the sentence is about: with "Showing 3 of 50" the plural follows the shown count, and state this in the plan.
- **Angular ids**: with runtime-JSON catalogs keyed by id, give every message a custom id (`i18n="@@newsletter.title"`, ``$localize`:@@newsletter.error:text` ``): messages without `@@` get a content-hash id and change id when the text changes. An ICU plural nested inside a longer sentence is its own message with its own hash id even when the outer message has `@@`, so put it in its own element or `ng-container` and give that one an `@@` id. Prefer `ng extract-i18n` to generate the catalog over hand-writing `{$INTERPOLATION}` / `{$START_LINK}` placeholder names, and name placeholders (`{{ n // i18n(ph="count") }}`) when a message has the same expression twice.
- **State holding text** (`error = 'Please enter a valid email'`): store a key or a flag and translate when rendering, so the text follows a language switch; translate in the handler only for one-shot text (`alert`).
- **Do not translate** example values (`you@example.com` placeholder), product names the user listed, and version labels such as "Beta" unless the user says they are translatable (many languages localise "Beta": ask once).

## Which Localazy upload `features` matches the library's plural style

Set in the `upload` block of `localazy.json` per format (CLI feature names, docs-checked 2026-11-29; the REST import API uses different names). No CLI default plural style is documented: always add one explicitly.

| Library | JSON plural form it writes | Localazy feature |
|---|---|---|
| i18next v21+ / react-i18next | `key_one`, `key_other` | `plural_postfix_us` (the react-i18next quick start); `plural_i18next` is the legacy v3 form (`key` plus `key_plural`, `key_0..key_5` by index into the language's Localazy forms); `plural_icu` with i18next-icu |
| vue-i18n | `"one item \| {count} items"` pipes | `plural_pipeline`; for languages with more than two forms define custom `pluralRules`; `@ { } \|` are special characters in vue-i18n messages |
| react-intl, next-intl, svelte-i18n, Lingui (ICU) | ICU `{count, plural, one {...} other {...}}` inside one string | `plural_icu`: only ONE ICU plural per string is converted (two or more convertible plurals keep the string verbatim); select, gender and selectordinal stay verbatim; every selector must be one of the language's own Localazy forms (`=0` in English or `other` in Russian keeps the whole string plain) [V, code reading]; Lingui can also use PO |
| Angular built-in | XLIFF | `type: xliff` with `output_entities` and `parse_plurals_icu`; run `ng extract-i18n` before upload (upload reads whatever file is on disk) |
| Flutter | ARB | `type: arb`, `arb_metadata` for `@key` description/placeholders |

`plural_object` and `plural_array` only apply when EVERY key of the object is a valid plural class (or the array matches exactly); a stray extra key silently turns the plural into nested strings. Plain text files (`type: text`) are one string under the key `content`. Decimal-only plural forms (be, cs, lt, gv, pl, ru, sk, uk) are omitted by default and need Custom plurals (Professional plan; ask the user to check the plan in the Localazy app, never assume).

Localazy's in-context editor has adapters for i18next, i18next-vue, vue-i18n, Lingui, react-intl, Angular localize, Transloco, ngx-translate and svelte-i18n, and integrations for Next, Nuxt, React Router and SvelteKit [V, 2026-11-29; library list only]. Say so when the user asks; do not promise more.

No library found: ask which to adopt (one question). Do not install anything unasked.
