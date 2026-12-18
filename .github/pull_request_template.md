<!-- Base branch: dev. main holds only published releases; a pull request against it is moved to dev by a bot within the hour.
     The title becomes a line of the release notes, for example: feat(i18n-start): report the languages each environment ships -->

## What changes

<!-- One or two sentences: the skill or tool, and the behaviour before and after. -->

## Checks

- [ ] `python3 tools/check.py` passes.
- [ ] A changed script output comes with its goldens, rewritten with `UPDATE_GOLDEN=1` and named here.
- [ ] A new or changed description still follows the formula in CONTRIBUTING.md, and the routing prompts were checked.
- [ ] No key, token, private file content or machine path is added.

Contributions are accepted under the MIT license of this repository (see CONTRIBUTING.md).
