# Agent Guide

tool-review-watch - Polls org PRs for unresolved Devin Review comments and hands fixes to a local `devin acp` bridge per repo. Devin Cloud reviews only; code changes stay local.

## Verification

- `make check` runs ruff and pytest.
- Manual smoke: `REVIEW_WATCH_POLL_SECONDS=10 uv run python -m review_watch`, watch log lines.

## Non-obvious

- `src/devin_acp/` is the reusable bridge library (ported from session-voice `devin_bridge.py`): permission requests auto-answer with the first allow option, or the turn hangs silently.
- Dedupe state and cached Devin session ids live in `data/state.json` (gitignored).
- Launchd agent label: `com.devartslab.review-watch`; install via `scripts/install-agent.sh`.
