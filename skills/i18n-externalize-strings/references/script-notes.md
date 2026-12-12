# Script notes: find_candidates.py and key_suggest.py

Moved out of SKILL.md. Read when you run either script and need the detail of what it reports, skips or refuses.

## find_candidates.py

Scans JSX/TSX, Vue, Svelte, HTML/Angular templates and JS/TS. Reports text nodes, user-facing
attributes, alert/toast-style calls and message-like object properties, with `confidence`
(high/medium/low). Prefer your own key when the generated slug reads badly. Exit 0 none, 1 found, 2 usage, 3 unsupported file. It is regex-based: read
each hit in context, drop false positives, and look for what it cannot see (`references/limits.md`).
It also reads inline Angular templates and HTML in template literals (an `innerHTML =` assignment of a backtick string), `error = '...'` state
assignments, and sentences hidden in expressions: `conditional_text` (`n === 1 ? 'message' : 'messages'`: a plural faked
with a ternary, make it one plural message) and `concatenated_sentence` (`'Showing ' + n + ' of 50'`, a template literal:
one message with placeholders). Modules that only hold message text (`messages.ts`, `i18n.ts`, `locales/en.ts`) are skipped
in a directory scan with a stderr note: they are the catalog, name them explicitly to scan them.
Hits flagged `split_by_markup` are fragments of one sentence around `<a>`/`<b>`: merge them into
one message using the library's rich-text component (recipes per library in `references/libraries.md`). Hits with `complex_expressions` (`{3 - n}`)
have a placeholder name that hides a computation: compute it first, then pass a named value.
Exit 1 on a re-run only means hits remain: judge whether they are strings you chose to leave.

## key_suggest.py

Convention `namespace.element.slug` (`references/key-conventions.md`), collision-safe and
deterministic (slug = first words of the first sentence; sample or placeholder-like text such as `you@example.com` gets an odd slug and is often not translatable at all: decide with the user); identical text reuses one key; existing catalog text reuses its existing key.
Keys follow the catalog's own style when `--catalog` shows one (`--case camel|snake|kebab` forces it; `--sep` for flat files):
the suggestions are a start, rewrite the ones that do not read like the project's keys.
`--placeholder-style double` gives `{{name}}` for i18next, the default `{name}` suits vue-i18n,
ICU, react-intl. Adjust keys to the project's own convention when it differs.
