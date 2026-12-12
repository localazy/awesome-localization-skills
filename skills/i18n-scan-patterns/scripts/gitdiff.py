"""The lines a Git range adds, for `scan.py --diff` (stdlib only; imported by scan.py, not run).

File names come only from Git's path metadata (`diff --name-status -z`, `ls-files -z`), never from lines of the patch,
so a changed line that looks like a header (`+++ "b/..."`, `diff --git ...`) is content, nothing more. Each file section of
the patch (`diff --git` at its start) is matched, in order, with the name list; inside a section only the `@@` hunk headers
are read, and a hunk's own lines are skipped by its counts. Renames and copies count (with their new name), as do names
with spaces, tabs, quotes or non-ASCII characters. Every Git step must succeed, and any surprise in Git's output ends the
scan too: exit 2 with a fixed message; Git's or Python's own text only with --show-text. Diff drivers and textconv filters
are off, so the line numbers are those of the file itself.
"""
import sys
sys.dont_write_bytecode = True
import os
import re
import subprocess

class AllLines:
    """Every line of an untracked file is new."""
    def __contains__(self, item):
        return True


def git(args, step, show_text):
    """stdout (bytes) of one Git step; SystemExit with a fixed message when it cannot run or fails."""
    try:
        return subprocess.run(["git"] + args, capture_output=True, check=True).stdout
    except (subprocess.CalledProcessError, OSError) as exc:
        code = "exit %d" % exc.returncode if isinstance(exc, subprocess.CalledProcessError) else "git did not run"
        detail = ((getattr(exc, "stderr", b"") or b"").decode("utf-8", "replace").strip() or str(exc)) if show_text \
            else "rerun with --show-text for Git's message"
        raise SystemExit("error: git %s failed (%s); %s" % (step, code, detail))


HUNK_RX = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def git_added_lines(rng, paths, show_text=False):
    """{real path: set of added line numbers, or AllLines for an untracked file} of the range `rng`."""
    try:
        return added_lines(rng, paths, show_text)
    except SystemExit:
        raise
    except Exception as exc:                                  # Git's output did not have the expected shape
        raise SystemExit("error: git diff output could not be read; %s" % (
            "%s: %s" % (type(exc).__name__, exc) if show_text else "rerun with --show-text for the details"))


def added_lines(rng, paths, show_text):
    anchor = paths[0] if os.path.isdir(paths[0]) else os.path.dirname(os.path.abspath(paths[0])) or "."
    top = git(["-C", anchor, "rev-parse", "--show-toplevel"], "rev-parse", show_text).decode("utf-8", "surrogateescape").strip()
    diff = ["-C", top, "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames",
            "--find-copies", "--diff-filter=AMRC"]
    fields = git(diff + ["--name-status", "-z", rng, "--"], "diff", show_text).split(b"\0")
    names, i = [], 0
    while i < len(fields) and fields[i]:                      # status, path; R and C carry the old path first
        status = fields[i].decode("ascii")
        i += 2 if status[:1] in "RC" else 1
        names.append(fields[i].decode("utf-8", "surrogateescape"))
        i += 1
    added = {}
    if ".." not in rng:                      # working-tree diff: untracked files are new code too
        for rel in git(["-C", top, "ls-files", "-z", "--others", "--exclude-standard"], "ls-files", show_text).split(b"\0"):
            if rel:
                added[os.path.realpath(os.path.join(top, rel.decode("utf-8", "surrogateescape")))] = AllLines()
    lines = git(diff + ["--unified=0", rng, "--"], "diff", show_text).decode("utf-8", "surrogateescape").split("\n")
    section, j = -1, 0
    while j < len(lines):
        line = lines[j]
        j += 1
        if line.startswith("diff --git "):
            section += 1
        elif line.startswith("@@ "):
            m = HUNK_RX.match(line)
            old, start, new = int(m.group(1) or 1), int(m.group(2)), int(m.group(3) if m.group(3) is not None else 1)
            if new:
                added.setdefault(os.path.realpath(os.path.join(top, names[section])), set()).update(range(start, start + new))
            body = old + new                                  # the hunk's own lines are content: skip them by count
            while body and j < len(lines):
                body -= 0 if lines[j].startswith("\\") else 1   # "\ No newline at end of file" is not counted
                j += 1
    if section + 1 != len(names):
        raise ValueError("%d file sections for %d names" % (section + 1, len(names)))
    return added
