# What find_candidates.py cannot see

Regex based, not a parser. Always review hits and sweep for misses.

- Text split by inline markup (hits are flagged `split_by_markup`; digits-only fragments such as `10,000` are dropped, so re-read the sentence): `Trusted by <b>10,000</b> teams` yields two fragments. Merge them into one
  message with the library's rich-text component, not two keys.
- Strings built elsewhere: variables, ternaries (`cond ? 'A' : 'B'`), template literals outside the
  recognised calls/properties, `setError('...')`, `throw new Error('...')` shown to users.
- Props and attributes beyond the scanned set (`placeholder`, `title`, `alt`, `aria-label`,
  `aria-description`, `label`, `tooltip`), custom component props such as `<Modal heading="...">`.
- Strings in data files (config, route tables, constants modules), server-rendered templates, Markdown.
- Low-confidence `js-prop` hits (`title:`, `label:`...) may be enum values or API payloads.
- Right-to-left, pluralisation and gender are never detected; read the sentence.
- Vue/Svelte: only `<script>` blocks are scanned for JS strings, only templates for text.

- Computed expressions inside text (`{3 - attempts}`) get a guessed placeholder name; the hit carries `complex_expressions`.
- Brand names and fixed labels ("PRO", "Beta") are reported like any text: decide with the user.

## What no scanner can tell you about Localazy

- Whether a string is too long: the public docs say 32 kB per string (and suggestions degrade above 4 kB); **[V, code reading]** the importer skips content over 65,535 characters of serialised JSON (plural forms included), truncates comments at 8,192 characters, rejects keys over 4,096 characters and arrays over 100 items, and [D, not in code] the docs say similar-text suggestions degrade above 4,096 characters (4 kB). The CLI refuses an upload over 5 MB after compression and normal files hold at most 40,000 keys. `key_suggest.py` marks candidates over 4,096 characters as `too_long`.
- Key-name collisions that only appear in the Localazy project (a key that is a parent of an existing key there). Compare with the source catalog and the keys already uploaded.
