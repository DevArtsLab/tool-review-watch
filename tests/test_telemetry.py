import sqlite3

from review_watch import telemetry


def _open(tmp_path, monkeypatch):
    db = tmp_path / "ai-costs.sqlite"
    monkeypatch.setenv("AI_COSTS_DB", str(db))
    return db


def test_record_call_writes_row(tmp_path, monkeypatch):
    db = _open(tmp_path, monkeypatch)
    telemetry.record_call(
        feature="review-fix:review",
        customer="sess-1",
        model="m",
        latency_ms=1234,
    )
    row = sqlite3.connect(db).execute(
        "SELECT feature, customer, provider, model, latency_ms, status, error "
        "FROM ai_calls"
    ).fetchone()
    assert row == ("review-fix:review", "sess-1", "devin-acp", "m", 1234, "ok", None)


def test_record_call_error_truncates(tmp_path, monkeypatch):
    db = _open(tmp_path, monkeypatch)
    telemetry.record_call(feature="watch:pr-fix", status="error", error="x" * 600)
    row = sqlite3.connect(db).execute(
        "SELECT status, length(error) FROM ai_calls"
    ).fetchone()
    assert row == ("error", 500)


def test_record_call_sets_user_version(tmp_path, monkeypatch):
    db = _open(tmp_path, monkeypatch)
    telemetry.record_call(feature="f")
    version = sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0]
    assert version == telemetry.SCHEMA_VERSION


def test_record_call_refuses_newer_schema(tmp_path, monkeypatch):
    db = _open(tmp_path, monkeypatch)
    conn = sqlite3.connect(db)
    conn.execute(f"PRAGMA user_version = {telemetry.SCHEMA_VERSION + 1}")
    conn.close()
    telemetry.record_call(feature="f")
    tables = sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    assert tables == []


def test_record_call_never_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_COSTS_DB", str(tmp_path / "nope" / "x" / "db"))
    monkeypatch.setattr(telemetry, "ledger_path", lambda: (_ for _ in ()).throw(OSError("boom")))
    telemetry.record_call(feature="f")
