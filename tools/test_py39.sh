#!/usr/bin/env bash
# Optional, local only: run the gate under Python 3.9 (the declared floor) in Docker.
# The CI workflow (.github/workflows/test.yml) runs this script for Python 3.9, because the runner image no longer offers 3.9.
# Needs Docker and network access for the image pull. The non-slim image already has git, which the tests need.
# Usage: tools/test_py39.sh [python-image]     default image: python:3.9, pinned by digest below
#   tools/test_py39.sh python:3.15                    any other image (an argument overrides the pin)
#   PY39_DOCKER_ARGS="--cpus 4" tools/test_py39.sh    extra words for `docker run` (here: the CPU share of a hosted runner)
#   tools/test_py39.sh --stage DIR                    only prepare the repository the container gets, in DIR (new or empty);
#                                                     no Docker (the tests of this script use it)
# The container gets a standalone Git repository in a scratch folder, never the checkout itself: a clone of
# the checkout at its HEAD with its own .git folder (a linked worktree's .git is a file that names a folder of the host,
# which the container cannot see), an index rebuilt from the checkout's entries (the paths and Git modes that
# tools/build_release.py --check compares; self-contained also when the checkout uses a split index) and its working tree
# on top: every tracked file that exists and every untracked file that is not ignored. So
# local edits are tested, staged or not, and root-owned __pycache__ files never land in the working tree.
set -eu
set -o pipefail      # a failing producer in a pipeline fails the stage
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

stage() {   # stage DIR: the standalone repository described above
  local dest="$1" index
  git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1 || { echo "error: $ROOT is not a Git work tree" >&2; return 2; }
  git clone -q --no-hardlinks --no-checkout "$ROOT" "$dest"
  git -C "$dest" update-ref --no-deref HEAD "$(git -C "$ROOT" rev-parse HEAD)"
  # The index is rebuilt from the checkout's entries (paths, modes, blobs and stages), never copied: a split index points at a
  # shared index file that the clone does not have. The blobs of staged changes came with the clone.
  git -C "$dest" config core.splitIndex false
  rm -f "$dest/.git/index"
  git -C "$ROOT" ls-files -s -z | git -C "$dest" update-index -z --index-info \
    || { echo "error: the stage could not rebuild the index from $ROOT" >&2; return 1; }
  ( cd "$ROOT" && git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' f; do
      if [ -e "$f" ] || [ -L "$f" ]; then printf '%s\0' "$f"; fi
    done | tar --null -T - -cf - ) | tar -xpf - -C "$dest" \
    || { echo "error: the stage could not list or copy the working tree of $ROOT" >&2; return 1; }
}

if [ "${1:-}" = "--stage" ]; then
  [ $# -eq 2 ] || { echo "usage: tools/test_py39.sh --stage DIR" >&2; exit 2; }
  if [ -e "$2" ] && [ -n "$(ls -A "$2")" ]; then echo "error: $2 is not empty" >&2; exit 2; fi
  stage "$2"           # not under || : errexit stays on inside the function
  exit 0
fi
# The python:3.9 tag is no longer rebuilt (last pushed 2025-11-01), so the default is pinned to the digest of its multi-platform
# index (amd64 and arm64). This is the one place the digest lives; to move it, look it up and change this line:
#   docker buildx imagetools inspect python:3.9 --format '{{.Manifest.Digest}}'
IMAGE="${1:-python:3.9@sha256:da5aee29682d12a6649f51c8d6f15b87deb3e6c524b923c41d0cb3304d07c913}"
command -v docker >/dev/null 2>&1 || { echo "docker not found: this check is optional; CI runs it on Python 3.9" >&2; exit 2; }
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT
stage "$SCRATCH/w"
# shellcheck disable=SC2086  # the words of PY39_DOCKER_ARGS are split on purpose
docker run --rm ${PY39_DOCKER_ARGS:-} -e PYTHONDONTWRITEBYTECODE=1 -v "$SCRATCH/w:/w" -w /w "$IMAGE" bash -c '
  python3 --version
  command -v git >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq git >/dev/null; }
  git --version
  python3 tools/check.py --only tool-tests,checks,skills,standalone --verbose
'
