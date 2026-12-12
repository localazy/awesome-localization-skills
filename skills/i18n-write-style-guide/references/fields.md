# From the judged rules to the Markdown guide

The Markdown guide is valid for any tool or translator. The choice values come from `scripts/style_guide_fields.json` (the fields and values of a Localazy style guide [V]); the renderer refuses any other value.

| Rule | Markdown section | Value |
|---|---|---|
| `tone` | Tone | one of the 16 `tone` values; `brand_voice` (a `brandVoice` value) only when the user chose one |
| `formality` | Formality | `veryFormal`, `formal`, `neutral`, `casual`, `veryCasual`; per language, or without `language` for all languages |
| `address` | Forms of address | none: the sentence is the rule (set per language only) |
| `verb-form` | Buttons and labels | `imperative`, `infinitive`, `nominal` |
| `gender` | Gender | `male`, `female`, `neutral`, `contextDependent` |
| `capitalization`, `punctuation` | Capitalization, Punctuation | none: the sentences are the rule, for all languages (language `null`) or for one |
| `do-not-translate` | Do not translate | none: one sentence with the names; the names themselves belong in the glossary with `translateTerm: false` (`i18n-extract-glossary`) |
| `product`, `audience` | About the product, Audience | none: the sentences are the rule |
| `links` | Links | an object of names to http or https URLs, for example `{"docs": "https://...", "web": "https://..."}` |

Refused: a value that is not in `scripts/style_guide_fields.json`, a text with a NUL character, a URL that is not an http or https URL with a host, a URL name over 64 characters.

Other choice fields of the file (`sentiment`, `industry`, `projectType`, `domain`, `audienceExpertise`, `audienceEducation`, `transcreation`, `urlHandling`, `accuracy`) have no worksheet rule: this skill writes only what the repository's evidence or the user's answer supports, and these are project settings, not findings.
