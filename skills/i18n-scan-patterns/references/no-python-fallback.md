# If Python is unavailable

The helper scripts in `scripts/` need Python 3.9 or newer (standard library only, nothing to install with pip). This page says what to do when they cannot run. Canonical copy: `shared/no-python-fallback.md` in the skills repository; each skill carries a byte-identical copy.

## 1. Detect

Run these until one answers (stop at the first that prints a version):

```
python3 --version
python --version
py -3 --version
```

- The answer must be `Python 3.9` or higher. `Python 2.x`, or `3.8` and below, counts as unavailable: a script may fail with a `SyntaxError`.
- On Windows `python3` is often missing: use `py -3` or `python` in place of `python3` in every command this skill shows (for example `py -3 scripts/<name>.py --help`). Nothing else changes.
- Whatever works, use it for all the commands of the task. Do not install Python system-wide uninvited: offer the OS command (`brew install python`, `sudo apt install python3`, `winget install Python.Python.3.12`) and let the user decide.

## 2. Tell the user once

If no suitable Python was found, say so once, in two or three sentences: the helper scripts cannot run, the checks will be done by hand, and a manual check is slower and weaker than the script (it can miss things and gives no exit code to gate CI on). Then carry on. Do not repeat the warning at every step, and do not present a manual result as verified.

## 3. Do by hand, by kind of script

**Never skip the safety rules.** The skill's Hard rules, confirmations, dry-run and simulation defaults, the "show the command first" step, and the ban on printing keys all still apply, exactly as with the script. A missing script is never a reason to run something riskier.

- **Lint, scan, detect and check scripts** (they read files and report findings): read the relevant files yourself and apply the skill's own checklist (its Workflow, Facts that bite and references). State which files you looked at and which you could not check. Do not claim "no findings"; say "none found by hand in the files read".
- **Wrappers that redact keys** (they run the CLI or read config and mask `writeKey` and `readKey`): never run the raw CLI or `cat`, `grep`, `sed` or `git diff` on a config or keys file, because that prints keys. Ask the user to run the command themselves and paste back only the redacted lines (or only the error text, with any key-shaped string replaced by `<redacted>`), or to confirm the result in words. If the user pastes a key, do not repeat it.
- **REST helpers** (they call the Localazy API with a token): do not write a one-off script that takes the token on its command line. Give the user the exact `curl` equivalent with the token read from an environment variable the user names (for example `-H "Authorization: Bearer $LOCALAZY_TOKEN"`), so the value is never printed, logged or typed into the chat. Read-only `GET` is the default; any write is shown first and runs only after the user's explicit yes for that exact request. The user runs it and pastes the response body (not the headers).
- **Generators and converters** (they write a workflow, a catalog or a plan): produce the content in the reply as a diff or a block, show it, and write a file only after the user said yes. Keep the same defaults the script has (no keys inline, simulation first, no overwrite of an existing file).
- **Diff and plan scripts** (compare local files with a remote or earlier state): compare small samples by eye and say it was a sample; for anything larger ask the user to run the script on a machine with Python.

## 4. When to stop

If the task depends on the script's exact output (a CI gate, a bulk change, a count, a verdict code), say that a manual pass cannot replace it, give the user the command to run later (the script's `--help` shows the options), and stop short of any write.
