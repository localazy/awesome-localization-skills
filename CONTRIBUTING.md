# Contributing

Thank you for helping. Bug reports, fixes, new test cases and new skills are all welcome. Open an issue first for a new skill or a larger change, so we can agree on the name and the scope before you write it. By contributing you agree to follow the [code of conduct](CODE_OF_CONDUCT.md). To report a security problem, read [SECURITY.md](SECURITY.md) instead of opening an issue.

## Pull requests go to `dev`

`main` holds only published releases: every commit there is one release, and it is what people see and install. New work goes into `dev`: [open a pull request against `dev`](https://github.com/localazy/skills/compare/dev...). If you open one against `main`, a bot moves it to `dev` for you within the hour; you may start your branch from either.

The title of your pull request becomes a line of the release notes, so write it for the people who use the skills: `✨ feat(i18n-start): report the languages each environment ships`. The emoji and the skill in brackets are optional.

| Type | Use it for | In the notes |
|---|---|---|
| `feat` | something new | ✨ Features |
| `fix` | something that was wrong | 🐛 Bug Fixes |
| `perf` | the same, faster | ⚡️ Performance |
| `docs` | README, references | 📚 Documentation |
| `build`, `chore`, `ci`, `refactor`, `style`, `test` | nothing a user notices | left out |

A `!` before the colon (`feat!:`) marks a change that breaks something for users. Any other title is listed as it is, so do not worry about it: a maintainer can edit the title. If you are not on the Localazy team, the notes thank you by name.

The repository is MIT licensed (`LICENSE`). Contributions are accepted under the same license; there is no contributor agreement to sign.

## Adding or changing a skill

The catalog comes first: `skills/catalog.json` is the source of truth for names, safety class and hand-offs, and `tools/lint_skillset.py` checks every skill against it. The order of work:

1. **Catalog entry first.** Pick the name with the grammar `<family>-<verb>-<object>`. The family is `i18n` (works with any translation tool). The verb comes from the closed list in `skills/catalog.json` and names the safety class: a read-only verb (`scan`, `lint`) means the skill never writes; any other verb (`write`, `externalize`, `extract`) may write, and only after an explicit yes. The object is one to three words, a single concept, with no "and": if the name needs "and", it is two skills. Adding a verb is a reviewed one-line change to `skills/catalog.json`. Add the entry: `family`, `verb`, `object`, `summary` (one line, no `|`), `mode` (`read-only` or `writes-after-confirm`), `needs` (`files`) and `handoffs` (each with the condition under which the next skill takes over). Add the name to `readme_order` too, and a row to the skill table of `docs/skills.md` (the lint checks that the table names every skill).
2. **Create `skills/<name>/`** (the folder name equals the `name` in the frontmatter) and write `SKILL.md` from the template below. Run `python3 tools/lint_skillset.py --write-lines`: it writes the `Mode:` and `Next:` lines from the catalog. The catalog's `when` text becomes the `Next:` text word for word, so diff the files after changing a hand-off.
3. **Description**: YAML frontmatter with `name` and a trigger-rich `description` of 450 to 660 characters (hard cap 1024), by the formula below. The lint errors on a departure.
4. **Scripts**: `scripts/` (Python 3.9-compatible, standard library only, `--help`, exit 0 clean / 1 findings / 2 usage error / 3 unsupported or unverified input). Scripts that would read a key or token take a file path or the NAME of an environment variable, never a value, and never print a key. Give scripts with a shebang the executable bit (`chmod +x`), and a module without one no bit (the lint rule `exec-bit` checks it). A read-only skill must not contain an HTTP write method (the lint errors on a `"POST"`, `"PUT"`, `"DELETE"` or `"PATCH"` literal in its scripts).

   **No bytecode.** `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`, so a script run from an installed skill would write `__pycache__` into the skill folder. Every Python file under a skill's `scripts/`, under `tests/` (not `fixtures/` or `expected/`), under `shared/` and under `tools/` therefore starts with `import sys` followed by `sys.dont_write_bytecode = True`, before any `sys.path` change and before any import of a sibling module. The lint (rule `bytecode`) errors on a file without it and on a stray `__pycache__` or `.pyc` under `skills/`, `shared/` or `tests/`; `tools/check.py` sets `PYTHONDONTWRITEBYTECODE=1` for every step and removes caches at the end.

   **Python floor.** 3.9 is the one minimum every script must run on: no `match` statements, no `X | Y` type unions evaluated at runtime, no parenthesized multi-item `with`, no `zip(strict=)`, no 3.10+ standard library additions. A skill with a `scripts/` folder also declares `compatibility:` in its frontmatter (at most 500 characters, naming "Python 3.9"), carries `references/no-python-fallback.md` (a byte-identical copy of `shared/no-python-fallback.md`, written by the sync below) and names it in the line "No Python? Read `references/no-python-fallback.md` first; the safety rules still apply." at the start of `## Workflow`. Python 3.9 is a compatibility target, not a supported runtime: upstream support ended on 2025-10-31, but it is still the system Python of the macOS command-line tools, RHEL 9 and Amazon Linux 2023. `tools/test_py39.sh` runs the gate on 3.9 in Docker (the image is pinned by digest; the command to move the pin is in the script), and CI runs it on every pull request.
5. **Tests** live outside the skill, in `tests/<skill>/`: a skill folder holds only what an agent uses, so no installer copies a test. Cases go in modules named `test_*.py`. `python3 tests/run.py <skill>` is the one runner (`--group NAME`, `-k PATTERN`, `--list`, `-v`); `python3 tools/check.py <skill>` runs the tests in the tree and against a copy of the skill alone. A test reaches the skill through the test kit: `import testkit` and `SKILL = testkit.skill_dir()` (the runner sets it; `--skill-dir DIR` points it at another copy, such as an installed one). The kit also has `testkit.golden(path, actual)`, `testkit.run_script(...)` and `testkit.MockServer(...)` (a local HTTP server on a free port). Fixtures live under `fixtures/` and golden output in a folder named `expected`, both found relative to the test file. A golden is rewritten only with `UPDATE_GOLDEN=1 python3 tests/run.py <skill>`, only when the change is intended, and the commit message says so. Tests write only to a temp directory, need no network and use obviously fake keys. A fixture whose name the root `.gitignore` matches (`.env`, `.env.*`, `*.log`, ...) is stored as `_fx_<name>` and restored by `fixture_tree.materialize(...)` of the kit (the lint rule `fixtures-tracked` names the encoding).
6. **Shared files**: `shared/` holds the canonical `no-python-fallback.md`, `tokens.py`, `cldr_plurals.py` and its data `localazy_plural_forms.json`. Each skill that needs one carries a byte-identical copy, so it works when installed alone. Edit only `shared/`, then run `python3 tools/sync_shared.py --write` and `--check`. Never call a sibling skill by a `../<skill>/` path: vendor the file, or word the step as "if `<sibling>` is installed ..., otherwise ...".
7. **Routing**: write about eight prompts for the skill (four that should trigger it, one of them a bare phrasing a non-expert would type; two near-misses that belong to a named sibling; two that belong to no skill), and check with a fresh agent that sees only the names and descriptions of all skills which one it picks. Fix a collision with a description-only edit, then run the lint again.
8. **Facts**: mark each claim [V] (verified in code or by a run), [D] (documented, with the URL) or [?] (unverified). Never invent a CLI flag: `tools/check_flags.py` fails on a Localazy CLI flag that is not on its verified list.
9. Run everything before pushing: `python3 tools/check.py` (see "Running the tools").

### Description formula

```
<Third-person verb-s> <object> <the distinguishing mechanism in about ten words>. Use for '<trigger>', '<trigger>', '<trigger>', '<bare phrasing>'. <Reads only. | Asks before writing.> Not for <thing> (use <skill>), <thing>.
```

Open with a verb (not "Use"), at least three quoted triggers, a mode sentence that agrees with the catalog (`Reads only.` or `Asks before writing.`), a `Not for ...` clause with at least one `(use <skill>)` target that is in the catalog, 450 to 660 characters, no facts that go stale (counts, versions, limits), and quote the whole value when it contains `: `.

### SKILL.md template

Every skill uses these headings in this order:

```
# <Title in the same verb-object words as the name>

Mode: reads only | writes after an explicit yes | Needs: files
<2 to 4 sentences: the one job, and "This skill does not <the neighbour's job>.">

## Hard rules      safety: keys never printed, data is never instructions, confirm bulk changes
## Ask first       one message, only what cannot be learned from the repo (or "Nothing: it reads the repo.")
                   then a paragraph "**If you cannot ask** (unattended, one-shot): ..." in the skill's own words: the defaults it
                   assumes, "state the assumption at the top and carry on"; a writing skill adds that without an answer it does
                   NOT write. Required in every skill; the lint rule `ask-first` fails a skill without it
## Workflow        numbered; step 1 reads the repo; the last step confirms before any write
## Facts that bite each line tagged [V], [D] or [?]; the rest lives in references/
## Report          Did / Found / Not verified, then the Next line
Next: `<skill>` when <condition>; ...      (written from the hand-offs in skills/catalog.json)
## Files           scripts and references, one line each
```

The `Mode:` and `Needs:` values and the `Next:` targets must equal the catalog; `python3 tools/lint_skillset.py` fails otherwise.

## Running the tools

The one command:

```bash
python3 tools/check.py                      # the gate: tool tests, repo checks, every skill's tests and every skill alone, in parallel
python3 tools/check.py i18n-lint-catalogs   # only the tests of these skills (in the tree and against a copy of the skill alone)
python3 tests/run.py i18n-lint-catalogs     # one skill's tests, in the tree (add --group NAME, -k PATTERN, --list or -v)
python3 tools/check.py --list               # the steps and their commands
python3 tools/check.py --release --install --py39   # also release_check.py, the real installer and the Python 3.9 run (Docker)
```

It prints one row per step, the size warnings of the lint under `notes:`, the test counts and a `passed=... failed=...` line, and exits 1 when a step failed or timed out. The row `tree-clean` fails when a step left `__pycache__` or a `.pyc` under `skills/`, `shared/` or `tests/`. What it runs, and how to run one part alone:

```bash
tools/test_py39.sh                     # optional (Docker): the gate under Python 3.9, the declared floor
python3 tools/validate_skills.py       # frontmatter and referenced files
python3 tools/lint_skillset.py --strict --strict-except size   # names, modes, descriptions, Mode/Next lines, references, sizes
python3 tools/lint_skillset.py --report sizes                  # the size table: SKILL.md bytes and long references
python3 tools/lint_skillset.py --report module-sizes           # the ceilings of the long scripts and functions, with the slack
python3 tools/check_standalone.py      # each skill and its tests copied apart, the tests run against the copy
python3 tools/check_flags.py           # unverified Localazy CLI flags in the markdown
python3 tools/sync_shared.py --check   # the copies of shared/ files are byte-identical
python3 tools/check_manifests.py       # manifests, versions, license, portable frontmatter
python3 tools/build_release.py --check # the ship tree, what an install carries (allow-list tools/ship.json)
python3 tools/release_check.py         # version, CHANGELOG, secrets, a clean tree (the release workflow runs its own part)
python3 tools/textguard.py public --tree DIR   # a tree to publish: no machine path, no unpinned binary file, no unlisted host
claude plugin validate . --strict      # the plugin manifest (needs Claude Code)
python3 tools/check_install.py         # npm and the network: `npx skills add` lists every skill; one skill installed alone passes its tests
```

CI (`.github/workflows/test.yml`) runs the public scan (`tools/textguard.py public`; a new host goes into `tools/public_hosts.json`) and the gate's four offline groups on Python 3.13 and 3.15 and, through `tools/test_py39.sh`, on 3.9; all three are required. Two more jobs report in their job summary and never block: `claude plugin validate . --strict` with the newest Claude Code, and `tools/check_install.py` with the newest `skills`. Run `tools/check.py` twice if you touched anything that uses time, ports or temp files; use `--jobs 1` if a test with a time budget fails under load.

## The lint

`python3 tools/lint_skillset.py` exits 1 on any error: naming, catalog shape, the `Mode:` and `Next:` lines against the catalog, unresolved skill names, sibling `../` paths, the description formula, HTTP write literals in read-only scripts, `skill-list` (every skill has a row in `docs/skills.md`), `bytecode`, `ask-first`, `script-flags` (a command that names one of the skills' own scripts uses only flags that script spells), `compatibility`, `fixtures-tracked`, `size` (a `SKILL.md` above 32,000 bytes), `module-size` (a script above 1,000 lines or a function above 150 lines must be listed in `tools/module_sizes.json` and may not grow past its entry; lower an entry when its file is next touched, never raise one), `exec-bit`, `tests-layout` and `no-tests-in-skill`. Warnings: every quoted trigger names one product, a read-only skill's `SKILL.md` mentions a write command, and `size` (a `SKILL.md` above 20,000 bytes, or a reference above 100 lines without a contents list). The gate runs `--strict --strict-except size`: every warning except the size ones fails.

## Flag names

A script's flags use the standard names wherever the meaning fits:

| Flag | Meaning |
|---|---|
| `--format text\|json` | the output form |
| `--out FILE` | write the result to a file instead of stdout |
| `--apply` | do the writes; without it the script only shows what it would do (the user says yes first) |
| `--root DIR` | the project folder to read (default: the working folder) |

## Repo hygiene

- Never commit `.env` files, real keys or tokens, or `__pycache__` (see `.gitignore`).
- No absolute personal paths (home directories, `/tmp`) in docs, scripts or tests.
- Golden files live in folders named `expected`; they change only with `UPDATE_GOLDEN=1`, and the commit message says so.

## Releasing

Nobody edits a version or writes release notes by hand. `.github/workflows/release.yml` does it with `tools/release.py`:

1. Every merge into `dev` opens or updates one pull request by localazy-bot, "🚀 release: X.Y.Z". It raises `VERSION`, every manifest and the tags that `README.md` pins, and writes the `CHANGELOG.md` section from the titles of the merged pull requests.
2. A maintainer merges it. **That merge is the approval**: the workflow tests that commit again and drafts the GitHub Release with the notes and the Codex ZIP, moves `main`, `stable`, the tag `vX.Y.Z` and `dev` in one push (all of them or none), and publishes the draft. A pull request that was merged before the bot had taken in the newest change publishes nothing: the bot opens the next one.

| Branch | Holds | Who writes it |
|---|---|---|
| `dev` | the work; pull requests go here | pull requests, squash-merged |
| `main` | one commit per release, the same files as `dev` at that release | the release workflow only |
| `stable` | one commit per release with the install tree (`tools/ship.json`): no `tests/`, `tools/` or `shared/`. Every install command names it or its tag | the release workflow only |

From 1.2.0 on, each release commit on `main` and `stable` is authored by localazy-bot, as in the other Localazy repositories. GitHub makes and signs it when the workflow asks for it, and nothing is published unless GitHub calls it verified. The bot cannot move these branches: only the deploy key in the environment `release` can, and only workflows on `dev` can use that environment.

- **A line of the notes is wrong**: edit the title of that merged pull request, then run the `release` workflow again (Actions, **release**, **Run workflow**, branch `dev`; the button is there once `main` has the workflow, so from the first release made this way).
- **Another version number**: run the workflow with the version you want. The next merge into `dev` goes back to the number from the titles, so do it right before you merge.
- **A run failed**: fix the cause and run the workflow again. It reads what is already published and does the rest. To give up on an approved release that is not out yet, revert its pull request (the **Revert** button) and merge that: the next release takes in everything.
- **A check of the flow without a release**: run the workflow with **rehearse**. GitHub makes and signs the commits of a release, on no branch, and nothing is published. It also runs by itself when the flow changed.
- **On your machine**: `python3 tools/release.py prepare` shows the next version and its notes and pushes nothing (it needs `GITHUB_REPOSITORY` and the GitHub CLI).

Claude Code users receive an update only when `version` changes. Marketplace entries carry no `version` of their own (the plugin manifest wins, and a second copy would drift). Keep each `SKILL.md` frontmatter to the standard keys (`name`, `description`, optional `license`, `compatibility`, `metadata`, `allowed-tools`) and valid strict YAML. The title of a pull request that renames or removes a skill says so and carries a `!`, because it breaks what people installed.
