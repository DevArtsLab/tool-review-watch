#!/usr/bin/env python3
"""Render the self-contained pre-push artifact: hook template plus embedded scanner.

Writes the artifact to stdout; the caller chooses where it lands:
uv run python scripts/build_hook.py > /path/to/shared-githooks/pre-push && chmod +x ...
The artifact carries no imports beyond stdlib, so it deploys into any shared
hooks directory without depending on this checkout at runtime.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "githooks" / "pre-push"
SCANNER = ROOT / "src" / "review_watch" / "pushscan.py"
MARKER = "# __PUSHSOURCE_EMBED__"


def scanner_body() -> str:
    source = SCANNER.read_text()
    cut = source.find("\ndef main()")
    if cut == -1:
        raise SystemExit("scanner main() not found; adjust embed boundary")
    return source[:cut]


def render() -> str:
    template = TEMPLATE.read_text()
    if MARKER not in template:
        raise SystemExit(f"template missing embed marker {MARKER}")
    return template.replace(MARKER, scanner_body())


def main() -> int:
    artifact = render()
    compile(artifact, "pre-push", "exec")
    sys.stdout.write(artifact)
    return 0


if __name__ == "__main__":
    sys.exit(main())
