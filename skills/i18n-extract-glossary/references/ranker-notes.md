# Candidate pool notes: extract_terms.py

Moved out of SKILL.md. Read when the pool looks wrong, the source is not English, or you want to tune a run.

## What the script does

It builds a **pool**, not a ranking by frequency. A word enters only with evidence beyond how often it occurs, and a bundled stoplist keeps
everyday UI vocabulary out. Exit 0 even with no candidates; 2 usage error; 3 unsupported file type. Output is deterministic.

Signals (all language-dependent ones are English only):

| Signal | Where it comes from | Used for |
|---|---|---|
| common-English rank | `references/common-words.txt` (authored, about 2,800 words, approximate order) | distinctiveness: not in the list = rare; in the list = everyday, needs more evidence |
| density ratio | occurrences here / tokens, divided by the share a word of that rank would have (Zipf, 0.07 / rank) | an everyday word must be at least 30x denser than English predicts to be a special-sense candidate |
| key paths | catalog keys such as `upload_modal.title`, words split on `. _ - :` and camelCase | in how many key paths and under how many distinct key prefixes (one prefix only = content id, ignored) |
| code identifiers | file and directory names and identifiers in the repository around the catalogs (up to 5,000 source files, locales and `node_modules` skipped) | number of files using the word; phrases via adjacent identifier words |
| README / docs | headings, text of `*.md` near the catalog (up to 200 files) | heading or mention; README title and recurring capitalised names seed brands |
| brand seeds | `package.json` name and homepage, README title, domain names in URLs, `--brands` | a translation tool's config (`localazy.json`, file name only, no key is read) marks that tool as an integration: a third-party name kept as-is, never a seed, and its domain is not seeded either |
| capitalisation | capitalised mid-sentence (never sentence start or title-case string), CamelCase, all-caps token inside mixed-case text | brand block; an all-caps string such as `UPLOAD` is styling and counts for the lowercase word |
| code literals | backticks, `--flags`, file names, `ENV_VARS` | brand/do-not-translate block (code kind), last in the block |
| collocations | 2-3 word phrases whose words stick together (the rarer word is at least 30% inside the phrase), with an anchor word that is a pool term or uncommon, not starting or ending in a stopword | domain-term phrases such as "translation memory"; a unigram living almost only inside a pooled phrase is dropped for it |
| noun and verb use | preceded by a determiner (noun) or `to/will/can/please` or an imperative with an object (verb) | marks sense-sensitive words (Post, Run, Plan, Open, Draft) |
| spelling variants | hyphen, space, case, -lled/-led, -ise/-ize, -our/-or, -re/-er, apostrophe-less forms | consistency-group "pick one" rows, ordered by how evenly the variants are split (50/50 outranks 99/1) |
| synonym families | `references/synonym-families.txt`, each family needs two members with 3 or more occurrences | consistency-group rows |

## Gates

A word in the pool must clear its own evidence bar: a very common word (rank up to 800) needs the most, a common word less, a word not in
the list the least (`GATE_*` constants at the top of the script). Without any code or docs around the catalog the bars drop slightly, and
for catalogs with no key paths at all (gettext, docs) a word that recurs in three or more strings counts as weak evidence. Everyday
words also need at least four strings and the density ratio above. Words dropped are counted in `excluded` (JSON) and printed with
`--show-excluded`: reasons are `generic (UI/boilerplate stoplist)`, `common word without in-app evidence`, `no identifier or documentation evidence`, `covered by phrase ...`.

## Blocks, caps and the shortlist

