#!/usr/bin/env python3
"""Check the distribution manifests (Claude Code, Cursor, Codex, Gemini CLI) and portability of the skills.

Errors (exit 1): a manifest does not parse; versions differ from VERSION; a plugin or extension name is not
`i18n-skills` or a marketplace name not `awesome-localization-skills`; license missing or not MIT; LICENSE is not the
MIT text; description too long; a display name or Codex's interface.shortDescription over 30 characters, more than three
interface.defaultPrompt entries or one over 128 characters (Codex's limits); a skill directory is not covered by a manifest's skills path or lacks SKILL.md; a SKILL.md
frontmatter is not strict YAML or uses a key outside the Agent Skills standard.
Warnings (printed, exit 0): a skill calls a script in a sibling skill (`../<skill>/`), so it does not
work installed alone; a body names a Claude-specific tool.

The Claude Code marketplace lists the full plugin first. It may add optional bundles (source './', strict true, a `skills`
subset); when it does, every skill must be in at least one bundle and every listed skill must exist. Without a bundle the
full plugin is the only entry. Cursor, Codex and Gemini keep the single full plugin (bundle support there is untested).

Usage: check_manifests.py [--write] [--warnings-as-errors]
  --write   copy VERSION into every manifest first (the single source of truth is the VERSION file).
Exit codes: 0 clean, 1 findings, 2 usage error.
"""
import argparse
import json
import os
import re
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I leaves the script's folder off sys.path
import skillmd  # noqa: E402  (the one frontmatter parser)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "i18n-skills"                               # the plugin (and Gemini extension) every manifest names
MARKETPLACE = "awesome-localization-skills"        # the name of each marketplace file
MAX_MANIFEST_DESC = 1024  # Agent Skills limit for a description; manifests stay under it too
# Codex's listing limits (OpenAI's plugin submission reference): a display field at most 30 characters, at most
# three starter prompts of at most 128
MAX_DISPLAY, MAX_PROMPTS, MAX_PROMPT = 30, 3, 128
STANDARD_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
CLAUDE_TOOLS = re.compile(r"\b(AskUserQuestion|TodoWrite|NotebookEdit|ExitPlanMode|Task tool|Bash tool|Read tool|Edit tool|Write tool|Grep tool|Glob tool|WebFetch|WebSearch)\b")

# (path, how to read/write the version)
VERSION_FILES = [
    ".claude-plugin/plugin.json",
    ".cursor-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    "gemini-extension.json",
]
BUNDLE_MARKETPLACE = ".claude-plugin/marketplace.json"  # the only marketplace that lists bundles (tested in Claude Code only)
MARKETPLACES = [".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json", ".agents/plugins/marketplace.json"]

errors, warnings = [], []


def err(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def load(rel):
    path = os.path.join(ROOT, rel)
    if not os.path.isfile(path):
        err(f"{rel}: missing")
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as exc:
        err(f"{rel}: does not parse as JSON ({exc})")
        return None


def skill_dirs():
    base = os.path.join(ROOT, "skills")
    return sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))


def frontmatter(path):
    """(head without its last newline, whole text), or (None, whole text) without a closed frontmatter (tools/skillmd.py)."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    head, _closer, _body, error = skillmd.split(text)
    if error:
        return None, text
    return (head[:-1] if head.endswith("\n") else head), text


def check_frontmatter(skill):
    path = os.path.join(ROOT, "skills", skill, "SKILL.md")
    if not os.path.isfile(path):
        err(f"skills/{skill}: no SKILL.md")
        return
    fm, body = frontmatter(path)
    if fm is None:
        err(f"skills/{skill}/SKILL.md: no frontmatter")
        return
    try:
        import yaml  # optional; strict parse like gh skill and other YAML-based loaders
        try:
            data = yaml.safe_load(fm)
        except yaml.YAMLError as exc:
            err(f"skills/{skill}/SKILL.md: frontmatter is not valid YAML ({str(exc).splitlines()[0]}); "
                "quote the description or use a block scalar (`description: >-`); `gh skill install` rejects it")
            data = None
        keys = set(data) if isinstance(data, dict) else set()
    except ImportError:
        keys = set(skillmd.keys(fm))
        for line in fm.splitlines():
            m = skillmd.KEY_RX.match(line)
            if m:
                val = m.group(2)
                # stdlib heuristic for the usual break: an unquoted plain scalar holding ': ' or ' #'
                if val and val[0] not in "\"'>|[{" and (": " in val or " #" in val):
                    err(f"skills/{skill}/SKILL.md: frontmatter key `{m.group(1)}` is an unquoted YAML scalar containing "
                        "': ' or ' #' (strict YAML parsers, e.g. `gh skill install`, reject it); quote it or use `>-`")
    extra = keys - STANDARD_KEYS
    if extra:
        err(f"skills/{skill}/SKILL.md: non-standard frontmatter keys {sorted(extra)}")
    for m in re.finditer(r"\.\./([a-z0-9-]+)/(?:scripts|references)/", body):
        warn(f"skills/{skill}/SKILL.md: runs a script in sibling skill `{m.group(1)}` (../{m.group(1)}/scripts/...); "
             "fails when this skill is installed alone")
    for m in set(CLAUDE_TOOLS.findall(body)):
        warn(f"skills/{skill}/SKILL.md: names Claude-specific tool `{m}`")


def covered_skills(manifest_rel, data):
    """Skill directories reachable through the manifest's skills path (default skills/)."""
    paths = data.get("skills", "./skills/") if isinstance(data, dict) else "./skills/"
    if isinstance(paths, str):
        paths = [paths]
    out = set()
    for p in paths:
        full = os.path.normpath(os.path.join(ROOT, p))
        if not full.startswith(ROOT) or not os.path.isdir(full):
            err(f"{manifest_rel}: skills path {p!r} does not exist inside the repo")
            continue
        if os.path.isfile(os.path.join(full, "SKILL.md")):
            out.add(os.path.relpath(full, os.path.join(ROOT, "skills")))
        else:
            out.update(d for d in os.listdir(full) if os.path.isfile(os.path.join(full, d, "SKILL.md")))
    return out


