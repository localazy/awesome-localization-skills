# Rule reference

Each rule has an id, severity (`warning`, or `info` for heuristics), a fix hint (also in `scripts/rules.json`) and the notes below. Findings carry `file`, `line`, `rule`, `severity`, `message`, `snippet`, `fix_hint`, `doc`. By default `message` is the rule's `title` from `scripts/rules.json`, with typed counts only ("64 items", "a locale-pinned helper with 3 call site(s) in 1 file(s)"), and `snippet` is empty: the same file with other text gives the same output; `--show-text` fills them from the file, with best-effort masking of credentials (that output may contain secrets).

## Contents

- R-CONCAT
- R-FRAGMENT
- R-PLURAL-CONDITIONAL
- R-PLURAL-MISSING
- R-HARDCODED
- R-FORMAT-CODE and R-FORMAT-CATALOG
- R-ORDER
- R-CASE
- R-HTML
- R-DYNAMIC-KEY
- R-POSITIONAL
- R-DATA-TABLE
- R-DEFAULT-STRING
- R-MAILTO
- R-FIXEDWIDTH
- Diff mode
- Suppression
- Adding a rule or fixing a false positive

## R-CONCAT
<a id="r-concat"></a>
**Flags**
- A translation call (`t`, `$t`, `_`, `__`, `gettext`, `ngettext`, `trans`, `translate`, `NSLocalizedString`, `getString`, `formatMessage`, `tr`) whose first argument is `"sentence " + variable` (the literal must read like prose: it contains a space, or is a capitalised word).
- A translated call joined to other text: `t('a') + ' ' + name`, `getString(R.string.x) + name`.
- Python: `_(f"Hello {name}")`, `_("Hello %s" % name)`, `_("Hello {}".format(name))` (the msgid changes with the data, so it can never be found in the catalog).
- Template literals mixing a translation call with other text or values: `` `${t('hello')} ${user.name}` ``.
- Rendered text built around a literal in JSX/Vue: `{'Total: ' + total}`, `{{ 'Error: ' + error }}`.
- Two or more translated pieces in one text node of a Vue/Svelte/Angular template (`{{ $t('a') }}` on one line and `{{ $t('b') }}` on the next; `{{ $t('a') }} ({{ $t('b') }}):`), also across lines; `{{ $t('label') }}: {{ $t('value') }}` and a ternary between two keys are not flagged. A template literal that appends an ellipsis to a translation (``${t('x')}...``) is flagged too.
- One sentence assembled from several translated pieces and values on a line: `{t('a')} <b>{country}</b> {t('b')}` or `{{ $t('a') }} {{ name }}, {{ $t('b') }}` (inline tags between the pieces are looked through; block-level boundaries such as `</li> <li>` are not).
- UI sinks building prose with `+` or `${}`: `alert`, `confirm`, `toast.*`, `$toast.*`, `message.*`, `notify`, `setText`, `Toast.makeText`, `.textContent/.innerText/.innerHTML =`.

**Not flagged (on purpose):** `t('errors.' + code)` and ``t(`items.${type}`)`` (dynamic keys), a lone `' ' + t('x')` or `t('x') + ' '`, `console.log`/logger messages, CSS class building, URL building, `throw new Error("... " + x)`.

**Before / after**
```js
alert("You have " + n + " new messages");        // before
alert(t('inbox.unread', { count: n }));           // after: {count, plural, one {# new message} other {# new messages}}
```
```python
_("Hello %s" % name)                              # before: msgid differs per name
_("Hello %(name)s") % {"name": name}              # after: translate the template, then format
```
**False-positive guidance:** two sentences deliberately shown side by side (`t('a') + ' ' + t('b')`) are still fragile; prefer one message, but if the sentences are independent paragraphs, suppress with a reason.

## R-FRAGMENT
<a id="r-fragment"></a>
**Flags** (catalog values only): leading or trailing space; ends with `and, or, of, the, a, an, to, for, with, by, is, are, from, your, our, this, that, than, as, if, but`; starts with `, ; . ) ]`; starts with `and, or, of, with, from, than, if, but, that, which, then` (three or more words).
**Skipped:** catalogs whose path language is not `--source-lang`; values ending in `: ` or `:` (a deliberate miss: form labels are fine); complete button labels that end in `this` (`Use this`, `Resolve this`); a file-extension list (`.csv, .xls files supported`); `{n} cancelled`-style participles are not plural-missing either.
**Catalog fragments versus code fragments:** R-FRAGMENT counts *catalog strings that cannot stand alone*; R-CONCAT counts *code sites that assemble a sentence*. One sentence builder consumes many fragments (a filter sentence can use a dozen strings), so many R-FRAGMENT findings can belong to a few sentences; never add the two counts. A trailing space on an otherwise complete sentence is reported as info (stray whitespace), a leading or trailing space on a clause as a warning.
**Why it matters:** the app glues this value to another one, which fixes English word order. Languages with different order, case or gender agreement cannot translate it.
**Fix:** one complete message with placeholders (`"Sort by {field}"`, not `"Sort by"` + a dropdown value when the order can change); add a translator note when the label must stay short.
**False positives:** `Sort by`, `Cost saved by` are real fragments only when something is appended; if the UI really shows them alone (a column header), suppress.

