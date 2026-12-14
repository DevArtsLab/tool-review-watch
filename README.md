# tool-review-watch

Local watcher that closes the loop on Devin Review comments. It polls every
open PR in the org; when a non-approval review from `devin-ai-integration[bot]`
has unresolved threads it has not handled, it hands the fix to a local
`devin acp` session rooted at that repo's checkout. Local Devin checks out the
PR's head branch, fixes, and pushes back to the same branch; Devin Cloud then
re-reviews. Cloud reviews and comments only; all code changes stay local.

## Layout

- `src/devin_acp/` — minimal ACP client library for a local `devin acp`
  subprocess (one bridge per repo cwd, permission requests auto-allowed)
- `src/review_watch/` — poller, GitHub GraphQL reads via `gh`, dedupe state
- `data/` — runtime state and logs (gitignored)
- `scripts/` — launchd agent plist and installer

## Requirements

- `gh` CLI authenticated for the org
- `devin` CLI on PATH
- Python 3.11+ via `uv`

## Run

```bash
uv sync
uv run python -m review_watch
```

Or install as a launchd agent:

```bash
scripts/install-agent.sh
```

## Configuration

| Env var | Default | Purpose |
| --- | --- | --- |
| `REVIEW_WATCH_ORG` | `DevArtsLab` | Org to scan for open PRs |
| `REVIEW_WATCH_REPOS_ROOT` | repo's parent dir | Where local checkouts live |
| `REVIEW_WATCH_POLL_SECONDS` | `30` | Poll interval |
| `REVIEW_WATCH_BOT` | `devin-ai-integration[bot]` | Review author to react to |
| `REVIEW_WATCH_AUTO_CLONE` | `1` | Clone missing repos into the root |
| `REVIEW_WATCH_LOG` | `INFO` | Log level |

A repo without a local checkout is cloned into the root automatically
(disable with `REVIEW_WATCH_AUTO_CLONE=0`). Dispatched reviews are deduped
in `data/state.json`; each bridge's Devin session id is cached there too.

## Verify

`make check` runs ruff and pytest.
