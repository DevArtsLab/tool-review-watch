"""Session telemetry: one ai_calls row per spawned session (LAB-ADR-0003).

Thin contract port: writes the shared schema directly via stdlib sqlite so
tool-ai-costs reporting sees every spawned Devin session, not only product
inference calls. Never raises; telemetry must not break the caller.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_calls (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  feature TEXT NOT NULL,
  customer TEXT,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cache_write_tokens INTEGER DEFAULT 0,
  cache_read_tokens INTEGER DEFAULT 0,
  cost_usd REAL,
  cache_hit INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER,
  status TEXT NOT NULL DEFAULT 'ok',
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_calls_feature_ts ON ai_calls(feature, ts);
"""


def ledger_path() -> Path:
    override = os.environ.get("AI_COSTS_DB")
    if override:
        return Path(override).expanduser()
    state_root = os.environ.get("XDG_STATE_HOME") or str(
        Path.home() / "Library" / "Application Support"
    )
    return Path(state_root) / os.environ.get("LAB_NAME", "devartslab") / "ai-costs.sqlite"


def record_call(
    feature: str,
    customer: str | None = None,
    provider: str = "devin-acp",
    model: str = "",
    latency_ms: int | None = None,
    status: str = "ok",
    error: str | None = None,
) -> None:
    try:
        path = ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        try:
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                log.warning("telemetry: ledger schema v%d > v%d; skipping", version, SCHEMA_VERSION)
                return
            db.executescript(SCHEMA)
            if version == 0:
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.execute(
                """
                INSERT INTO ai_calls
                  (feature, customer, provider, model, input_tokens, output_tokens,
                   cache_write_tokens, cache_read_tokens, cost_usd, cache_hit,
                   latency_ms, status, error)
                VALUES (?, ?, ?, ?, NULL, NULL, 0, 0, NULL, 0, ?, ?, ?)
                """,
                (
                    feature,
                    customer,
                    provider,
                    model,
                    latency_ms,
                    status,
                    (error or "")[:500] or None,
                ),
            )
            db.commit()
        finally:
            db.close()
    except Exception as e:
        log.warning("telemetry: record failed: %s", e)
