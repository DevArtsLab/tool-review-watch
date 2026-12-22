#!/usr/bin/env python3
"""Render the self-contained pre-push artifact: hook template plus embedded scanner.

Usage: uv run python scripts/build_hook.py [output-path]   (default: stdout)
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
    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
        out.write_text(artifact)
        out.chmod(0o755)
        print(f"hook artifact written: {out}", file=sys.stderr)
    else:
        sys.stdout.write(artifact)
    return 0


if __name__ == "__main__":
    sys.exit(main())
