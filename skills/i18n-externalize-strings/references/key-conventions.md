# Key conventions

- **Semantic, not textual.** `checkout.button.pay_now`, not `Pay now` and not `button1`.
  No sentences as keys: a text edit would otherwise force a key rename, and in Localazy a rename
  creates a new untranslated key and leaves the old translations on the old key [V].
- **One key per meaning.** The same text with the same meaning shares one key; the same word with
  two meanings ("Post" noun and verb) gets two keys.
- **Namespace per feature or component**, snake_case, matching the catalog file layout when the
  project splits catalogs. If the project already has a convention, follow it over this one.
- **Structure follows the format.** Nested keys need a format with structured-key support; flat
  `snake_case` with `_` is safe everywhere. Format capability differs per format [V]; check
  the format's documentation when unsure.
- **A key is a leaf or a parent, never both** (`auth.button` and `auth.button.login` cannot coexist in JSON or YAML; in a nested file Localazy omits the parent string on download and keeps the children; flat keys with dots are separate keys there, your runtime may still conflict). **[V]** The `keySeparator` option of `localazy.json` only affects `includeKeys`/`excludeKeys` matching, it does not change how keys are stored or exported. Avoid `__llsg_` in key names (**[V, code reading]**): such keys are skipped on import (reserved for segmentation).
- **Stable file names**: Localazy identifies a string by path + file name + key (+ module, build type, flavor). Renaming a catalog file or folder makes every key new.
- **Variables are named, not positional**: `{name}`, `{count}`.
- **Plurals**: one key with plural forms, not `count == 1 ? a : b` in code.
- **Never concatenate**: whole message per key, variables inside it, markup via the library's rich-text
  component.
- Scripts' default: `namespace.element.slug`, slug of at most 4 words / 30 chars; collisions get `_2`.

## Do not externalize

CSS classes, ids, test ids, routes and URLs, enum values, log and debug messages, developer errors,
CLI flags, brand text that is deliberately fixed (consider the glossary instead), code samples.
Add `i18n-ignore` on a line to keep the scanner from reporting it.
