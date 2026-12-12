# Plural recipes per library

Check the version you use; these are the stable, long-standing shapes. The plural *rule* always comes from the library/platform (CLDR); you supply one string per category the target language needs.

## i18next (v21+ JSON format)
```json
{ "item_one": "{{count}} item", "item_other": "{{count}} items" }
```
`t('item', { count })`. Other languages add `_zero`, `_two`, `_few`, `_many` as their rules require (`item_few`, `item_many` for Russian). Ordinals: `place_ordinal_one` ... with `t('place', { count, ordinal: true })`. i18next uses `Intl.PluralRules`. ICU messages need the `i18next-icu` plugin; without it `{n, plural, ...}` is plain text. `plural_i18next` in Localazy is the legacy `key`/`key_plural` shape; `_one/_other` is `plural_postfix_us`. A Localazy ru export has `_one/_few/_many` and no `_other` unless the project has a Custom plural.

**A missing category falls back to the fallback language, not to this language's `_other`** (verified with i18next 26): a ru catalog with `x_one/x_few/x_many` and no `x_other` renders English "1.5 files" for `t('x', { count: 1.5 })`. i18next also asks for `_many` in fr, es, it, pt and ca (`getSuffixes('fr')` is `_one,_many,_other`): without `item_many`, `t('item', { lng: 'fr', count: 1e6 })` falls back to English. `_zero` works in every language, whatever CLDR says. Sets that only the CLDR table calls complete are therefore not enough for i18next; check with `plural_forms.py <lang>` (default CLDR profile) rather than `--profile localazy`, and add the `many` text yourself or by Custom plural in Localazy.

## vue-i18n
Pipe-separated forms: `"no apples | one apple | {count} apples"`, called with `t('apple', n)` (`{count}` and `{n}` are implicit). Put the placeholder in EVERY form, the singular included (`"{count} apple | {count} apples"`, not `"1 apple | {count} apples"`): a literal `1` is copied by translators into languages whose singular also covers 21, 31, ... (the lint calls it `plural-literal-one`; the fix recipe is in SKILL.md). Two choices mean `one | other`, three `none | one | many` in the default rule. The format is not ICU: an apostrophe is just a character (`l'{count}` is fine), `{'@'}` is a literal interpolation, `@:other.key` links another message, and a Localazy project stores such files with the upload feature `plural_pipeline` (the alternative `plural_postfix_*` writes `item_one` / `item_other` keys, which vue-i18n itself does not read as plurals). Do not mix the two encodings in one file. The default rule is simplistic (it assumes 1-3 choices in English order); languages with more forms need a custom `pluralRules` entry in `createI18n`, or ICU through a message compiler. The function receives the number, the number of choices and the default rule and returns the index of the choice (check the vue-i18n docs for your major version). Do not hand-write the index arithmetic: derive it from `Intl.PluralRules` and the ORDER of the forms in the pipe message, which is the order of the categories you write (for Localazy `plural_pipeline` files, the forms Localazy stores for the language, `plural_forms.py ru --profile localazy`: Russian and Polish are `one | few | many`, three choices; whether Localazy writes the forms in exactly that order is [?], so confirm with one uploaded and downloaded file):
```js
const rule = (locale, order) => {            // order = categories of the pipe forms, left to right
  const pr = new Intl.PluralRules(locale)
  return (choice, choicesLength) => {
    const i = order.indexOf(pr.select(choice))  // 0 is 'many' in ru and pl: never index 0 = "one"
    return i < 0 ? choicesLength - 1 : i         // categories you did not write (fractions: 'other') use the last form
  }
}
createI18n({ locale: 'ru', pluralRules: { ru: rule('ru', ['one', 'few', 'many']), pl: rule('pl', ['one', 'few', 'many']) } })
// ru: "{n} файл | {n} файла | {n} файлов"   (1, 21 -> one; 2, 22 -> few; 0, 5, 11, 25 -> many)
```
A zero form (`"нет файлов | {n} файл | ..."`) is a fourth choice that only vue-i18n's own `choice === 0` convention uses: add it to the function explicitly (`if (choice === 0 && choicesLength === 4) return 0` and shift the others) and avoid it in a Localazy `plural_pipeline` file, where the forms Localazy stores for the language are the pipe forms [?].
With a custom order the translator must be told it (a note), because it is then not the CLDR category order.

## react-intl / FormatJS
ICU in the message: `defaultMessage="{count, plural, one {# item} other {# items}}"` with `values={{ count }}`. Apostrophe rules follow ICU (see icu-syntax.md). `other` is syntactically required, so a Localazy-exported ru ICU message (no `other`) needs it added.

