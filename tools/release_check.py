#!/usr/bin/env python3
"""Is this working tree ready to be released? (stdlib only; see the "Releasing" section of CONTRIBUTING.md.)

  python3 tools/release_check.py                 # the quick checks (a few seconds)
  python3 tools/release_check.py --tests         # plus python3 tools/check.py --only tool-tests,checks,skills
  python3 tools/release_check.py --version 0.3.0 # also require VERSION to be exactly this
  python3 tools/release_check.py --json

Checks (a failed check exits 1; a warning never does):
  version     VERSION is semver, every manifest carries it (tools/check_manifests.py), no marketplace entry has its own version
  changelog   CHANGELOG.md has a `## [X.Y.Z] - YYYY-MM-DD` section for VERSION, newer than no other version above it,
              and `## [Unreleased]` (if present) is empty; warns when the version's link at the bottom is missing, and when
              a link compares a tag (the tags sit on the install branch, which shares no history with main)
  validate    `python3 tools/lint_skillset.py`, `check_manifests.py`, `validate_skills.py` pass
  secrets     no key-shaped string (`<digits>-<64 hex>`, private key block, GitHub or API token shape) outside test fixtures;
              fixtures may hold obviously fake keys (a repeated 16-character block such as 0123456789abcdef, or one repeated character)
  git         only when a .git exists: clean working tree, tag v<VERSION> not yet taken. Without .git it says so and skips.
  tests       only with --tests: python3 tools/check.py --only tool-tests,checks,skills

Exit codes: 0 ready, 1 not ready, 2 usage error.
"""
import argparse
import json
import os
import re
import subprocess
import sys
sys.dont_write_bytecode = True

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
SEMVER = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")
KEY_SHAPE = re.compile(r"(?<![0-9A-Za-z])(?:o?[ae])?\d+-([0-9a-f]{64})(?![0-9A-Za-z])")
OTHER_SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key block"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "GitHub token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"), "API secret key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key id"),
)
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv"}


def is_fake_hex(h):
    # one repeated character, or a 16-character block repeated (0123456789abcdef, fedcba9876543210, ...)
    return len(set(h)) == 1 or h == h[:16] * (len(h) // 16)


def run(cmd, cwd=ROOT):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr)


class Result(object):
    def __init__(self):
        self.items = []   # (check, status, message)

    def ok(self, check, msg):
        self.items.append((check, "ok", msg))

    def fail(self, check, msg):
        self.items.append((check, "FAIL", msg))

    def warn(self, check, msg):
        self.items.append((check, "warn", msg))

    def skip(self, check, msg):
        self.items.append((check, "skip", msg))

    @property
    def failed(self):
        return any(s == "FAIL" for _c, s, _m in self.items)


