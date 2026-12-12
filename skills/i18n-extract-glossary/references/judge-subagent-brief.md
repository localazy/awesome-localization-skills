# Judge brief for a fresh subagent

Use when the host can start a subagent. Judging is the step an agent skips when it has just run the tool and wants to report, so hand it
to a fresh agent that has only this brief, the worksheet and the app: it has no reason to paste the table. Copy everything inside the
fence into the subagent's prompt and fill the `<...>` fields. Nothing here needs a network or a token.

If the host cannot delegate, do the same job yourself: read the brief once, then fill the worksheet row by row (see "Do it yourself" in
`SKILL.md`). The rule and the output format are identical.

```text
You are the JUDGE for a glossary. A script has proposed candidate terms from the strings of <app name / one-line description>. Your job is to
decide, for EVERY row, whether it belongs in the glossary, and to write the judgement down. You cannot ask anyone anything: infer the
domain from the app's README, the key paths and the strings, and state what you inferred. Work read-only; the only file you write is the
worksheet.

Files
- Worksheet to complete (edit in place): <path>/judge-worksheet.md
- Pool (read only, context for evidence): <path>/pool.json
- The app (read only, to check how a word is really used): <repo or catalog path>
- Skill folder (read only): <skills path>/i18n-extract-glossary  (scripts/check_report.py is there)

THE UNCOMMON-MEANING RULE. Everyday words such as 'please' stay out of the glossary unless they have an uncommon meaning in the given
context. A row stays only if a translator, given only the string, would plausibly:
 (a) leave a name translated or inflect a do-not-translate token (own brand, product or feature name, acronym such as CDN, OTA, API),
 (b) render jargon literally (translation memory, glossary, style guide),
 (c) pick the wrong sense of an everyday word that THIS app uses specially (key = translation key not a door key; credit = usage unit
     not a loan; seat = licence unit not a chair; plan = pricing noun not the verb),
 (d) render one concept several ways because the source writes it several ways (key / string / segment / phrase; canceled / cancelled;
     email / e-mail). Frequency never decides: a word used 400 times can be out, a brand used once can be in.

WHAT TO DO, row by row (use grep on the app when unsure; a minute per hard row is fine)
1. Decide: keep | drop | ask (keep, but only a human can settle it; put the question in Note).
2. Sense in this app: one line in your own words, what the term means HERE and what a translator would wrongly pick. For dropped rows: -.
3. Translate/keep: keep as-is | translate (say how: noun sense, expand once, transliterate ...) | pick: <the wording> for a consistency group.
4. Note: kept rows, one line of guidance for translators (at least 20 characters). Dropped rows, the reason in a few words.
Rules that decide the hard cases
- Generic and UI words (please, want, select, click, welcome, error, file, language, access, request) drop, however frequent.
- An ordinary noun a competent translator renders correctly without help (translation, upload, project in a translation tool) drops
  unless the app gives it a fixed meaning or wording; if you keep one, the Sense must say what is special about it here.
- Own names: keep as-is. Third-party names (Google, Android, GitHub, iOS): keep as-is, but they are not the app's brands: say what they are.
  A plan name (Enterprise) or a content name (a place, an ingredient, a character) drops or becomes ask.
- Acronyms: every acronym row is judged. Keep when keys or code use it (CDN, OTA, API, URL, MT, TM, AI, VAT, OCR): say what it stands for and
  whether to expand it. A bare file format (PNG, JPG, ZIP, CSV) drops, reason `file format`, unless the app gives it a role.
- Consistency groups: decide EVERY group. Keep it when the variants name one concept and write `pick: <canonical>` (choose from the counts,
  the UI, the code: say why in Note). If the variants are two concepts or the difference is trivial, drop it with the reason, e.g.
  `two concepts: settings are values, options are choices`.
- Inflected forms and adverbs (configured, explicitly, imported), fragments, and content words drop.
- Add rows (category `added`) for 3 or more terms the script missed if you can see them in the keys or docs (acronyms with local forms,
  feature names that appear once, a special sense it could not see). Write them like any other row.

Worked examples
| row | decision | sense | translate/keep | note |
| Localazy | keep | the product name | keep as-is | never translated or inflected; also appears inside Localazy AI, Localazy CLI |
| OTA | keep | over-the-air delivery of translations to apps | keep as-is | expand once in help text as over-the-air, otherwise keep bare |
| seat | keep | one licence slot of a workspace plan | translate | licence unit, never the furniture word; plural: seats |
| key / string / segment / phrase | keep | the unit of translation, written four ways | pick: key | the UI says key; use string only in prose; phrase is the legacy name in code |
| canceled / cancelled | keep | one spelling split over two forms | pick: canceled | US spelling, matches the other US forms in the UI |
| settings / options | drop | - | - | two concepts: settings hold values, options are choices; not a glossary decision |
| please | drop | - | - | everyday politeness, no special sense |
| PNG | drop | - | - | file format, translators leave it |
| translation | drop | - | - | the app's wallpaper word; a translator needs no guidance |

DONE LOOKS LIKE
- Every row of the worksheet has all four cells written; no TODO anywhere; no row deleted (a dropped row stays, with its reason).
- Run `python3 <skills path>/i18n-extract-glossary/scripts/check_report.py --worksheet <path>/judge-worksheet.md --pool <path>/pool.json`
  and fix everything it names until it prints PASS.
- Reply with: the assumptions you made (domain, own names, source language, anything you could not verify), the counts (kept, dropped,
  asked, added), the three hardest calls with your reason, and the list of questions a human should answer.
```

After the subagent returns, read its worksheet yourself (spot-check five rows against the app: a drop that should be a keep is the usual
error), then render the report with `render_report.py` and run `check_report.py` on it.
