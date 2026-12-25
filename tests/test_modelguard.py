import json
import subprocess

import pytest

import devin_acp.modelguard as modelguard
from devin_acp import AcpBridge, AcpError
from devin_acp.modelguard import ModelPolicyError, resolve_free_model


@pytest.fixture(autouse=True)
def _isolated_model_sources(monkeypatch, tmp_path):
    monkeypatch.delenv("DEVIN_MODEL", raising=False)
    monkeypatch.chdir(tmp_path)
    modelguard._models_cache.clear()


PAYLOAD = {
    "families": [
        {
            "variants": [
                {"model_uid": "free-low", "cost_tier": "Free"},
                {"model_uid": "free-high", "cost_tier": "Free"},
                {"model_uid": "free-max", "cost_tier": "Free"},
                {"model_uid": "paid-high-priority", "cost_tier": "High cost"},
            ]
        }
    ]
}


def _models_run(payload=PAYLOAD):
    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout=json.dumps(payload), stderr="")

    return run


def test_explicit_free_model_is_accepted(tmp_path, monkeypatch):
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    assert resolve_free_model("free-max", config_path=tmp_path / "config.json") == "free-max"


def test_paid_model_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    with pytest.raises(ModelPolicyError, match="not free tier"):
        resolve_free_model(
            "paid-high-priority", config_path=tmp_path / "config.json"
        )


def test_unknown_model_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    with pytest.raises(ModelPolicyError, match="not available"):
        resolve_free_model("missing-model", config_path=tmp_path / "config.json")


def test_devin_model_env_is_validated(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVIN_MODEL", "free-low")
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    assert resolve_free_model(config_path=tmp_path / "missing.json") == "free-low"


def test_devin_model_env_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVIN_MODEL", "paid-high-priority")
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    with pytest.raises(ModelPolicyError, match="not free tier"):
        resolve_free_model(config_path=tmp_path / "missing.json")


def test_workspace_env_model_is_validated(tmp_path, monkeypatch):
    (tmp_path / ".workspace.json").write_text(
        json.dumps({"store": "config", "env": "env"})
    )
    env_file = tmp_path / "config" / "_shared" / "env" / "models.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("DEVIN_MODEL=free-low\n")
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    assert resolve_free_model(config_path=tmp_path / "missing.json") == "free-low"


def test_configured_model_is_validated(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"agent": {"model": "paid-high-priority"}}))
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    with pytest.raises(ModelPolicyError, match="not free tier"):
        resolve_free_model(config_path=config)


def test_missing_config_selects_best_free_default(tmp_path, monkeypatch):
    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", _models_run())

    assert resolve_free_model(config_path=tmp_path / "missing.json") == "free-high"


def test_models_list_runs_with_scrubbed_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "sekrit")
    seen = {}

    def run(*args, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(args[0], 0, stdout=json.dumps(PAYLOAD), stderr="")

    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", run)

    assert resolve_free_model("free-low", config_path=tmp_path / "c.json") == "free-low"
    assert "MY_API_KEY" not in seen["env"]


def test_models_list_cached_across_resolves(tmp_path, monkeypatch):
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args[0], 0, stdout=json.dumps(PAYLOAD), stderr="")

    monkeypatch.setattr("devin_acp.modelguard.subprocess.run", run)

    assert resolve_free_model("free-low", config_path=tmp_path / "c.json") == "free-low"
    assert resolve_free_model("free-high", config_path=tmp_path / "c.json") == "free-high"
    assert len(calls) == 1


def test_bridge_resolves_model_before_spawn(tmp_path, monkeypatch):
    argv = []
    seen = {}

    class _Proc:
        stdout = []
        stdin = None
        alive = False

    def spawn(command, **kwargs):
        argv.extend(command)
        return _Proc()

    def resolve(model, **kwargs):
        seen.update(kwargs)
        return "free-high"

    monkeypatch.setattr("devin_acp.bridge.resolve_free_model", resolve)
    monkeypatch.setattr("devin_acp.bridge.subprocess.Popen", spawn)
    monkeypatch.setattr(AcpBridge, "_rpc", lambda self, *args, **kwargs: {})

    AcpBridge(str(tmp_path))

    assert argv[1:4] == ["acp", "--model", "free-high"]
    assert seen["start"] == tmp_path


def test_bridge_converts_policy_failure(tmp_path, monkeypatch):
    def deny(model, **kwargs):
        raise ModelPolicyError("paid model")

    monkeypatch.setattr("devin_acp.bridge.resolve_free_model", deny)

    with pytest.raises(AcpError, match="paid model"):
        AcpBridge(str(tmp_path))
