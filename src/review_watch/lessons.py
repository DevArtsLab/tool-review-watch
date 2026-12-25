"""Serialized review-lessons publication in a dedicated agent-skills clone."""

import logging
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .reviewfix import read_attestation, run_gate

log = logging.getLogger("review-watch.lessons")

LESSONS_DIR = "skills/devartslab-review-lessons/lessons"
DEFAULT_BRANCH = "devin/review-lessons"
RETRY_SECONDS = 900


class PublishError(RuntimeError):
    pass


def _run(
    cwd: Path, *args: str, timeout: int = 30, check: bool = True
) -> subprocess.CompletedProcess:
    r = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if check and r.returncode != 0:
        raise PublishError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r


def _out(cwd: Path, *args: str, timeout: int = 30) -> str:
    return _run(cwd, *args, timeout=timeout).stdout.strip()


def _zout(cwd: Path, *args: str) -> list[str]:
    return [p for p in _run(cwd, *args).stdout.split("\0") if p]


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _stamp(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


def _parse_stamp(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _merge_tree(cwd: Path, ours: str, theirs: str) -> str:
    r = _run(cwd, "merge-tree", "--write-tree", ours, theirs, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return ""
    return r.stdout.splitlines()[0].strip()


def branch_adds_nothing(cwd: Path, tip: str, main_tip: str) -> bool:
    """True when merging tip into main cannot change main's tree."""
    if tip == main_tip:
        return True
    if _run(cwd, "merge-base", "--is-ancestor", tip, main_tip, check=False).returncode == 0:
        return True
    tip_tree = _out(cwd, "rev-parse", f"{tip}^{{tree}}")
    main_tree = _out(cwd, "rev-parse", f"{main_tip}^{{tree}}")
    if tip_tree == main_tree:
        return True
    merged = _merge_tree(cwd, tip, main_tip)
    return bool(merged and merged == main_tree)


class LessonsPublisher:
    """Owns the machine-managed lessons clone; user checkouts are never used."""

    def __init__(
        self,
        source_repo: Path,
        data_dir: Path,
        state,
        branch: str = DEFAULT_BRANCH,
        model: str | None = None,
        retry_seconds: int = RETRY_SECONDS,
        gate=run_gate,
        repo_slug: str | None = None,
    ):
        self.source_repo = source_repo
        self.data_dir = data_dir
        self.clone = data_dir / "agent-skills-lessons"
        self.state = state
        self.branch = branch
        self.model = model
        self.retry_seconds = retry_seconds
        self.gate = gate
        self.repo_slug = repo_slug

    def workspace(self) -> Path:
        self.prepare()
        return self.clone

    def ensure_clone(self) -> None:
        if self.clone.exists():
            if not (self.clone / ".git").exists():
                raise PublishError(f"lessons clone path exists but is not a git repo: {self.clone}")
            return
        source_ok = (self.source_repo / ".git").exists()
        url = ""
        if source_ok:
            url = _run(
                self.source_repo, "remote", "get-url", "origin", check=False
            ).stdout.strip()
        self.clone.parent.mkdir(parents=True, exist_ok=True)
        if url:
            cmd = ["git", "clone", url, str(self.clone)]
        elif self.repo_slug:
            cmd = ["gh", "repo", "clone", self.repo_slug, str(self.clone)]
        else:
            raise PublishError(f"{self.source_repo} has no origin remote")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise PublishError(f"lessons clone failed: {r.stderr.strip()}")
        if not source_ok:
            return
        for key in ("user.name", "user.email"):
            value = _run(self.source_repo, "config", key, check=False).stdout.strip()
            if value:
                _run(self.clone, "config", key, value)

    def _default_ref_tip(self) -> tuple[str, str]:
        head = _run(
            self.clone,
            "symbolic-ref",
            "--quiet",
            "--short",
            "refs/remotes/origin/HEAD",
            check=False,
        ).stdout.strip()
        candidates = []
        if head.startswith("origin/"):
            candidates.append(head)
        candidates += ["origin/main", "origin/master"]
        for ref in candidates:
            exists = _run(
                self.clone, "rev-parse", "--verify", f"{ref}^{{commit}}", check=False
            )
            if exists.returncode == 0:
                return ref, _out(self.clone, "rev-parse", f"{ref}^{{commit}}")
        raise PublishError("lessons clone has no origin main/master branch")

    def _local_branch(self) -> str:
        return _run(
            self.clone, "rev-parse", "--verify", f"refs/heads/{self.branch}", check=False
        ).stdout.strip()

    def _remote_branch(self) -> str:
        return _run(
            self.clone,
            "rev-parse",
            "--verify",
            f"refs/remotes/origin/{self.branch}",
            check=False,
        ).stdout.strip()

    def _current_branch(self) -> str:
        return _run(
            self.clone, "symbolic-ref", "--quiet", "--short", "HEAD", check=False
        ).stdout.strip()

    def changed_paths(self) -> list[str]:
        paths = set()
        for args in (
            ("diff", "--cached", "--name-only", "-z", "HEAD"),
            ("diff", "--name-only", "-z", "HEAD"),
            ("ls-files", "--others", "--exclude-standard", "-z"),
        ):
            paths.update(_zout(self.clone, *args))
        return sorted(paths)

    def _validate_paths(self, paths: list[str]) -> None:
        bad = [p for p in paths if p.startswith("/") or ".." in Path(p).parts]
        if bad:
            raise PublishError("harvest produced unsafe paths: " + ", ".join(sorted(bad)[:10]))

    def _discard_paths(self, paths: list[str]) -> None:
        if not paths:
            return
        _run(self.clone, "restore", "--staged", "--worktree", "--", *paths, check=False)
        _run(self.clone, "clean", "-fd", "--", *paths, check=False)

    def prepare(self) -> None:
        self.ensure_clone()
        _run(self.clone, "fetch", "--prune", "origin", timeout=120)
        default_ref, default_tip = self._default_ref_tip()
        local = self._local_branch()
        remote = self._remote_branch()
        dirty = bool(self.changed_paths())
        current = self._current_branch()

        ineffective = branch_adds_nothing(self.clone, local, default_tip) if local else False
        if local and not remote and not dirty and ineffective:
            if current == self.branch:
                _run(self.clone, "checkout", "--detach", default_tip)
            _run(self.clone, "branch", "-D", self.branch)
            local = ""

        if not local:
            if remote:
                _run(
                    self.clone,
                    "checkout",
                    "-b",
                    self.branch,
                    f"refs/remotes/origin/{self.branch}",
                )
            elif current != self.branch:
                _run(self.clone, "checkout", "-b", self.branch, default_ref)
            else:
                _run(self.clone, "checkout", "-b", self.branch)
        elif current != self.branch:
            _run(self.clone, "checkout", self.branch)

        local = self._local_branch()
        remote = self._remote_branch()
        if local and remote and _run(
            self.clone, "merge-base", "--is-ancestor", local, remote, check=False
        ).returncode == 0 and local != remote:
            _run(self.clone, "merge", "--ff-only", f"refs/remotes/origin/{self.branch}")

    def commit_changes(self, subject: str) -> bool:
        prefix = f"{LESSONS_DIR}/"
        paths = self.changed_paths()
        if not paths:
            return False
        self._validate_paths(paths)
        stray = [p for p in paths if not p.startswith(prefix)]
        if stray:
            log.warning(
                "discarding out-of-scope harvest writes: %s",
                ", ".join(sorted(stray)[:10]),
            )
            self._discard_paths(stray)
        paths = [p for p in self.changed_paths() if p.startswith(prefix)]
        if not paths:
            return False
        _run(self.clone, "add", "--", *paths)
        if (
            _run(
                self.clone,
                "diff",
                "--cached",
                "--quiet",
                "HEAD",
                "--",
                *paths,
                check=False,
            ).returncode
            == 0
        ):
            return False
        _run(self.clone, "commit", "-m", subject, "--", *paths)
        return True

    def commit_harvest(self, repo: str, number: int) -> bool:
        return self.commit_changes(f"docs: harvest review lessons ({repo}#{number})")

    def _pending(self) -> bool:
        if self.changed_paths():
            return True
        local = self._local_branch()
        if not local:
            return False
        upstream = self._remote_branch()
        if upstream:
            return local != upstream
        _, default_tip = self._default_ref_tip()
        return not branch_adds_nothing(self.clone, local, default_tip)

    def _attestation_valid(self) -> bool:
        git_dir_s = _out(self.clone, "rev-parse", "--git-dir")
        git_dir = Path(git_dir_s)
        if not git_dir.is_absolute():
            git_dir = self.clone / git_dir
        att = read_attestation(git_dir)
        head = _out(self.clone, "rev-parse", "HEAD")
        _, default_tip = self._default_ref_tip()
        return bool(
            att
            and att.get("verdict") == "clean"
            and att.get("valid_for_push")
            and att.get("head") == head
            and att.get("base") == default_tip
        )

    def _publish_pending(self) -> bool | None:
        if not self._pending():
            return None
        self.prepare()
        if not self._pending():
            return None
        if self.changed_paths():
            self.commit_changes("docs: harvest review lessons")
        local = self._local_branch()
        upstream = self._remote_branch()
        if local == upstream:
            return False
        _, default_tip = self._default_ref_tip()
        if branch_adds_nothing(self.clone, local, default_tip):
            log.info("lessons branch %s adds nothing beyond main; not pushing", self.branch)
            return False
        result = self.gate(self.clone, model=self.model)
        if result != 0:
            raise PublishError(f"review-fix failed with exit code {result}")
        if not self._attestation_valid():
            raise PublishError("review-fix did not produce a valid push attestation")
        r = _run(self.clone, "push", "-u", "origin", self.branch, timeout=120, check=False)
        if r.returncode != 0:
            raise PublishError(f"push failed: {r.stderr.strip()}")
        log.info("published lessons branch %s", self.branch)
        return True

    def publish_pending(self, force: bool = False) -> bool:
        if not self.clone.exists():
            return False
        now = _utcnow()
        publish_state = self.state.lessons_publish()
        next_attempt = _parse_stamp(str(publish_state.get("next_attempt") or ""))
        if not force and next_attempt and next_attempt > now:
            return False
        try:
            published = self._publish_pending()
        except Exception as e:
            retry = _stamp(now + timedelta(seconds=self.retry_seconds))
            self.state.set_lessons_publish(
                next_attempt=retry, last_error=str(e)[:500], last_attempt=_stamp(now)
            )
            log.warning("lessons publication failed: %s", e)
            return False
        if published is None:
            self.state.set_lessons_publish(next_attempt="", last_error="")
            return False
        fields = {
            "next_attempt": "",
            "last_error": "",
            "last_attempt": _stamp(now),
        }
        if published:
            fields["last_success"] = _stamp(now)
        self.state.set_lessons_publish(**fields)
        return published
