# tool-review-watch

Local watcher that closes the loop on PR review comments. It polls every
open PR in the org; when unresolved review threads it has not handled exist,
it creates or reuses a machine-managed detached worktree under `data/worktrees/`
and hands the fix to a local `devin acp` session rooted there. Local Devin fixes,
commits, and pushes the worktree HEAD to the PR branch; the watcher marks the
comments handled only after verifying the published remote tip. Merged-PR review
lessons are written in a dedicated `agent-skills` clone, committed on one rolling
branch, reviewed with `review-fix`, pushed, and left to the repository's PR
automation.

Each poll also runs a deterministic merge queue per repo. Open same-repo PRs
are ordered by branch containment (a PR whose head contains another PR's head
merges after it), then by PR number. Only the first candidate is advanced per
poll: when it is `BEHIND`, `CONFLICTING`, `DIRTY`, or carries a failing check
rollup, a `devin acp` session in the same detached worktree merges the default
branch, resolves conflicts, fixes failing checks, and pushes the PR branch.
Drafts, cross-repository PRs, `CHANGES_REQUESTED` reviews, and unresolved
threads are left to the review loop; mergeable PRs are left to the repo's
merge automation. Queue dispatches back off on failure, keyed to the remote
head so a new push retries immediately. Cancelled-only check rollups do not
trigger agents. If repository automation merges and deletes the PR branch
before verification, the merged state counts as publication success. A
free-model rate limit pauses all agent dispatches until the reported reset
instead of burning through the backlog or counting as a per-PR failure.

## Layout

- `src/devin_acp/` — minimal ACP client library for a local `devin acp`
  subprocess (one bridge per repo cwd, permission requests auto-allowed)
- `src/review_watch/` — poller, GitHub GraphQL reads via `gh`, dedupe state
- `data/` — runtime state, cached sessions, and machine worktrees (gitignored)

## Requirements

- `gh` CLI authenticated for the org
- `devin` CLI on PATH
- Python 3.11+ via `uv`

## Run

```bash
uv sync
uv run python -m review_watch
```

Or run as a launchd agent on macOS: install a user LaunchAgent plist that runs
`uv run python -m review_watch` with this checkout as the working directory.

## Configuration

Settings resolve in order: process environment, repo `.env.local`, then
optional `KEY=VALUE` env files discovered by walking up from the checkout to a
`.workspace.json` marker: a per-repo `review-watch.env` and a shared
`models.env`. `REVIEW_WATCH_CONFIG` replaces file discovery with an explicit
path. `REVIEW_WATCH_ORG` falls back to `github.org` in the workspace identity
manifest when one exists, the repos root to the workspace root, and everything
else to the defaults below.

| Env var                        | Default                | Purpose                                                                                                     |
| ------------------------------ | ---------------------- | ----------------------------------------------------------------------------------------------------------- |
| `REVIEW_WATCH_ORG`             | identity `github.org`  | Org to scan for open PRs                                                                                    |
| `REVIEW_WATCH_REPOS_ROOT`      | workspace root         | Where local checkouts live                                                                                  |
| `REVIEW_WATCH_POLL_SECONDS`    | `30`                   | Poll interval                                                                                               |
| `REVIEW_WATCH_AUTO_CLONE`      | `1`                    | Clone missing repos into the root                                                                           |
| `REVIEW_WATCH_LOG`             | `INFO`                 | Log level                                                                                                   |
| `REVIEW_WATCH_TRUSTED_AUTHORS` | `devin-ai-integration` | Comma-separated logins allowed to trigger dispatches, in addition to org members, owners, and collaborators |
| `REVIEW_WATCH_PERMISSION_MODE` | `auto`                 | Bridge permission answering: `auto` allows, `readonly` rejects                                              |
| `REVIEW_WATCH_LEGACY_MODE`     | unset                  | Mode to attribute pre-mode dedupe records to; unset keeps them unused                                       |
| `REVIEW_WATCH_MODEL`           | `DEVIN_MODEL`          | Requested watcher model; every bridge fails closed unless the resolved alias is Free tier                   |
| `DEVIN_MODEL`                  | Devin CLI config       | Shared model selected by the shared `models.env` store                                                      |
| `REVIEW_WATCH_SYNC_LOCAL`      | `1`                    | `0` disables local sync: default-branch fast-forward and merging it into idle feature branches              |
| `REVIEW_WATCH_SYNC_EVERY`      | `12`                   | Polls between local sync sweeps                                                                             |
| `REVIEW_WATCH_MAX_BRIDGES`     | `4`                    | Maximum cached `devin acp` subprocesses; least-recently-used idle bridges close beyond this cap             |
| `REVIEW_WATCH_HARVEST`         | `1`                    | Harvest generalizable review lessons from merged PRs                                                        |
| `REVIEW_WATCH_LESSONS_REPO`    | `agent-skills`         | Repository whose lessons tree receives harvest output                                                       |
| `REVIEW_WATCH_PUBLISH_LESSONS` | `1`                    | Commit, review, and push harvested lessons on the rolling branch                                            |
| `REVIEW_WATCH_LESSONS_BRANCH`  | `devin/review-lessons` | Rolling lessons publication branch                                                                          |