## Angular
Template ICU inside an element that has the `i18n` attribute: `<span i18n>{count, plural, =0 {none} one {{{ count }} item} other {{{ count }} items}}</span>`. **Angular does not substitute `#`** (verified against `@angular/core` 22: the ICU parser splits on braces only), so a branch must contain `{{ count }}`; extraction turns it into `{INTERPOLATION}` (see `{VAR_PLURAL, plural, =0 {...} one {...} other {{INTERPOLATION} items}}` in a `messages.json`). A `{{ n === 1 ? 'item' : 'items' }}` ternary in the template must be replaced by this form. The extracted XLIFF/XMB keeps the whole ICU message for the translators. **Ids**: write the element as `<span i18n="@@cart.count">{count, plural, ...}</span>`. Without `@@` the id is a hash of the content, so editing a branch changes the id and Localazy sees a new key (the old translations are orphaned). An ICU plural written inside a longer sentence (`<p i18n="@@cart.summary">You have {count, plural, ...} in your cart</p>`) is extracted as its OWN message with its own hash id even though the outer message has `@@`: put the plural in its own element or `ng-container` and give that one an `@@` id (see `i18n-externalize-strings/references/libraries.md`). Plural categories come from the locale data: a locale without `registerLocaleData(...)` throws `RuntimeError 701 "Missing locale data"` at run time (ru, pl, cs, ar need it), and the plural case is computed from `parseInt`, so a fraction such as 1.5 is classified as 1. ngx-translate and Transloco have no built-in ICU: ngx-translate needs `ngx-translate-messageformat-compiler`, Transloco needs `@jsverse/transloco-messageformat`; without them `{n, plural, ...}` is printed as text. Check the Angular i18n guide for your major version.

## svelte-i18n, next-intl, Lingui, nuxt-i18n (vue-i18n), Transloco, i18n-js
- **svelte-i18n** and **next-intl** run intl-messageformat (FormatJS), so ICU `{n, plural, one {# item} other {# items}}` with `#` is right and the react-intl rules apply (apostrophes, `other` required, `=1` allowed in en/de/nl).
- **Lingui** `plural(count, { one: '# book', other: '# books' })` (or `<Plural>`) compiles to ICU; the PO file holds `{count, plural, one {# book} other {# books}}` as the msgid and msgstr, so translators add `few`/`many` per language. `icu_lint.py` reads JSON/ARB/txt only: pull the msgstr values into a `.txt` file, or run `i18n-lint-catalogs` on the PO.
- **nuxt-i18n** is vue-i18n: pipes (`a | b | c`) and the `pluralRules` option (see the vue-i18n section); a three-way pipe in cs is `one | few | other`-shaped only if `pluralRules` says so.
- **Transloco** has no plural syntax of its own: use `@jsverse/transloco-messageformat` (ICU) or keys chosen in code with `Intl.PluralRules`.
- **i18n-js** takes `{ zero, one, other }` objects (plus `two`, `few`, `many` for languages that need them) selected by its pluralizer, which for an unregistered locale uses the English rule: a Czech or Russian catalog needs `i18n.pluralization.register('cs', fn)`, or `pluralFormat: 'icu'` style handling in the adapter. Missing forms fall back to `other`. (Not run here: i18n-js is not installed in the playground.)
- **Czech, Slovak, Lithuanian `many`** is for fractions (1.5): write it as the genitive singular (`1,5 receptu`), not the plural copied from `other` (`receptů`), exactly as for ru/pl `other`.

## Plain JavaScript
`new Intl.PluralRules(locale).select(n)` returns the category; use it to pick a catalog key. `Intl.PluralRules(locale, { type: 'ordinal' })` for ordinals.

## Android
```xml
<plurals name="messages">
  <item quantity="one">%d message</item>
  <item quantity="other">%d messages</item>
</plurals>
```
`resources.getQuantityString(R.plurals.messages, n, n)`. Translations add `few`, `many`, ... per language: Russian `one, few, many, other`; French, Spanish, Italian and Portuguese `one, many, other` in current CLDR (`many` is for large round numbers such as 1,000,000; Android lint may ask for it, and the text is usually the `other` text with "de": `%d de fichiers`). **A Localazy Android export for fr, es, it, pt, ca carries `one, other` only** (Localazy's data has no `many`); `many` needs a Custom plural such as `fr*: one, many, other`. `other` also covers fractions in Russian, so write it as a genitive singular (`%d файла`).

## iOS / macOS
`.stringsdict`: a key with `NSStringLocalizedFormatKey` = `%#@items@` and a dict `items` with `NSStringFormatSpecTypeKey` = `NSStringPluralRuleType`, `NSStringFormatValueTypeKey` = `d`, and one string per category. In Xcode String Catalogs use "Vary by Plural". Format with `String(localized:)` or `String.localizedStringWithFormat`.

## gettext (Python, PHP, C, ...)
`ngettext("%d file", "%d files", n)`; in the PO file `msgid_plural` plus `msgstr[0..N-1]` where N is the `nplurals` of the header's `Plural-Forms`. Russian, for example: `nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);`. `python3 scripts/plural_forms.py cs pl sl ar --gettext` prints the header and what each `msgstr[N]` index serves for a few dozen well-known languages (exit 3 for the rest, which includes lv, cy and mt, whose gettext grouping differs from CLDR: take their header from `msginit` or `pybabel init -l xx`, which write it from the toolchain's own table). CLDR `many` for cs/sk (fractions only) has no gettext index. gettext forms are indexes, not CLDR names. **Localazy ignores the header on import and maps `msgstr[N]` by position to its own forms for the language** (CLDR order of Localazy's list, e.g. ru `one, few, many`); extra `msgstr` are dropped, missing ones are not created (`--profile localazy` shows the mapping). Source and header must agree with Localazy's form count or forms get lost. In general: `i18n-lint-catalogs` checks the count against `nplurals` rather than category names.

## Never
- Pick the form with `n === 1` or `(s)`.
- Build the sentence before translating (`_(f"{n} files")`).
- Put the digit in the `one` branch.