## R-PLURAL-CONDITIONAL
<a id="r-plural-conditional"></a>
**Flags:** a count-like name (`count`, `total`, `num`, `qty`, `quantity`, `amount`, `size`, `length`, `n`, `cnt`, or a name ending in those) compared with `1` in a ternary whose branches are words; Python `"s" if n != 1 else ""`; Kotlin/Java/Swift `if (count == 1) "item" else "items"`; `item(s)`.
**Why:** it is correct only for languages with exactly the forms `one`/`other`. Russian, Polish, Czech, Arabic and others need 3-6 forms; Japanese needs one.
**Fix:** ICU `{count, plural, one {# item} other {# items}}`, i18next `key_one`/`key_other`, Android `<plurals>`, `.stringsdict`/String Catalog variations. See `i18n-write-plurals-icu`.
**Skipped:** logger/console/chalk lines (developer output).
**False positives:** a ternary that picks a CSS class or icon; it is only reported when a branch is a word-like string literal.

## R-PLURAL-MISSING
<a id="r-plural-missing"></a>
**Flags** (catalog values): a count placeholder (`{count}`, `{{count}}`, `{n}`, `{num}`, `{number}`, `{total}`, `{quantity}`, `{qty}`, `%d`) followed by a noun in a value that has no plural structure. Skipped when the key ends in `_one/_other/...`, a sibling `_one/_other/_plural` key exists, the value contains an ICU plural, or a vue-i18n pipe (`a | b`), or the following word is `of, out, more, to, per, ...`.
**Fix:** make the message plural so languages with more forms can inflect the noun. Count nouns after `{count}` are the main case; a bare `{count}` is not flagged.
**False positives:** `{count}` that is not a quantity (`Page {count}`) is not flagged because no noun follows; `{n} processed` may be flagged though English does not inflect it, other languages do.

## R-HARDCODED
<a id="r-hardcoded"></a>
**Flags**
- JSX/Vue/Svelte/HTML text between tags (`<h1>Account settings</h1>`), including a text-only line between an open tag and its closing tag; mustache interpolations are ignored.
- Attributes `aria-label`, `aria-placeholder`, `aria-description`, `title`, `placeholder`, `alt`, `label` with literal text (bound `:title`, `@click` are not matched).
- `alert/confirm/prompt/toast.*/notify/message.*("literal")`, `document.title = "..."`, `.textContent/.innerText/.placeholder = "..."`.
- Kotlin/Java `setText/setTitle/setHint/setMessage/setContentDescription("...")`, Compose `Text("...")`, `Toast.makeText(ctx, "...")`; Python `flash("...")`, `messages.error(request, "...")`; PHP `echo "..."`.
Label-like literals in code: `label|title|text|message|placeholder|tooltip|buttonLabel|...: 'Some text'` inside `<script>` blocks of Vue/Svelte components and in `.ts/.js` files (`label: 'Enabled'`, a default prop `title: 'Plan your trip!'`, `{ message: 'Could not load the map.' }`), and a text node made of an interpolation plus a hard-coded word (`{{ distance }} km`). The same literal repeated in one file is one finding with a count; analytics payloads (`category:` / `trackEvent` in the same object), development-only branches, SQL/operator labels and language pickers (endonyms such as `Deutsch` next to a locale code) are skipped; `description`, `header`, `heading`, `hint`, `caption` are only read in components, not plain `.ts` (too often data).
**Skipped:** `code, pre, kbd, samp, tt, style, script, title` elements; identifiers/keys/paths; single lowercase words; test, spec, story, `__tests__` files and directories (use `--include-tests`); dot-directories.
**Fix:** add a semantic key to the source catalog and render it through the project's translation function. For many strings use `i18n-externalize-strings`.
**False positives:** brand and person names, demo/marketing art, developer tooling.

