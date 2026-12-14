"""Entry point: python -m review_watch"""

import logging
import os
import sys
import time
from pathlib import Path

from .state import State
from .watcher import Watcher

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def main() -> int:
    logging.basicConfig(
        level=os.getenv("REVIEW_WATCH_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    org = os.getenv("REVIEW_WATCH_ORG", "DevArtsLab")
    default_root = Path(__file__).resolve().parents[3]
    repos_root = Path(os.getenv("REVIEW_WATCH_REPOS_ROOT", str(default_root)))
    poll_s = float(os.getenv("REVIEW_WATCH_POLL_SECONDS", "30"))
    bot = os.getenv("REVIEW_WATCH_BOT", "devin-ai-integration[bot]")
    auto_clone = os.getenv("REVIEW_WATCH_AUTO_CLONE", "1") != "0"
    dry_run = os.getenv("REVIEW_WATCH_DRY_RUN", "0") == "1"

    state = State(DATA_DIR / "state.json")
    watcher = Watcher(org, repos_root, state, bot, auto_clone, dry_run)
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