def check_bundles(rel, plugins, all_skills):
    """The full plugin comes first and has no skills override; every other entry is a bundle: source './', strict true,
    a `skills` list of './skills/<name>' that exist; names unique; every skill is in at least one bundle (only when there is a
    bundle: a marketplace with the full plugin alone has none)."""
    if not plugins or plugins[0].get("name") != NAME:
        err(f"{rel}: the first plugin must be the full {NAME!r} plugin (the default)")
        return
    if "skills" in plugins[0]:
        err(f"{rel}: the full {NAME!r} plugin must not restrict its skills (no `skills` list)")
    if len(plugins) == 1:
        return
    pj = load(".claude-plugin/plugin.json")
    if isinstance(pj, dict) and "skills" in pj:
        err(".claude-plugin/plugin.json: must not declare `skills` while bundles exist (Claude Code reports "
            "'conflicting manifests' for every bundle; the default skills/ discovery covers the full plugin)")
    names = [p.get("name") for p in plugins]
    for n in sorted({x for x in names if names.count(x) > 1}):
        err(f"{rel}: plugin name {n!r} is listed twice")
    in_bundle = set()
    for p in plugins[1:]:
        n = p.get("name")
        if p.get("source") != "./":
            err(f"{rel}: bundle {n}: source must be './' (got {p.get('source')!r})")
        if p.get("strict") is not True:
            err(f"{rel}: bundle {n}: needs \"strict\": true (with false, Claude Code refuses to load it next to the root plugin.json)")
        listed = p.get("skills")
        if not isinstance(listed, list) or not listed:
            err(f"{rel}: bundle {n}: needs a non-empty `skills` list")
            continue
        for path in listed:
            name = path[len("./skills/"):] if isinstance(path, str) and path.startswith("./skills/") else None
            if name is None:
                err(f"{rel}: bundle {n}: skill path {path!r} must look like './skills/<name>'")
            elif name not in all_skills:
                err(f"{rel}: bundle {n}: unknown skill {name!r}")
            else:
                in_bundle.add(name)
        if len(set(listed)) != len(listed):
            err(f"{rel}: bundle {n}: a skill is listed twice")
    for s in sorted(all_skills - in_bundle):
        err(f"{rel}: skill {s} is in no bundle")


def display_errors(rel, data):
    """The display limits: displayName (top level or under interface) and interface.shortDescription at most MAX_DISPLAY
    characters; interface.defaultPrompt at most MAX_PROMPTS entries of at most MAX_PROMPT characters."""
    out = []
    iface = data.get("interface") if isinstance(data.get("interface"), dict) else {}
    for where, value in (("displayName", data.get("displayName")), ("interface.displayName", iface.get("displayName")),
                         ("interface.shortDescription", iface.get("shortDescription"))):
        if value is not None and (not isinstance(value, str) or len(value) > MAX_DISPLAY):
            out.append(f"{rel}: {where} must be at most {MAX_DISPLAY} characters "
                       f"({len(value) if isinstance(value, str) else type(value).__name__})")
    prompts = iface.get("defaultPrompt")
    if prompts is not None:
        if not isinstance(prompts, list) or len(prompts) > MAX_PROMPTS:
            out.append(f"{rel}: interface.defaultPrompt must be a list of at most {MAX_PROMPTS} prompts")
        for i, prompt in enumerate(prompts if isinstance(prompts, list) else []):
            if not isinstance(prompt, str) or len(prompt) > MAX_PROMPT:
                out.append(f"{rel}: interface.defaultPrompt {i + 1} must be at most {MAX_PROMPT} characters")
    return out