def check_version(root, res, expect):
    path = os.path.join(root, "VERSION")
    try:
        version = open(path, encoding="utf-8").read().strip()
    except OSError:
        res.fail("version", "VERSION file missing")
        return None
    if not SEMVER.match(version):
        res.fail("version", "VERSION %r is not semver" % version)
        return None
    if expect and version != expect:
        res.fail("version", "VERSION is %s but --version %s was asked for (edit VERSION, then python3 tools/check_manifests.py --write)" % (version, expect))
        return version
    bad = []
    for rel in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".codex-plugin/plugin.json", "gemini-extension.json"):
        try:
            data = json.load(open(os.path.join(root, rel), encoding="utf-8"))
        except (OSError, ValueError):
            bad.append("%s unreadable" % rel)
            continue
        if data.get("version") != version:
            bad.append("%s has %r" % (rel, data.get("version")))
    for rel in (".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
        try:
            data = json.load(open(os.path.join(root, rel), encoding="utf-8"))
        except (OSError, ValueError):
            bad.append("%s unreadable" % rel)
            continue
        for p in data.get("plugins", []):
            if "version" in p:
                bad.append("%s entry %s carries its own version (the plugin manifest wins; a second copy drifts)" % (rel, p.get("name")))
    if bad:
        res.fail("version", "; ".join(bad) + " (run: python3 tools/check_manifests.py --write)")
    else:
        res.ok("version", "VERSION %s is in every manifest" % version)
    return version


def parse_changelog(text):
    """Return ([(version, date)], unreleased_body or None) in file order."""
    sections = []
    unreleased = None
    parts = re.split(r"^## ", text, flags=re.M)[1:]
    for part in parts:
        head, _, body = part.partition("\n")
        m = re.match(r"\[(\d+\.\d+\.\d+[^\]]*)\]\s*-\s*(\d{4}-\d\d-\d\d)\s*$", head.strip())
        if m:
            sections.append((m.group(1), m.group(2)))
        elif re.match(r"\[Unreleased\]", head.strip(), re.I):
            unreleased = re.sub(r"^\[[^\]]+\]:.*$", "", body, flags=re.M).strip()
    return sections, unreleased


def vkey(v):
    core = v.split("-")[0]
    return tuple(int(x) for x in core.split("."))


def check_changelog(root, res, version):
    path = os.path.join(root, "CHANGELOG.md")
    if not os.path.isfile(path):
        res.fail("changelog", "CHANGELOG.md missing")
        return
    text = open(path, encoding="utf-8").read()
    sections, unreleased = parse_changelog(text)
    if not version:
        res.skip("changelog", "no valid VERSION to look for")
        return
    versions = [v for v, _d in sections]
    if version not in versions:
        res.fail("changelog", "no `## [%s] - YYYY-MM-DD` section for VERSION %s" % (version, version))
        return
    newer = [v for v in versions if vkey(v) > vkey(version)]
    if newer:
        res.fail("changelog", "CHANGELOG lists a newer version (%s) than VERSION %s" % (newer[0], version))
        return
    if versions[0] != version:
        res.warn("changelog", "the %s section is not the first (newest) one" % version)
    if unreleased:
        res.fail("changelog", "`## [Unreleased]` still has entries: move them into the %s section" % version)
        return
    if "[%s]:" % version not in text:
        res.warn("changelog", "no compare link `[%s]: https://...` at the bottom (optional)" % version)
    if re.search(r"^\[[^\]]+\]:\s*\S+/compare/v?\d[^\s]*\.\.\.", text, re.M):
        res.warn("changelog", "a link at the bottom compares a release tag with another ref: the tags sit on the install branch, "
                              "which shares no history with main; link main's commits (/commits/main) instead")
    res.ok("changelog", "CHANGELOG.md has a dated section for %s" % version)


def check_validate(root, res):
    bad = []
    for name in ("lint_skillset.py", "check_manifests.py", "validate_skills.py"):
        rc, out = run([sys.executable, os.path.join(root, "tools", name)], cwd=root)
        if rc != 0:
            bad.append("%s: %s" % (name, (out.strip().splitlines() or ["failed"])[-1][:160]))
    if bad:
        res.fail("validate", "; ".join(bad))
    else:
        res.ok("validate", "lint_skillset, check_manifests, validate_skills pass")


def scan_secrets(root):
    """Yield (relpath, line, what, in_fixture). Never yields a value."""
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for f in sorted(fn):
            p = os.path.join(dp, f)
            try:
                if os.path.getsize(p) > 1024 * 1024:
                    continue
                data = open(p, "rb").read()
            except OSError:
                continue
            if b"\0" in data:
                continue
            text = data.decode("utf-8", "replace")
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            fixture = rel.startswith("tests/")
            for i, line in enumerate(text.splitlines(), 1):
                for m in KEY_SHAPE.finditer(line):
                    if not is_fake_hex(m.group(1)):
                        yield rel, i, "key-shaped string (length %d)" % len(m.group(0)), fixture
                for rx, what in OTHER_SECRETS:
                    if rx.search(line):
                        yield rel, i, what, fixture


def check_secrets(root, res):
    hits = list(scan_secrets(root))
    real = [h for h in hits if not h[3]]
    fixtures = [h for h in hits if h[3]]
    if real:
        res.fail("secrets", "%d secret-shaped value(s) outside test fixtures: %s" % (
            len(real), "; ".join("%s:%d %s" % (r, l, w) for r, l, w, _f in real[:5])))
    else:
        res.ok("secrets", "no secret-shaped value outside test fixtures (%d non-fake hit(s) inside fixtures)" % len(fixtures))
        if fixtures:
            res.warn("secrets", "fixtures hold non-obviously-fake key shapes: %s" % "; ".join("%s:%d" % (r, l) for r, l, _w, _f in fixtures[:3]))


def check_git(root, res, version):
    if not os.path.isdir(os.path.join(root, ".git")):
        res.skip("git", "no .git here (this checkout is not a repository yet); after the first commit this checks a clean tree and a free tag")
        return
    rc, out = run(["git", "status", "--porcelain"], cwd=root)
    if rc != 0:
        res.fail("git", "git status failed: %s" % out.strip()[:120])
        return
    problems = []
    if out.strip():
        problems.append("working tree has uncommitted changes (%d paths)" % len(out.strip().splitlines()))
    if version:
        for tag in ("v" + version,):
            rc2, out2 = run(["git", "tag", "-l", tag], cwd=root)
            if out2.strip():
                problems.append("tag %s already exists" % tag)
    if problems:
        res.fail("git", "; ".join(problems))
    else:
        res.ok("git", "clean tree, tag v%s is free" % version)


def check_tests(root, res):
    rc, out = run([sys.executable, os.path.join(root, "tools", "check.py"), "--only", "tool-tests,checks,skills", "--quiet"], cwd=root)
    last = [l for l in out.splitlines() if l.startswith("passed=")]
    if rc == 0:
        res.ok("tests", last[-1] if last else "tools/check.py passed")
    else:
        res.fail("tests", "tools/check.py failed: %s" % (" ".join(out.splitlines()[-3:])[:200]))


CHECKS = ("version", "changelog", "validate", "secrets", "git")


def run_checks(root, tests=False, expect=None, only=None):
    """Run the checks in the usual order. `only`: a set of names from CHECKS; when given, only those run (the tests use it).
    `changelog` and `git` both need the version, so it is still read, into a throwaway result, when they run without `version`."""
    res = Result()
    want = set(CHECKS) if only is None else set(only)
    version = None
    if "version" in want:
        version = check_version(root, res, expect)
    elif want & {"changelog", "git"}:
        version = check_version(root, Result(), expect)
    if "changelog" in want:
        check_changelog(root, res, version)
    if "validate" in want:
        check_validate(root, res)
    if "secrets" in want:
        check_secrets(root, res)
    if "git" in want:
        check_git(root, res, version)
    if tests:
        check_tests(root, res)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tests", action="store_true", help="also run tools/check.py --only tool-tests,checks,skills (slow)")
    ap.add_argument("--version", metavar="X.Y.Z", help="require VERSION to be exactly this")
    ap.add_argument("--root", default=ROOT, help="repo root (default: this repo)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.version and not SEMVER.match(a.version):
        ap.error("--version must be semver (X.Y.Z)")
    if not os.path.isdir(os.path.join(a.root, "skills")):
        print("error: no skills/ under %s" % a.root, file=sys.stderr)
        return 2
    res = run_checks(a.root, a.tests, a.version)
    if a.json:
        print(json.dumps([{"check": c, "status": s, "message": m} for c, s, m in res.items], indent=2))
    else:
        for c, s, m in res.items:
            print("%-5s %-10s %s" % (s, c, m))
        print("release_check: %s" % ("NOT ready" if res.failed else "ready (tag it: see CONTRIBUTING.md, Releasing)"))
    return 1 if res.failed else 0


if __name__ == "__main__":
    sys.exit(main())
