# Export notes: to_localazy.py

Moved out of SKILL.md. Read when you export approved rows: exit-1 causes, language-code forms and the web import.

## Export (to_localazy.py)

Exit 1 means nothing was approved, the batch would exceed the limit of 1000 terms per project, or a term is
over 100 characters or a description over 2000 (the API answers `text_too_long`). `--existing` takes a saved
`GET /projects/{id}/glossary` body (`{"glossaries": [...]}`): terms the server would treat as duplicates (same
trimmed text and `exactMatch`, case only counts if both are `caseSensitive`) are skipped, and all of them count
toward the 1000 (terms inherited from connected projects are not in that list). The API list has no pagination
and there is no export endpoint, so that GET is the only way to dump a glossary. The source language code may be
written `en`, `en_US` or `en-US` (use the `code` from `GET /projects?languages=true`); the script writes the form
the API returns (`en` stays `en`, `en-US` becomes `en_US`, `pt-BR` becomes `pt_BR`, `zh-Hans` becomes `zh#Hans`). **Target languages need `lang:<code>` columns in the reviewed CSV** (the extractor does not create them; add them by hand with draft translations, a `lang:pt-BR` column matches `--lang pt_BR`): without them the payload carries only the source term and the script warns. If you leave out `--lang`, the `lang:` columns found in the reviewed CSV are used (a note says which); `--lang` restricts or adds languages. `--include-existing` writes rows even if the glossary already has them. Brand names: `translateTerm: false`, and the source-language term is
still included. `exactMatch` is written explicitly (true = whole word, the server default; `--substring` writes
false). Whole-word matching has no stemming, so add plurals as separate terms.

## Web import

The web UI import (CSV, XLS, XLSX, header row, 10 MB, 1000 terms) only works into an empty glossary: the neutral CSV
is a starting point for it, not a ready import file. This skill sends nothing: the API bodies of `--format api` are for
the user's own import step, and on the API side `PUT /projects/{id}/glossary/{id}` is a full replace (omitted fields
reset); only `/glossary/batch` merges.
