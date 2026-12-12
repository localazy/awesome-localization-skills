"""Give a test its fixture tree as a temp copy outside any git work tree, with the encoded names restored.

The root `.gitignore` keeps `.env`, `.env.*`, `localazy.keys.json` and `*.log` out of git, so a test fixture with such a
name would silently never reach a clone. Such a fixture is stored as `_fx_<name>` (or `_fx_<name>.fx` when the extension
itself is ignored, as for `*.log`); the lint rule `fixtures-tracked` in tools/lint_skillset.py reports a fixture name that
the root `.gitignore` matches. `materialize()` copies the tree and restores the names (`_fx_.env` gives `.env`,
`_fx_app.log.fx` gives `app.log`). The copy also lives outside the repository, so a script that looks for a `.git` root or
asks git about a file behaves the same in a checkout, a tarball and an installed copy.

Part of the test kit (tests/_kit), on sys.path in every test process: `import fixture_tree`.
"""
import sys
sys.dont_write_bytecode = True
import atexit
import os
import shutil
import tempfile

PREFIX = "_fx_"
SUFFIX = ".fx"


def restored_name(name):
    """`_fx_<name>` -> `<name>`, `_fx_<name>.fx` -> `<name>`; any other name is returned unchanged."""
    if not name.startswith(PREFIX):
        return name
    rest = name[len(PREFIX):]
    if rest.endswith(SUFFIX) and len(rest) > len(SUFFIX):
        rest = rest[:-len(SUFFIX)]
    if not rest:
        raise RuntimeError("cannot restore the fixture name %r: nothing is left after the prefix" % name)
    return rest


def _inside_git_work_tree(path):
    cur = os.path.realpath(path)
    while True:
        if os.path.lexists(os.path.join(cur, ".git")):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def materialize(fixtures_dir):
    """Copy a fixtures tree to a temp folder outside any git work tree, restore `_fx_<name>` entries to `<name>`
    and return the path of the copy. The copy is removed at interpreter exit."""
    tmp = tempfile.mkdtemp(prefix="fx-")
    atexit.register(shutil.rmtree, tmp, True)
    dst = os.path.join(tmp, os.path.basename(os.path.normpath(fixtures_dir)))
    shutil.copytree(fixtures_dir, dst)
    for dirpath, dirnames, filenames in os.walk(dst, topdown=False):
        for name in filenames + dirnames:
            if not name.startswith(PREFIX):
                continue
            target = os.path.join(dirpath, restored_name(name))
            if os.path.lexists(target):
                raise RuntimeError("fixture %s and its restored name %s both exist in %s"
                                   % (name, os.path.basename(target), os.path.relpath(dirpath, tmp)))
            os.rename(os.path.join(dirpath, name), target)
    if _inside_git_work_tree(tmp):
        raise RuntimeError("the temp folder is inside a git work tree: set TMPDIR elsewhere")
    return dst
