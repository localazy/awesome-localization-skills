# ICU MessageFormat cheat sheet

## Arguments
- `{name}` simple argument; `{0}` numbered argument.
- `{n, number}`, `{n, number, integer}`, `{price, number, ::currency/EUR}`, `{d, date, short}`, `{t, time, short}`: formatted by the library; styles and skeletons are library-specific, check its docs.

## plural
```
{count, plural,
  =0 {No messages}
  one {# message}
  other {# messages}}
```
- Selectors: `zero one two few many other` (CLDR categories, chosen by the *language*) and `=N` exact values (checked first).
- `other` is required.
- `#` prints the number (formatted for the locale). With `offset:1` it prints count minus the offset: `{n, plural, offset:1 =0 {Nobody} =1 {{host} invites you} one {{host} and # other} other {{host} and # others}}`.
- A category the language never selects is dead text (`one` in Japanese); a category the language needs but the message lacks falls back to `other`, which reads wrongly (Russian `5 файла`).

## select (gender, enumerations)
`{gender, select, male {He} female {She} other {They}}`: selectors are free words; `other` is required. Do not build sentences from separate gendered words elsewhere; put the whole sentence in each branch.

## selectordinal
`{pos, selectordinal, one {#st} two {#nd} few {#rd} other {#th}}` is English. Ordinal categories differ from cardinal ones and most languages have only `other`; `python3 scripts/plural_forms.py LANG --ordinal` knows a few languages and exits 3 for the rest.

## Localazy and plurals in ICU strings **[V, code reading]**
Localazy converts a `plural` into its own plural forms only if every selector is one of the language's forms (`=0 =1 =2` = zero one two), and only one convertible plural per string; `select` and `selectordinal` are never converted (the string stays plain text); on import the surrounding text is copied into each branch. Write the plural so it spans the whole sentence, avoid `=0` in languages without `zero`, and avoid `=5` and `offset:`. See SKILL.md "Localazy notes".

## Nesting
Branches may contain arguments, tags and further plural/select blocks:
`{g, select, male {{n, plural, one {He has # cat} other {He has # cats}}} other {They have cats}}`.
Keep nesting shallow: every combination multiplies the translators' work.

## Quoting and apostrophes (the usual bug)
ICU4J's default mode, which this linter follows:
- `''` is a literal apostrophe: `it''s` or just `it's` (a lone apostrophe followed by an ordinary letter is literal).
- An apostrophe directly before `{` or `}` (and `#` or `|` inside plural) starts a quoted section that ends at the next lone apostrophe: `L'{name}` swallows the placeholder; `'{'` prints a literal brace.
- Fix: `L''{name}` for a literal apostrophe followed by a placeholder, or rephrase.
- Libraries differ (FormatJS, ICU4J legacy MessageFormat with mandatory doubling, Java properties files); check yours. Java `MessageFormat` requires `''` for every apostrophe.
- **Localazy does not interpret ICU quoting**: it stores apostrophes literally (its importer counts braces only), so `L'{name}` is a problem of your runtime library, not of Localazy. `icu_lint.py --profile localazy` downgrades the apostrophe findings accordingly.

## Tags
FormatJS and some libraries allow rich-text tags inside messages (`<b>{n}</b>`); the tag names are not translated and must be kept balanced. i18next uses `<0>...</0>` numbered tags (Trans component).

## MessageFormat 2
MF2 (`.input {$count :number} .match $count one {{...}} * {{...}}`, `{$name}`) is a different syntax. `icu_lint.py` detects it and exits 3 instead of guessing. Do not mix the two in one catalog.

## Self-check list
1. Every plural/select has `other`.
2. No literal `1` in a `one` branch; use `#`.
3. Target languages have their required categories (`plural_forms.py LANG`).
4. No apostrophe directly before a brace unless a quote is intended.
5. The sentence is complete inside each branch (no fragments joined elsewhere).