def read_version():
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as fh:
        return fh.read().strip()


def write_versions(version, root=None, dry_run=False):
    """Copy `version` into every VERSION_FILES manifest. Returns the list of files that differ (written unless dry_run).
    `--write` calls this."""
    root = root or ROOT
    changed = []
    for rel in VERSION_FILES:
        path = os.path.join(root, rel)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if data.get("version") != version:
            changed.append(rel)
            if not dry_run:
                data["version"] = version
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
                print(f"wrote version {version} to {rel}")
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="copy VERSION into every manifest first")
    ap.add_argument("--warnings-as-errors", action="store_true")
    args = ap.parse_args()

    try:
        with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as fh:
            version = fh.read().strip()
    except OSError:
        print("VERSION file missing", file=sys.stderr)
        return 2
    if not re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", version):
        err(f"VERSION: {version!r} is not semver")

    if args.write:
        write_versions(version)

    all_skills = set(skill_dirs())
    for rel in VERSION_FILES:
        data = load(rel)
        if data is None:
            continue
        if data.get("name") != NAME:
            err(f"{rel}: name is {data.get('name')!r}, expected {NAME!r}")
        if data.get("version") != version:
            err(f"{rel}: version {data.get('version')!r} differs from VERSION {version!r}")
        d = data.get("description", "")
        if not d or len(d) > MAX_MANIFEST_DESC:
            err(f"{rel}: description missing or longer than {MAX_MANIFEST_DESC} characters ({len(d)})")
        for e in display_errors(rel, data):
            err(e)
        if rel != "gemini-extension.json":
            if data.get("license") != "MIT":
                err(f"{rel}: license is {data.get('license')!r}, expected 'MIT'")
            covered = covered_skills(rel, data)
            for s in sorted(all_skills - covered):
                err(f"{rel}: skill {s} is not covered by the manifest's skills path")
        elif not os.path.isdir(os.path.join(ROOT, "skills")):
            err("gemini-extension.json: skills/ directory missing (Gemini loads skills/ from the extension root)")
        ctx = data.get("contextFileName")
        if ctx and not os.path.isfile(os.path.join(ROOT, ctx)):
            err(f"{rel}: contextFileName {ctx} does not exist")

    for rel in MARKETPLACES:
        data = load(rel)
        if data is None:
            continue
        if data.get("name") != MARKETPLACE:
            err(f"{rel}: marketplace name is {data.get('name')!r}, expected {MARKETPLACE!r}")
        plugins = data.get("plugins") or []
        if rel == BUNDLE_MARKETPLACE:
            check_bundles(rel, plugins, all_skills)
        elif [p.get("name") for p in plugins] != [NAME]:
            err(f"{rel}: expected exactly one plugin named {NAME!r} (bundles are only supported, and only tested, for Claude Code)")
        for p in plugins:
            if len(p.get("description", "")) > MAX_MANIFEST_DESC:
                err(f"{rel}: plugin description longer than {MAX_MANIFEST_DESC}")
            if "version" in p and p["version"] != version:
                err(f"{rel}: plugin version {p['version']!r} differs from VERSION")
            src = p.get("source")
            sp = src if isinstance(src, str) else (src or {}).get("path", "")
            if not sp or not os.path.isdir(os.path.normpath(os.path.join(ROOT, sp))):
                err(f"{rel}: plugin source {src!r} is not a directory in the repo")

    # license text and references
    try:
        with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as fh:
            lic = fh.read()
        if not lic.startswith("MIT License") or "Permission is hereby granted, free of charge" not in lic:
            err("LICENSE: is not the MIT license text")
        if not re.search(r"^Copyright \(c\) 20\d\d \S", lic, re.M):
            err("LICENSE: no copyright line")
    except OSError:
        err("LICENSE: missing")
    for rel in ("README.md", "CONTRIBUTING.md"):
        try:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                if "MIT" not in fh.read():
                    err(f"{rel}: does not mention the MIT license")
        except OSError:
            err(f"{rel}: missing")

    for s in sorted(all_skills):
        check_frontmatter(s)

    for w in warnings:
        print("WARN  " + w)
    for e in errors:
        print("ERROR " + e)
    print(f"check_manifests: {len(all_skills)} skills, version {version}, {len(errors)} errors, {len(warnings)} warnings")
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
