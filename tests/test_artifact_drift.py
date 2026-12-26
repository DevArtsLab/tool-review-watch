"""Deployed shared hook must equal the rendered artifact; drift silently reverts gate code."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPLOYED = Path(
    os.environ.get(
        "REVIEW_WATCH_DEPLOYED_HOOK",
        ROOT.parent / "scripts" / "githooks" / "pre-push",
    )
)


def test_deployed_hook_matches_rendered_artifact() -> None:
    if not DEPLOYED.is_file():
        pytest.skip(f"deployed hook not found at {DEPLOYED}; set REVIEW_WATCH_DEPLOYED_HOOK")
    rendered = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_hook.py")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert rendered == DEPLOYED.read_text(), (
        f"deployed hook {DEPLOYED} differs from rendered template; "
        "update githooks/pre-push or redeploy via scripts/build_hook.py"
    )
