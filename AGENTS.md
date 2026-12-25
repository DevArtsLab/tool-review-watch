# Agent Guide

tool-review-watch - Polls org PRs for unresolved review comments and hands fixes to a local `devin acp` bridge per repo. Harvested review lessons publish through the rolling branch described in README.md.

## Verification

- `make check` runs ruff and pytest.
- Manual smoke: `REVIEW_WATCH_POLL_SECONDS=10 uv run python -m review_watch`, watch log lines.

## Non-obvious

- `src/devin_acp/` is the reusable bridge library, ported from session-voice `devin_bridge.py`; its module docstring carries the permission-answering contract.
- Dedupe state and cached Devin session ids live in `data/state.json` (gitignored).
- PR fix dispatches run in `data/worktrees/`; user checkouts are never switched, and comments mark only after remote-tip verification.
- Shared Devin model selection loads from `config/_shared/env/devin.env`; repositories select no model literals.
- Launchd template lives in the workspace scripts repo (`scripts/launchd/review-watch.plist`); bootstrap renders `com.<lab>.review-watch`.
