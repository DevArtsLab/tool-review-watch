"""Poll loop: find unhandled bot reviews on open PRs, dispatch to local Devin."""

import logging
import subprocess
from pathlib import Path

from devin_acp import AcpBridge, AcpError

from . import gh
from .state import State

log = logging.getLogger("review-watch")


def _unhandled_review(pr: dict, bot: str, state: State, pr_key: str) -> dict | None:
    """Newest non-approved bot review with unresolved threads, not yet dispatched."""
    bot_name = bot.removesuffix("[bot]")
    reviews = [
        r
        for r in pr["reviews"]["nodes"]
        if r["author"]["login"].removesuffix("[bot]") == bot_name
        and r["state"] != "APPROVED"
    ]
    if not reviews:
        return None
    latest = reviews[-1]
    if state.handled(pr_key, latest["databaseId"]):
        return None
    unresolved = [t for t in pr["reviewThreads"]["nodes"] if not t["isResolved"]]
    if not unresolved:
        return None
    return {"review": latest, "threads": unresolved}


def _clone_path(repo: str, repos_root: Path, auto_clone: bool) -> Path | None:
    path = repos_root / repo.split("/", 1)[1]
    if path.is_dir():
        return path
    if not auto_clone:
        return None
    log.info("cloning %s -> %s", repo, path)
    try:
        gh.clone_repo(repo, str(path))
    except subprocess.CalledProcessError as e:
        log.error("clone failed for %s: %s", repo, e)
        return None
    return path


def _instruction(repo: str, number: int, branch: str, review_id: int, threads: list) -> str:
    comments = []
    for t in threads:
        for c in t["comments"]["nodes"]:
            body = c["body"].split("-->", 1)[-1].strip()[:300]
            if body:
                comments.append(f"- {body}")
    listing = "\n".join(comments[:15])
    return (
        f"Resolve every unresolved review comment from devin-ai-integration on "
        f"pull request #{number} in {repo} (review {review_id}). "
        f"Check out head branch {branch}, apply the fixes, run the repo's checks, "
        f"commit and push to {branch}. Do not open a new pull request.\n\n"
        f"Unresolved comments:\n{listing}"
    )


class Watcher:
    def __init__(
        self,
        org: str,
        repos_root: Path,
        state: State,
        bot: str,
        auto_clone: bool = True,
        dry_run: bool = False,
    ):
        self.org = org
        self.repos_root = repos_root
        self.state = state
        self.bot = bot
        self.auto_clone = auto_clone
        self.dry_run = dry_run
        self._bridges: dict[str, AcpBridge] = {}

    def _bridge(self, cwd: Path) -> AcpBridge:
        key = str(cwd)
        bridge = self._bridges.get(key)
        if bridge and bridge.alive:
            return bridge
        bridge = AcpBridge(key)
        cached = self.state.session_id(key)
        try:
            if cached:
                bridge.load_session(cached)
            else:
                bridge.new_session()
        except AcpError:
            bridge.new_session()
        self.state.set_session_id(key, bridge.session_id)
        self._bridges[key] = bridge
        return bridge

    def poll_once(self) -> int:
        dispatched = 0
        for pr in gh.open_prs(self.org):
            repo = pr["repository"]["nameWithOwner"]
            key = f"{repo}#{pr['number']}"
            try:
                detail = gh.pr_review_state(repo, pr["number"])
            except Exception as e:
                log.warning("review state failed for %s: %s", key, e)
                continue
            hit = _unhandled_review(detail, self.bot, self.state, key)
            if not hit:
                continue
            review_id = hit["review"]["databaseId"]
            cwd = _clone_path(repo, self.repos_root, self.auto_clone)
            if not cwd:
                log.warning("no local checkout for %s, skipping %s", repo, key)
                continue
            instruction = _instruction(
                repo, pr["number"], detail["headRefName"], review_id, hit["threads"]
            )
            if self.dry_run:
                log.info(
                    "dry-run %s (review %s, %d threads)", key, review_id, len(hit["threads"])
                )
                continue
            log.info("dispatching %s (review %s, %d threads)", key, review_id, len(hit["threads"]))
            try:
                reply = self._bridge(cwd).prompt(instruction)
                log.info("%s reply: %.200s", key, reply)
            except AcpError as e:
                log.error("%s dispatch failed: %s", key, e)
                continue
            self.state.mark(key, review_id)
            dispatched += 1
        return dispatched

    def close(self) -> None:
        for bridge in self._bridges.values():
            bridge.close()
