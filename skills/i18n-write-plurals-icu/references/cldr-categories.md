# Plural categories by language (cardinal)

Two tables, both reachable from the scripts (`python3 scripts/plural_forms.py LANG...` for CLDR, add `--profile localazy` for Localazy's own forms):

- **CLDR** (default): current CLDR cardinal rules. The number rules in `scripts/cldr_plurals.py` are hand-written for the languages in the table below and were checked against Node `Intl.PluralRules` (CLDR 48, ICU 78) on 2026-11-29 with a sweep of 0..200 plus decimals; that check found and fixed ff, hy, kab (`i = 0,1`), lb (`n = 1`) and is (decimal rule). Categories marked * are optional: only round millions (fr, es, it, pt, ca) or fractions (cs, sk, lt) reach them.
- **Localazy default forms**: what Localazy itself stores per language, from `scripts/localazy_plural_forms.json` (Localazy's default plural data, 2024-06 snapshot; provenance and date are in the file). It is **older CLDR**, so it differs for 15 language codes: ru, uk, pl, be have **no `other`** (one, few, many); cs, sk, lt have **no `many`**; fr, es, it, pt, pt-PT, ca have **no `many`**; he has an **extra `many`**; mt has **no `two`**. 374 of Localazy's 566 base languages have no data at all and default to **`other` only**. A project can change this with Custom plurals (Professional plan); `GET /projects/{projectId}/plurals` returns the authoritative forms per project language, so prefer it over this table for a real project. These rules come from reading Localazy's code; none was run against a live project.

| Language | CLDR categories | Localazy default forms | Example numbers per CLDR category |
|---|---|---|---|
| en | one, other | one, other | one: 1; other: 0 2 3 |
| de | one, other | one, other | one: 1; other: 0 2 3 |
| nl | one, other | one, other | one: 1; other: 0 2 3 |
| sv | one, other | one, other | one: 1; other: 0 2 3 |
| da | one, other | one, other | one: 1 0.1 0.5; other: 0 2 3 |
| nb | one, other | one, other | one: 1 1.0; other: 0 2 3 |
| fi | one, other | one, other | one: 1; other: 0 2 3 |
| es | one, many*, other | one, other **(differs)** | one: 1 1.0; many: 1000000; other: 0 2 3 |
| pt | one, many*, other | one, other **(differs)** | one: 0 1 0.0; many: 1000000; other: 2 3 4 |
| pt-PT | one, many*, other | one, other **(differs)** | one: 1; many: 1000000; other: 0 2 3 |
| it | one, many*, other | one, other **(differs)** | one: 1; many: 1000000; other: 0 2 3 |
| fr | one, many*, other | one, other **(differs)** | one: 0 1 0.0; many: 1000000; other: 2 3 4 |
| ca | one, many*, other | one, other **(differs)** | one: 1; many: 1000000; other: 0 2 3 |
| ro | one, few, other | one, few, other | one: 1; few: 0 2 3; other: 20 21 22 |
| hu | one, other | one, other | one: 1 1.0; other: 0 2 3 |
| tr | one, other | one, other | one: 1 1.0; other: 0 2 3 |
| el | one, other | one, other | one: 1 1.0; other: 0 2 3 |
| bg | one, other | one, other | one: 1 1.0; other: 0 2 3 |
| he | one, two, other | one, two, many, other **(differs)** | one: 1 0.0 0.1; two: 2; other: 0 3 4 |
| hi | one, other | one, other | one: 0 1 0.0; other: 2 3 4 |
| fa | one, other | one, other | one: 0 1 0.0; other: 2 3 4 |
| ar | zero, one, two, few, many, other | zero, one, two, few, many, other | zero: 0 0.0; one: 1 1.0; two: 2; few: 3 4 5; many: 11 12 13; other: 100 101 102 |
| cy | zero, one, two, few, many, other | zero, one, two, few, many, other | zero: 0 0.0; one: 1 1.0; two: 2; few: 3; many: 6; other: 4 5 7 |
| ga | one, two, few, many, other | one, two, few, many, other | one: 1 1.0; two: 2; few: 3 4 5; many: 7 8 9; other: 0 11 12 |
| cs | one, few, many*, other | one, few, other **(differs)** | one: 1; few: 2 3 4; many: 0.0 0.1 0.5; other: 0 5 6 |
| sk | one, few, many*, other | one, few, other **(differs)** | one: 1; few: 2 3 4; many: 0.0 0.1 0.5; other: 0 5 6 |
| pl | one, few, many, other | one, few, many **(differs)** | one: 1; few: 2 3 4; many: 0 5 6; other: 0.0 0.1 0.5 |
| ru | one, few, many, other | one, few, many **(differs)** | one: 1 21 31; few: 2 3 4; many: 0 5 6; other: 0.0 0.1 0.5 |
| uk | one, few, many, other | one, few, many **(differs)** | one: 1 21 31; few: 2 3 4; many: 0 5 6; other: 0.0 0.1 0.5 |
| be | one, few, many, other | one, few, many **(differs)** | one: 1 21 31; few: 2 3 4; many: 0 5 6; other: 0.1 0.5 1.5 |
| sl | one, two, few, other | one, two, few, other | one: 1 101 1000001; two: 2 102; few: 3 4 103; other: 0 5 6 |
| hr | one, few, other | one, few, other | one: 1 21 31; few: 2 3 4; other: 0 5 6 |
| sr | one, few, other | one, few, other | one: 1 21 31; few: 2 3 4; other: 0 5 6 |
| bs | one, few, other | one, few, other | one: 1 21 31; few: 2 3 4; other: 0 5 6 |
| lt | one, few, many*, other | one, few, other **(differs)** | one: 1 21 31; few: 2 3 4; many: 0.1 0.5 1.5; other: 0 10 11 |
| lv | zero, one, other | zero, one, other | zero: 0 10 11; one: 1 21 31; other: 2 3 4 |
| mk | one, other | one, other | one: 1 21 31; other: 0 2 3 |
| is | one, other | one, other | one: 1 21 31; other: 0 2 3 |
| ja | other | other | other: 0 1 2 |
| zh | other | other | other: 0 1 2 |
| ko | other | other | other: 0 1 2 |
| vi | other | other | other: 0 1 2 |
| th | other | other | other: 0 1 2 |
| id | other | other | other: 0 1 2 |
| ff | one, other | one, other | one: 0 1 0.0; other: 2 3 4 |
| hy | one, other | one, other | one: 0 1 0.0; other: 2 3 4 |
| kab | one, other | one, other | one: 0 1 0.0; other: 2 3 4 |
| lb | one, other | one, other | one: 1 1.0; other: 0 2 3 |

Reading the table: `ru` gives `one` to 1, 21, 31 (not 11), `few` to 2-4, 22-24 (not 12-14), `many` to 0, 5-20, 25-30 and `other` to every fraction; Localazy's ru has no `other`, so (code reading) decimals fall into its last form `many`. `ar` has all six. `ja`, `zh`, `ko`, `vi`, `th`, `id` have only `other`: one catalog form is enough, and a `one` form is never selected. For he, mt and is, Localazy's number rules are the older ones too (he: 20, 30, 40... are `many`; mt: 2 is `few`; is: any decimal is `one`); `--profile localazy --number ...` applies them.

## Category-only languages
These CLDR 48 category sets are known but no number rule is transcribed (`--number` prints "n/a"; under `--profile localazy` Localazy's own sample numbers are shown): an, ars, asa, bal, bem, bez, bh, bho, bm, bo, br, brx, ce, ceb, cgg, chr, ckb, cv, doi, dsb, dv, dz, ee, fo, fur, gom, gsw, guw, gv, haw, hsb, ig, ii, in, io, iu, iw, jbo, jgo, ji, jmc, jw, kaj, kcg, kde, kea, kkj, kl, kok, ks, ksb, ksh, kw, lag, lg, lij, lkt, lld, mas, mgo, mo, nah, naq, nd, nnh, nqo, nr, ny, nyn, om, os, osa, pap, pcm, prg, rm, rof, root, rwk, sah, saq, sat, scn, sd, sdh, se, seh, ses, sg, sgs, sh, shi, si, sma, smi, smj, smn, sms, sn, ss, ssy, st, su, syr, teo, tig, tn, to, tpi, ts, tzm, ve, vec, vo, vun, wae, wo, xog, yo.
Example: `br` is `one, two, few, many, other`; `dsb`/`hsb` `one, two, few, other`; `ksh`/`lag`/`prg` `zero, one, other`; `iu`/`naq`/`se`/`sma`/`smj`/`smn`/`sms`/`smi` `one, two, other`; `gv` `one, two, few, many, other` in CLDR 48 but `one, two, few, other` in Localazy; `si` `one, other`; `ceb` `one, other`.

## Not in either table
A language in neither table is reported as unknown (exit 3). A language Localazy knows but has no plural data for gets `other` only there. Look anything else up in the CLDR chart (https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html) rather than guessing. Ordinal rules (`selectordinal`) have a small separate table in `scripts/plural_forms.py` (`--ordinal`); most languages have only `other` for ordinals, and Localazy has no ordinal plural support (it never converts `selectordinal`).
