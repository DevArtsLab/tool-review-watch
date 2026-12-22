#!/usr/bin/env bash
# Activate the review-fix pre-push gate in a clone: install-review-gate.sh [repo-path]
set -euo pipefail

repo="${1:-.}"
hook_src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/githooks"

cd "$repo"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || {
  echo "install-review-gate: $repo is not a git work tree" >&2
  exit 1
}

existing=$(git config core.hooksPath || true)
if [ -n "$existing" ] && [ "$existing" != "$hook_src" ]; then
  echo "install-review-gate: core.hooksPath already set to $existing; leaving it unchanged" >&2
  exit 1
fi

git config core.hooksPath "$hook_src"
echo "review gate active: pre-push hook resolves from $hook_src"