A repo without a local checkout is cloned into the root automatically
(disable with `REVIEW_WATCH_AUTO_CLONE=0`). Per-repo checkout policy in
`registry/orgs/<org>/registry.json` overrides this: `checkout: "none"` is
never cloned, `checkout: "external"` resolves or clones at the entry's
`repo` path under the projects dir (`"projects_root"` in the store
`config/workspace.json`, else the workspace's parent). Dispatched
reviews are deduped in `data/state.json`; each bridge's Devin session id is
cached there too.

## Lessons publication

Harvest agents write only under `skills/devartslab-review-lessons/lessons/` in
`data/agent-skills-lessons`, a machine-managed clone separate from the user's
checkout. The publisher serializes those writes on `devin/review-lessons`,
validates their path scope, commits each harvest batch, runs `review-fix`,
and pushes only an attested head. Failed publication retries after fifteen
minutes; failed or invalid harvest dispatches back off instead of retrying
every poll, and invalid output closes the cached harvest session so retries do
not inherit false completion claims. Existing PR automation creates, approves,
merges, and sweeps the PR.
When a squash merge removes the remote rolling branch, the publisher recreates
its local branch from current main only after verifying the old branch adds no
effective content.

Local sync also sweeps `devin/` branches whose merge into current main cannot
change main's tree. Branches with unique effective content are kept and synced.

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

`--model` selects the model for the review and fix sessions (env:
`REVIEW_FIX_MODEL`, then shared `DEVIN_MODEL`). All selected models are
validated against the account's free tier before a session starts.

`--merge-roles` (env: `REVIEW_FIX_MERGE_ROLES=1`) runs one session per round
that reviews then fixes its own findings; the next round's fresh session
re-verifies independently. Default keeps separate readonly reviewer and fixer
sessions per round.

Every spawned session writes one row to the shared ai-costs ledger
(`$AI_COSTS_DB`, default `~/Library/Application Support/<lab>/ai-costs.sqlite`,
contract in `foundation/reference/ai-cost-telemetry-contract.md`): features
`review-fix:review`, `review-fix:fix`, `review-fix:escalation`, and watcher
dispatches `watch:pr-fix`, `watch:merge-queue`, `watch:harvest`. Prompts carry
a compiled conventions brief (`review_watch/brief.py`) so sessions do not
re-read the rules and skill index themselves.

The attestation lives in `.git/review-fix/` (never committed), binds the exact
commit and default-branch commit, and expires the moment either moves.

Deployment is fleet-wide, never per repo: build the self-contained hook once
and place it in a shared hooks directory that every clone uses through
`core.hooksPath`:

```bash
uv run python scripts/build_hook.py > /path/to/shared-githooks/pre-push && chmod +x /path/to/shared-githooks/pre-push
```

The artifact embeds the scanner and carries no runtime dependency on this
checkout.

Before any agent session starts, `review-fix` scans the diff deterministically
for credential shapes, forbidden files, and local identifiers; a blocker stops
the run, and the deployed hook rescans every pushed ref as the final check.
Scan policy is machine-local, never committed to reviewed repos: central
patterns live in `~/.config/review-scan.json` (one machine file, identical for
the wrapper and the deployed hook), per-clone overrides in
`<clone>/.git/review-scan.json`. Identifier findings (absolute local paths and
`warn_patterns` matches) are push blockers by default; set `public: false` in
either file to demote them to warnings.

The hook blocks feature-branch pushes without a fresh clean attestation.
Uncommitted work is never merged or committed by the gate: with a dirty tree the default-branch merge is
skipped, the working-tree diff joins the review, and the attestation is marked
not valid for push until everything is committed and the branch is up to date.

## Verify

`make check` runs ruff and pytest.
