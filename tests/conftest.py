import pytest


@pytest.fixture(autouse=True)
def _isolated_telemetry_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_COSTS_DB", str(tmp_path / "ai-costs.sqlite"))
