# Agent Guide

tool-review-watch - Polls org PRs for unresolved review comments (any author) and hands fixes to a local `devin acp` bridge per repo. Code changes stay local.

## Verification

- `make check` runs ruff and pytest.
- Manual smoke: `REVIEW_WATCH_POLL_SECONDS=10 uv run python -m review_watch`, watch log lines.

## Non-obvious

- `src/devin_acp/` is the reusable bridge library (ported from session-voice `devin_bridge.py`): permission requests auto-answer with the first allow option, or the turn hangs silently.
- Dedupe state and cached Devin session ids live in `data/state.json` (gitignored).
- Launchd template lives in the workspace scripts repo (`scripts/launchd/review-watch.plist`); bootstrap renders `com.<lab>.review-watch`.
