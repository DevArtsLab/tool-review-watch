#!/usr/bin/env bash
# Install the launchd agent for review-watch. Run after `uv sync`.
set -euo pipefail
LABEL="com.devartslab.review-watch"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"

cd "$(dirname "$0")/.."
uv sync
mkdir -p data
sed "s|@REPO_DIR@|$PWD|g" "scripts/$LABEL.plist" > "$DEST"
launchctl unload "$DEST" 2>/dev/null || true
launchctl load "$DEST"
echo "loaded $DEST (logs: data/review-watch.log)"
