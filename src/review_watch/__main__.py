"""CLI execution entrypoint."""

import json
import logging
import os
import sys
import time
from pathlib import Path

from devin_acp import AcpBridge

from .reviewfix import refresh_hook_artifact
from .state import State
from .watcher import Watcher

REPO_ROOT = Path(__file__).resolve().parents[2]
SLUG = "tool-review-watch"


def _workspace_root() -> Path | None:
    # REPO_ROOT covers repo-venv runs; cwd covers installs outside the workspace.
    if p := os.getenv("REVIEW_WATCH_WORKSPACE"):
        return Path(p).expanduser().resolve()
    for base in (REPO_ROOT, Path.cwd()):
        for parent in [base, *base.parents]:
            if (parent / ".workspace.json").exists():
                return parent
    return None


def _data_dir() -> Path:
    # Installed package dirs are disposable; dedupe state must outlive reinstalls.
    if p := os.getenv("REVIEW_WATCH_DATA_DIR"):
        return Path(p).expanduser().resolve()
    if (REPO_ROOT / "pyproject.toml").exists():
        return REPO_ROOT / "data"
    base = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "review-watch"


def _config_paths() -> list[Path]:
    if p := os.getenv("REVIEW_WATCH_CONFIG"):
        return [Path(os.path.expanduser(p))]
    paths = []
    local = REPO_ROOT / ".env.local"
    if local.exists():
        paths.append(local)
    if ws := _workspace_root():
        store = ws / "config" / "projects" / SLUG / "config"
        paths.append(store / "review-watch.env")
        paths.append(ws / "config" / "_shared" / "env" / "models.env")
    xdg = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
    paths.append(xdg / "review-watch" / "review-watch.env")
    return paths


def _load_config() -> None:
    for path in _config_paths():
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _manifest_org(path: Path) -> str:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    github = data.get("github")
    if not isinstance(github, dict):
        return ""
    org = github.get("org", "")
    return org if isinstance(org, str) else ""


def _identity_org() -> str:
    ws = _workspace_root()
    if ws is None:
        return ""
    lab_name = ""
    try:
        lines = (ws / "scripts" / "lab.conf").read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        key, _, val = line.partition("=")
        if key.strip() == "LAB_NAME":
            lab_name = val.strip().strip("\"'")
    dirs = [ws / "config" / "identity", ws / "registry" / "identity"]
    for d in dirs:
        if lab_name and (d / f"{lab_name}.json").is_file():
            org = _manifest_org(d / f"{lab_name}.json")
            if org:
                return org
    if not lab_name:
        for d in dirs:
            candidates = [p for p in d.glob("*.json") if p.name != "identity.schema.json"]
            if len(candidates) == 1:
                org = _manifest_org(candidates[0])
                if org:
                    return org
    return ""


def main() -> int:
    _load_config()
    logging.basicConfig(
        level=os.getenv("REVIEW_WATCH_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    org = os.getenv("REVIEW_WATCH_ORG") or _identity_org()
    if not org:
        log = logging.getLogger("review-watch")
        ws = _workspace_root()
        if ws is None:
            log.error(
                "REVIEW_WATCH_ORG not set and no workspace found: checked "
                "REVIEW_WATCH_WORKSPACE, package dir, and cwd parents for "
                ".workspace.json"
            )
        else:
            log.error(
                "REVIEW_WATCH_ORG not set and no identity manifest under %s "
                "provided github.org",
                ws,
            )
        return 1
    default_root = _workspace_root() or Path(__file__).resolve().parents[3]
    repos_root = Path(os.getenv("REVIEW_WATCH_REPOS_ROOT", str(default_root)))
    poll_s = float(os.getenv("REVIEW_WATCH_POLL_SECONDS", "30"))
    auto_clone = os.getenv("REVIEW_WATCH_AUTO_CLONE", "1") != "0"
    dry_run = os.getenv("REVIEW_WATCH_DRY_RUN", "0") == "1"
    trusted = os.getenv("REVIEW_WATCH_TRUSTED_AUTHORS", "devin-ai-integration")
    trusted_logins = frozenset(s.strip() for s in trusted.split(",") if s.strip())
    permission_mode = os.getenv("REVIEW_WATCH_PERMISSION_MODE", "auto")
    lessons_repo = os.getenv("REVIEW_WATCH_LESSONS_REPO", "agent-skills")
    harvest = os.getenv("REVIEW_WATCH_HARVEST", "1") != "0"
    if permission_mode not in AcpBridge.PERMISSION_MODES:
        logging.getLogger("review-watch").error(
            "REVIEW_WATCH_PERMISSION_MODE must be one of %s, got %r",
            "/".join(AcpBridge.PERMISSION_MODES),
            permission_mode,
        )
        return 1

    legacy_mode = os.getenv("REVIEW_WATCH_LEGACY_MODE")
    if legacy_mode and legacy_mode not in AcpBridge.PERMISSION_MODES:
        logging.getLogger("review-watch").error(
            "REVIEW_WATCH_LEGACY_MODE must be one of %s, got %r",
            "/".join(AcpBridge.PERMISSION_MODES),
            legacy_mode,
        )
        return 1

    sync_every_raw = os.getenv("REVIEW_WATCH_SYNC_EVERY", "12")
    try:
        sync_every = int(sync_every_raw)
    except ValueError:
        sync_every = 0
    if sync_every < 1:
        logging.getLogger("review-watch").error(
            "REVIEW_WATCH_SYNC_EVERY must be a positive integer, got %r", sync_every_raw
        )
        return 1

    max_bridges_raw = os.getenv("REVIEW_WATCH_MAX_BRIDGES", "4")
    try:
        max_bridges = int(max_bridges_raw)
    except ValueError:
        max_bridges = 0
    if max_bridges < 1:
        logging.getLogger("review-watch").error(
            "REVIEW_WATCH_MAX_BRIDGES must be a positive integer, got %r", max_bridges_raw
        )
        return 1

    state = State(_data_dir() / "state.json")
    state.migrate(legacy_mode)
    refresh_hook_artifact(repos_root)
    model = os.getenv("REVIEW_WATCH_MODEL") or os.getenv("DEVIN_MODEL")
    watcher = Watcher(
        org,
        repos_root,
        state,
        auto_clone,
        dry_run,
        trusted_logins,
        permission_mode,
        lessons_repo,
        harvest,
        model=model,
        sync_local=os.getenv("REVIEW_WATCH_SYNC_LOCAL", "1") != "0",
        sync_every=sync_every,
        publish_lessons=os.getenv("REVIEW_WATCH_PUBLISH_LESSONS", "1") != "0",
        lessons_branch=os.getenv("REVIEW_WATCH_LESSONS_BRANCH", "devin/review-lessons"),
        max_bridges=max_bridges,
    )
    logging.getLogger("review-watch").info(
        "watching org=%s root=%s every %.0fs", org, repos_root, poll_s
    )
    try:
        while True:
            try:
                watcher.poll_once()
            except Exception as e:
                logging.getLogger("review-watch").error("poll failed: %s", e)
            time.sleep(poll_s)
    except KeyboardInterrupt:
        pass
    finally:
        watcher.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
