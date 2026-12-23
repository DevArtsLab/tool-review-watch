import pytest

from devin_acp import AcpBridge
from devin_acp.bridge import _child_env


def test_invalid_permission_mode_rejected():
    with pytest.raises(ValueError):
        AcpBridge("/tmp", permission_mode="read-only")


def test_child_env_strips_common_secret_names(monkeypatch):
    secret_names = [
        "AWS_SECRET_ACCESS_KEY",
        "STRIPE_SECRET_KEY",
        "GITHUB_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ]
    for name in secret_names:
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("TOKENIZERS_PARALLELISM", "false")
    monkeypatch.setenv("REVIEW_WATCH_ORG", "org")

    env = _child_env()

    for name in secret_names:
        assert name not in env
    assert env["TOKENIZERS_PARALLELISM"] == "false"
    assert env["REVIEW_WATCH_ORG"] == "org"


def test_child_env_explicit_allow_keeps_secret(monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("DEVIN_ACP_ENV_ALLOW", "AWS_SECRET_ACCESS_KEY")

    assert _child_env()["AWS_SECRET_ACCESS_KEY"] == "secret"


def _bare_bridge(mode: str):
    b = AcpBridge.__new__(AcpBridge)
    b.permission_mode = mode
    sent = []
    b._send = sent.append
    return b, sent


def test_readonly_cancels_when_no_reject_option():
    b, sent = _bare_bridge("readonly")
    b._handle_request(
        {
            "id": 1,
            "method": "session/request_permission",
            "params": {"options": [{"optionId": "a1", "kind": "allow"}]},
        }
    )
    assert sent[0]["result"]["outcome"]["outcome"] == "cancelled"


def test_readonly_selects_reject_when_present():
    b, sent = _bare_bridge("readonly")
    b._handle_request(
        {
            "id": 1,
            "method": "session/request_permission",
            "params": {
                "options": [
                    {"optionId": "a1", "kind": "allow"},
                    {"optionId": "r1", "kind": "reject_once"},
                ]
            },
        }
    )
    outcome = sent[0]["result"]["outcome"]
    assert outcome["outcome"] == "selected" and outcome["optionId"] == "r1"


def test_auto_still_falls_back_to_first_option():
    b, sent = _bare_bridge("auto")
    b._handle_request(
        {
            "id": 1,
            "method": "session/request_permission",
            "params": {"options": [{"optionId": "x1", "kind": "other"}]},
        }
    )
    outcome = sent[0]["result"]["outcome"]
    assert outcome["outcome"] == "selected" and outcome["optionId"] == "x1"
