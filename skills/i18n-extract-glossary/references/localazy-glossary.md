# Localazy glossary: what is known

Sources: Localazy's code [V] (read 2026-11-25) and the docs https://localazy.com/docs/api/glossary and https://localazy.com/docs/general/glossary (read 2026-11-29 through a summarising fetcher, [D]). Code beats docs. [?] = not decidable. Self-contained.

## REST API

- [V] Base `https://api.localazy.com`, `Authorization: Bearer <token>`; project token or organization token. **A translation (AI-scope) token is not accepted on glossary routes, and CLI `readKey`/`writeKey` are not API tokens.**
- [V] Roles: `GET /projects/{projectId}/glossary` and `GET .../glossary/{id}` need **viewer** or higher; `POST .../glossary`, `POST .../glossary/batch`, `PUT .../glossary/{id}`, `DELETE .../glossary/{id}` need reviewer or higher.
- [V] Fields: `id` (responses; ignored on create), `description` (<= 2000 chars), `translateTerm` (default true; false = do not translate), `caseSensitive` (default false), `exactMatch` (default **true**), `term` = list of `{lang, term}`. **Only `term` is required.** Include the source language term, even for non-translatable terms: the API does not reject its absence, but a term without one has no duplicate identity and is never merged or skipped.
- [V] **`exactMatch`** is real: the UI's "Match whole word". True = letter boundaries (no stemming, so add plural forms as separate terms), false = substring. It defaults to true when omitted.
- [V] Term text <= **100 chars**, description <= 2000, both counted in UTF-16 units; over that the API answers 400 `text_too_long`.
- [V] Responses: get returns `id` plus the fields; list wraps them under `glossaries` (own terms only: terms inherited from connected projects are not listed or counted); create returns `result` = the new id; update and delete return `result: true`. Language codes come back as `cs_CZ`, `zh#Hans`.
- [V] **`PUT` is a full replace**: omitted fields reset to their defaults and languages not sent are dropped. There is no PATCH. The only merge-style write is `POST .../glossary/batch` (create-or-merge, many terms per request, answers `{"result":true,"created":[...],"updated":[...],"skipped":[...]}`); there is no "partial update by term" otherwise.
- [V] **Duplicates**: same trimmed source text and same `exactMatch`; case only matters when both terms are `caseSensitive`. A single create or update that collides answers **409** `glossary_term_exists` with `conflictingId`.
- [V] **1000 terms per project** (own terms only; error `too_many_glossary_items`); no pagination. No glossary export is documented or exists: the GET list is the only dump.
- [V] **Language codes**: input is lenient (`en-US`, `en_US`, `pt-BR`, `zh-Hans`, `zh#Hans` all parse; an unknown region silently falls back to the bare language, an unknown language is `unknown_lang`); output is the internal form (`en_US`, `pt_BR`, `zh#Hans`). `to_localazy.py` writes that form.
- [V] Error body `{"success":false,"code":<int>,"error":"<slug>","message"?:...}`.
- Rate limits: [D] docs say 100 requests/minute and 10/second; [V] the edge allows 250/minute and 25/second per credential.
- `{projectId}` accepts the project id or slug.

## Web UI [D]

Switches: case sensitive, whole word only (= `exactMatch`), translate to other languages (off = keep as is). Whole word applies to exact forms: add plurals as separate terms. Overlapping or nested terms are weak (a short term inside a longer one can win). Import: CSV, XLS or XLSX with a header row, up to 10 MB and 1000 terms, only into an empty glossary, description up to 2000 characters. Glossary and TM are free on all plans; sharing across projects needs Professional (Connected Projects, up to 5 projects, glossary propagates two-way and transitively).

## MT engines

[D] Localazy AI uses the glossary fully; Google applies a glossary only; DeepL supports selected language pairs (plus formality); Amazon ignores it (glossary managers exist in code only for DeepL and Google). AI suggestions are regenerated (and billed again) when the target glossary changes [D; exact cache key not traced].

## Files produced by `scripts/to_localazy.py`

- Neutral CSV: `term, translateTerm, caseSensitive, description, lang:<code>...`; neutral JSON: `{"terms": [{"term", "translateTerm", "caseSensitive", "description", "translations": {"<lang>": ""}}]}`. Our own shape, not a Localazy payload.
- `--format api`: `{"endpoint", "existing_count", "limit", "exactMatch", "requests": [<POST bodies>]}`. Bodies carry `description` (omitted when empty), `translateTerm`, `caseSensitive`, **`exactMatch` always** (true; `--substring` writes false) and `term[{lang,term}]` with normalised language codes. A term over 100 chars or a description over 2000 makes the command exit 1.
- `--existing` skips a row when the server would call it a duplicate (same trimmed text and exactMatch, case only if both are caseSensitive).

## Before the files are used

This skill sends nothing: the request bodies are for the user's own import step. A per-term POST can only create (a duplicate answers 409); `/glossary/batch` merges into same-identity terms, so it fits only when that is acceptable.