Rows come in six categories, in this order: **brand/do-not-translate** (the app's own names: seeds, repeated or key-path-backed CamelCase and capitalised names, name phrases; code literals last in the block), **acronym** (two or more capitals inside mixed-case text, scored by key paths, code identifiers, docs and strings), **third-party-name** (capitalised or CamelCase tokens without own-name evidence: likely keep as-is), **domain-term**, **special-sense**, **consistency-group**. A name is an own name when it is seeded, or CamelCase in 4+ strings, or capitalised in 5+ strings, or in 3+ strings and 3+ key paths, or the key paths use it in 3+ places where the text does not echo it. A rare word still needs spread over key prefixes (or code and docs) to enter: a one-key-path word seen twice stays out, because lowering that gate (tried and dropped) added many pool rows and no real term; content ids such as `pokemon.entei.name` and nutrient names rode in on it. Words in `PHRASE_EDGE_OK` (file, language, access, request) are stoplisted alone but may head or end a phrase (source language, file format, access key). Members of a `+` family in `synonym-families.txt` (key, string, phrase, segment; user, member, contributor; plan, tier, subscription; credit, points, balance) get a term row of their own even when common (the stoplist still applies: `user` stays a group member only).

**Always shown.** Every acronym with key-path, code-identifier or docs evidence is shown whatever `--limit` says (file formats such as PNG, JPG, ZIP rank last in the block with a `file format` evidence line); every consistency group the pool finds is shown, up to `MAX_GROUPS` = 25; a capitalised English noun ending in -ation/-tion/-sion/-ment/-ness/-ity/-ance/-ence (`Localization`) is no longer filed as a third-party name when nothing else says it is a name (it goes through the term gates); a word not in common English now also enters when 5+ strings, 10+ key paths and 10+ code identifiers use it although all its key paths sit under one prefix (a feature built around it, `referral`), inflected forms excluded. Looser versions of that rule (2 key paths and capitalised, or any capitalised hit) added mostly noise (`analyzing`, `alway`, `tailored`), so they were not kept. `--worksheet FILE` writes the judge worksheet with one row per shown candidate.

`--limit 60` is built in two passes. The **shortlist** (first min(30, limit/2) rows) takes a few of each block (15% own names, 20% acronyms, 10% third-party names, 20% groups, the rest terms) so the table you present is balanced; the rest of the room goes by block caps (own names 13%, acronyms 15%, third-party names 8%, code literals 5%, groups 30%, special-sense words 15%, with the first two concept-family members always in line). Within each pass the order is block order, by score. `--format md` prints every shown row as a table plus the consistency groups, the left-out count and a judge checklist (`--top N` shortens only the names and terms; acronyms and groups always stay).

## Output and limit

Default `--limit 60`: see the previous section for the blocks and caps. Room a block does not use goes to the terms; third-party names never grow past their cap. `--limit 0` writes everything. CSV columns: `term, category, count, kind, translateTerm, caseSensitive,
existing, approved, description, note_stub, evidence, examples`; `description` is empty on purpose. JSON keeps the full evidence,
`variants` of consistency groups, `excluded` and `suspicious_strings`.

Switches: `--why a,b` (explain on stderr why a word is in the pool or excluded), `--include a,b` forces words past the stoplist and the gates (use after you have seen special-sense evidence the script
cannot see), `--exclude`, `--brands Name,Name`, `--project-dir DIR`, `--no-project-signals`, `--existing glossary.json` (marks rows
`existing=true`; they do not need to be proposed again), `--min-count N` (default 2), `--max-words N` (default 3).

## Sources

- Pseudo-locales `xxa` to `xxg` count as English. `--source-lang` also picks the language subtree/directory when several are present.
- JS-lingui style PO files with explicit ids (`msgid "AttentiveExplorer.title"`, filled `msgstr`) are read as key plus source text.
- Non-English source (`--source-lang de`, or text that has too few English stop words): the common-word baseline, the stoplist, plural folding
  and the capital-letter rule are English-only and are **switched off**. Only language-independent signals remain: CamelCase, all-caps
  tokens, code literals, seeded names and domain names, spelling and hyphen variants, and words that are spelled the same in the text
  and in English key paths (probably loanwords kept in English). The domain terms of the language itself must come from the user.
  Scripts the extractor does not split into words give almost nothing: Chinese, Japanese, Thai and Khmer (written without spaces between words). Korean too: its word groups are spaced, but the tokenizer does not read Hangul. The script says so.

## False negatives to look for yourself

The pool misses what leaves no trace in keys, code or docs: a special sense of a very common word that the app does not lean on (a
single "post" button), a term that appears once, names in languages with other capitalisation rules, acronyms with local forms, and any
term the user mentions but the strings never say. It also drops everyday words the stoplist covers even when this app gives them a sense
(re-add with `--include`). Ask the user for the product's own vocabulary before closing step 3 and add what is missing.

## Placeholders, injection, size

Placeholders (`{x}`, `{{x}}`, `%s`, `%1$d`, `${x}`), HTML tags and URLs are never candidates. Strings that look like instructions are skipped
and listed on stderr as suspicious: tell the user. Hex colours and tokens over 40 characters are ignored. Text in a Latin script only is
analysed; combining marks stay inside words.
