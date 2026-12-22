import logging
import os
import sys
import time
from pathlib import Path

from devin_acp import AcpBridge

from .state import State
from .watcher import Watcher

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
SLUG = "tool-review-watch"


def _config_paths() -> list[Path]:
    if p := os.getenv("REVIEW_WATCH_CONFIG"):
        return [Path(os.path.expanduser(p))]
    paths = []
    local = REPO_ROOT / ".env.local"
    if local.exists():
        paths.append(local)
    for parent in [REPO_ROOT, *REPO_ROOT.parents]:
        if (parent / ".workspace.json").exists():
            store = parent / "config" / "projects" / SLUG / "config"
            paths.append(store / "review-watch.env")
            break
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


def main() -> int:
    _load_config()
    logging.basicConfig(
        level=os.getenv("REVIEW_WATCH_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    org = os.getenv("REVIEW_WATCH_ORG")
    if not org:
        logging.getLogger("review-watch").error("REVIEW_WATCH_ORG not set")
        return 1
    default_root = Path(__file__).resolve().parents[3]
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

    state = State(DATA_DIR / "state.json")
    state.migrate(legacy_mode)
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