## R-FORMAT-CODE and R-FORMAT-CATALOG
<a id="r-format"></a><a id="r-format-code"></a><a id="r-format-catalog"></a>
The old R-FORMAT, split by where the problem sits. **R-FORMAT-CODE** (kind `code`, warning, a hard-coded locale list is info): locale-pinned helper functions (`formatAmount` pinned to `de-CH`, `formatPrice(x, locale = 'en-US')`: each is named with its call sites, counted by name across the packages that have a `localazy.json`; a helper nobody calls is listed with 0; `summary.format.helper_call_sites` is that total, `helper_call_sites_all_scopes` adds the packages without one), hard-coded locale lists next to plural/Intl code, `Intl`/`toLocaleString` without a locale, `toFixed` money, manual dates. **R-FORMAT-CATALOG** (kind `catalog`, info): formatting inside a source catalog value: a currency amount or `$10` written into the text, an abbreviated number (`{n}M`), a leaked `${name}`, a value with no translatable words. `--rules R-FORMAT` selects both. What follows describes the code half unless it says catalog.

**Flags:** `toFixed(...)` joined to `%`/`$`/`€`/`£`/`¥` (either side); `"$" + x`; `getMonth() + 1` inside a string build, or `getDate()/getFullYear()` joined with `/ . -`; `toLocale(Date|Time)String("en-US")` and `Intl.NumberFormat/DateTimeFormat/PluralRules/RelativeTimeFormat/ListFormat("xx")` with a literal locale; Python `strftime("%m/%d/%Y")`-style fixed order; Java `new SimpleDateFormat("pattern")` with no `Locale`; a regex that inserts thousands separators.
**Fix:** `new Intl.NumberFormat(locale, {style: 'currency', currency})`, `Intl.DateTimeFormat(locale, ...)`, `babel.dates/numbers`, `DateFormat.getDateInstance(style, locale)`, `NumberFormat.getCurrencyInstance(locale)`.
Also: `toLocaleString()`, `toLocaleDateString(undefined, ...)`, `Intl.NumberFormat()` with no locale (formats with the browser's locale, not the language the user picked); a parameter default `locale = 'en-US'`; `new TimeAgo('pt-BR')`; three or more consecutive `cs: x,` rows next to plural/Intl/date code (a per-language table in code, info); `['KB', 'MB']` unit arrays. **Helpers:** when the pinned locale sits inside a function (`formatAmount` with `'de-CH'`), the finding names the helper and counts its call sites by name (`call_sites`, `call_files`), because the definition is one line and the callers are the real surface; the count includes same-named calls elsewhere.
**Not flagged:** `date.setMonth(date.getMonth() + 1)` (date arithmetic), `toFixed` alone (numeric rounding), logger lines.
**False positives:** a hard-coded locale on purpose (file export, machine-readable output): suppress with a reason.

## R-ORDER
<a id="r-order"></a>
**Flags:** a catalog value, or the first literal argument of a translation call, with two or more unnamed `%s %d %f %@` (or `{}`) placeholders. `%%` and numbered `%1$s` are ignored.
**Fix:** `{user} sent {count} files` or `%1$s sent %2$d files`; translators can then reorder.
**Localazy evidence [V, code reading]:** Localazy AI must keep unnamed placeholders in the same sequence and may move only named or numbered ones, so two or more unnamed `%s` are untranslatable for word-order differences there too.

## R-CASE
<a id="r-case"></a>
**Flags:** `.toLowerCase()` / `.toUpperCase()` directly on a translation call (`$t('x').toLowerCase()`), including in templates and attributes (`:name="$t('x').toLowerCase()"`).
**Why:** the translator already chose the casing; changing it is wrong for Turkish (dotted and dotless i), German (sharp s), and scripts without case, and it breaks the glossary form.
**Fix:** CSS `text-transform` (it follows the page `lang`), `toLocaleLowerCase(locale)` where code must, or a separate key written in the casing the UI needs.

## R-HTML
<a id="r-html"></a>
**Flags:** `v-html`, Angular `[innerHTML]`, React `dangerouslySetInnerHTML={{ __html: x }}`, Svelte `{@html x}`. A warning when the expression is a translation call, `i18n` or `messages`; otherwise info ("check what reaches it"), because a variable may or may not carry catalog text.
**Why:** a translator can add or break tags, and placeholder values are injected unescaped, so a value with markup is a script injection point as well as a rendering bug.
**Fix:** `<i18n-t>` / `<Trans>` slots for markup around translated text; sanitize raw HTML and keep placeholder values out of the markup.

## R-DYNAMIC-KEY
<a id="r-dynamic-key"></a>
**Flags (info):** a translation call whose key is built at runtime: ``t(`items.${type}`)``, `t('errors.' + code)`, ``i18n.t(`${path}.${x}`)``. One finding per prefix and file with a count; `summary.dynamic_keys` totals the sites of the whole scan (whole-scan context: not filtered by `--rules`, `--exclude-rules` or `--min-severity`).
**Why it is listed:** no tool can check these keys statically, so missing-key and unused-key checks skip them (`i18n-lint-catalogs --unused` marks keys under such a prefix `maybe-dynamic-key`). It is an inventory, not a defect: keep a list of the possible keys next to the call.

## R-POSITIONAL
<a id="r-positional"></a>
**Flags:** `{0}`, `{1}` in a source catalog value (JSON, YAML, ARB; not `.properties`, `.xml` or PO where MessageFormat numbering is the idiom), in a literal first argument of `t()`, and the list form `t('key', [a, b])`. Regex quantifiers (`[a-z]{2}`) are not flagged.
**Why:** a positional placeholder says nothing to the translator, and translators rename it: a translation that says `{guestName}` where the source has `{0}` prints the raw placeholder.
**Fix:** named placeholders (`{count}`, `{guestName}`) and an object argument.

## R-DATA-TABLE
<a id="r-data-table"></a>
**Flags:** one finding for a file that holds 60 or more `name:`/`label:`/`title:`/`text:`/`description:` English strings (an emoji list with a name per glyph), or 25 or more distinct label literals assigned in code; `'🍎': 'red apple'` and `['🍎', 'name']` rows count too. Identifier-like values (`name: 'my-route'`) do not count.
**Fix:** localise the table as a catalog (one key per entry or a generated catalog file); it is one finding, not one per entry.

## R-DEFAULT-STRING
<a id="r-default-string"></a>
**Flags:** text a service, store or composable returns or assigns as a default that later reaches the UI: `name: '[Account removed]'`, `return 'Unknown user'`, `x ?? 'N/A'`, `|| 'Untitled'`, `const msg = 'Something went wrong. Try again later.'`. A value counts when it is bracketed, a known placeholder word in a return/default position, or a sentence (2+ words, capital first, at least one lowercase word). Skipped: `t()` arguments, `throw`/`Error`, logs, comparisons, tests, `scripts/`/`tools/`/`commands/` folders, constants named `*_SEED/_KEY/_ID/_URL...`, `statusMessage`, and label-like keys that R-HARDCODED already reports. Repeats in a file are one finding with a count.
**Why:** non-UI code has no i18n context, so the English default travels to the screen untouched; for example `name: '[Account removed]'` in a service.
**Fix:** return a key or a code (`null`, `'deleted'`) and translate where it is rendered, or call the translation function there. **Noise:** the default-string rule is the least precise one: 1 or 2 findings per 40 apps; expect dev scripts or HTTP status text now and then and drop them in triage.

## R-MAILTO
<a id="r-mailto"></a>
**Flags:** a `mailto:` link with an English `subject=` or `body=` (warning), English link text next to the href (warning), the address typed again as link text (info; the address is then in markup, maybe in a catalog too).
**Fix:** take the subject, body and link text from the catalog and `encodeURIComponent` them; build the link from one address value.

## R-FIXEDWIDTH
<a id="r-fixedwidth"></a>
**Flags (info, heuristic):** `width: Npx` (N <= 240) inside a `.css/.scss/.less` rule whose selector contains `btn, button, badge, chip, tab, label, tag, pill`; `<button style="width: Npx">`.
**Fix:** `min-width`, padding, wrapping; if a hard limit is unavoidable add a translator note with a character limit. A Localazy limit is 1 to 32,767 characters counted including spaces and placeholders, per plural form in the web app, and only a soft defect for Localazy AI; typical 30-40% text expansion in translation can exceed it.
**Misses:** layout in Android XML, Tailwind widths (`w-24`), grid tracks, and everything RTL-related.

## Diff mode
`--diff RANGE` runs `git diff --unified=0 RANGE` from the repository root, keeps added/modified files and reports only findings whose line number was added. `--diff HEAD` covers all uncommitted changes (staged and unstaged, and untracked files that are not ignored, which the scanner adds itself from `git ls-files --others`: nothing needs staging); `base...HEAD` covers committed work only. Whole files are scanned, so rules that look at neighbouring lines still work. File names come only from Git's name lists (`git diff --name-status -z`, `git ls-files -z`), never from lines of the patch, so names with spaces, tabs, quotes or non-ASCII characters (`écran.js`) are read like any other, and renamed or copied files count under their new name; diff drivers and textconv filters are off. A bad range, or any Git step that fails (the diff, the untracked listing), exits 2 with a fixed message; Git's own message only with `--show-text`.

## Suppression
`i18n-scan-ignore` on the finding's line or the line before; `i18n-scan-ignore-file` in the first 10 lines.

## Adding a rule or fixing a false positive
Add the pattern to `scripts/scan.py` and an entry to `scripts/rules.json`.
