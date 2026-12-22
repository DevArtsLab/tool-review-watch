# tool-review-watch

Local watcher that closes the loop on PR review comments. It polls every
open PR in the org; when unresolved review threads it has not handled exist,
it hands the fix to a local `devin acp` session rooted
at that repo's checkout. Local Devin checks out the PR's head branch, fixes,
and pushes back to the same branch; reviewers then re-review. All code
changes stay local.

## Layout

- `src/devin_acp/` — minimal ACP client library for a local `devin acp`
  subprocess (one bridge per repo cwd, permission requests auto-allowed)
- `src/review_watch/` — poller, GitHub GraphQL reads via `gh`, dedupe state
- `data/` — runtime state and logs (gitignored)

## Requirements

- `gh` CLI authenticated for the org
- `devin` CLI on PATH
- Python 3.11+ via `uv`

## Run

```bash
uv sync
uv run python -m review_watch
```

Or run as a launchd agent: add a `launchd/review-watch.plist` template under the workspace scripts repo and run its bootstrap, which renders `~/Library/LaunchAgents/com.<lab>.review-watch.plist`.

## Configuration

Settings resolve in order: environment variable, then the workspace config store. The store is found by walking up from the repo to `.workspace.json`, then reading `config/projects/tool-review-watch/config/review-watch.env` (a `KEY=VALUE` file). Override the path with `REVIEW_WATCH_CONFIG`. Falls back to the defaults below.

| Env var                        | Default                | Purpose                                                                                                     |
| ------------------------------ | ---------------------- | ----------------------------------------------------------------------------------------------------------- |
| `REVIEW_WATCH_ORG`             | required               | Org to scan for open PRs                                                                                    |
| `REVIEW_WATCH_REPOS_ROOT`      | repo's parent dir      | Where local checkouts live                                                                                  |
| `REVIEW_WATCH_POLL_SECONDS`    | `30`                   | Poll interval                                                                                               |
| `REVIEW_WATCH_AUTO_CLONE`      | `1`                    | Clone missing repos into the root                                                                           |
| `REVIEW_WATCH_LOG`             | `INFO`                 | Log level                                                                                                   |
| `REVIEW_WATCH_TRUSTED_AUTHORS` | `devin-ai-integration` | Comma-separated logins allowed to trigger dispatches, in addition to org members, owners, and collaborators |
| `REVIEW_WATCH_PERMISSION_MODE` | `auto`                 | Bridge permission answering: `auto` allows, `readonly` rejects                                              |
| `REVIEW_WATCH_LEGACY_MODE`     | unset                  | Mode to attribute pre-mode dedupe records to; unset keeps them unused                                       |

A repo without a local checkout is cloned into the root automatically
(disable with `REVIEW_WATCH_AUTO_CLONE=0`). Dispatched reviews are deduped
in `data/state.json`; each bridge's Devin session id is cached there too.

## Review-fix push gate

`review-fix` is the pre-push gate for feature branches. Run it before pushing;
it merges the latest default branch into the feature branch (clean trees only),
reviews the full diff with the local Devin review agent, fixes findings with a
second session that loads the repo's rules and skills, re-reviews until clean
(three-round cap), and writes an attestation the pre-push hook verifies.

```bash
uv run review-fix                 # in any feature-branch checkout
uv run review-fix --dry-run       # inspect without starting sessions
```

The attestation lives in `.git/review-fix/` (never committed), binds the exact
commit and default-branch commit, and expires the moment either moves. Activate
the hook once per clone:

```bash
scripts/install-review-gate.sh /path/to/repo
```

The hook blocks feature-branch pushes without a fresh clean attestation;
`git push --no-verify` remains the emergency escape. Uncommitted work is never
merged or committed by the gate: with a dirty tree the default-branch merge is
skipped, the working-tree diff joins the review, and the attestation is marked
not valid for push until everything is committed and the branch is up to date.

## Verify

`make check` runs ruff and pytest.
