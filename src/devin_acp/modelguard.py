"""Resolve local Devin model aliases with free-tier enforcement."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

CONFIG_PATH = Path.home() / ".config/devin/config.json"
_MODELS_TTL_SECONDS = 300
_models_cache: dict[str, tuple[float, dict]] = {}

_SECRET_RE = re.compile(
    r"(?i)(^|_)(API_?KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|PRIVATE_KEY|"
    r"CREDENTIALS?|ACCESS_KEY|SESSION_KEY)(_|$)"
)


def scrubbed_env() -> dict:
    keep = set(os.environ.get("DEVIN_ACP_ENV_ALLOW", "").split(",")) - {""}
    return {k: v for k, v in os.environ.items() if not _SECRET_RE.search(k) or k in keep}


EFFORTS = ("low", "medium", "high", "xhigh", "max")
SPEED_VARIANTS = ("lightning", "priority", "fast")


class ModelPolicyError(RuntimeError):
    pass


def _devin_bin() -> str:
    return shutil.which("devin") or str(Path.home() / ".local/bin/devin")


def _configured_model(path: Path = CONFIG_PATH) -> str | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    model = data.get("agent", {}).get("model")
    return model if isinstance(model, str) and model else None


def _workspace_root(start: Path | None = None) -> Path | None:
    current = start or Path.cwd()
    for parent in (current, *current.parents):
        if (parent / ".workspace.json").exists():
            return parent
    return None


def _shared_model(start: Path | None = None) -> str | None:
    root = _workspace_root(start)
    if root is None:
        return None
    try:
        marker = json.loads((root / ".workspace.json").read_text())
    except (OSError, json.JSONDecodeError):
        marker = {}
    store = marker.get("store", "config")
    env = marker.get("env", "env")
    if not isinstance(store, str) or not isinstance(env, str):
        return None
    path = root / store / "_shared" / env / "models.env"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        key, _, value = line.strip().partition("=")
        if key == "DEVIN_MODEL" and value:
            return value.strip().strip("\"'")
    return None


def _split_alias(alias: str) -> tuple[str, str | None, str | None]:
    parts = alias.split("-")
    speed_variant = None
    if parts[-1] in SPEED_VARIANTS:
        speed_variant = parts.pop()
    effort = None
    if parts[-1] in EFFORTS:
        effort = parts.pop()
    return "-".join(parts), effort, speed_variant


def _model_rows(payload: dict) -> list[dict]:
    rows = []
    for family in payload.get("families", []):
        for item in family.get("variants", []):
            alias = item.get("model_uid")
            if not alias:
                continue
            base, effort, speed_variant = _split_alias(alias)
            rows.append(
                {
                    "alias": alias,
                    "base": base,
                    "effort": effort,
                    "speed_variant": speed_variant,
                    "cost_tier": item.get("cost_tier"),
                }
            )
    return rows


def _models_payload(devin_bin: str | None = None) -> dict:
    binary = devin_bin or _devin_bin()
    cached = _models_cache.get(binary)
    if cached and time.monotonic() - cached[0] < _MODELS_TTL_SECONDS:
        return cached[1]
    try:
        out = subprocess.run(
            [binary, "models", "list", "--format", "json"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
            env=scrubbed_env(),
        ).stdout
        payload = json.loads(out)
    except (
        OSError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        json.JSONDecodeError,
    ) as e:
        raise ModelPolicyError(f"could not inspect Devin models: {e}") from e
    if not isinstance(payload, dict):
        raise ModelPolicyError("could not inspect Devin models: invalid response")
    _models_cache[binary] = (time.monotonic(), payload)
    return payload


def _choose_free(rows: list[dict]) -> dict | None:
    candidates = [
        row
        for row in rows
        if row["cost_tier"] == "Free"
        and row["speed_variant"] is None
        and row["effort"] not in ("xhigh", "max")
    ]
    for effort in ("high", "medium", "low", None):
        chosen = next((row for row in candidates if row["effort"] == effort), None)
        if chosen:
            return chosen
    return None


def resolve_free_model(
    requested: str | None = None,
    config_path: Path = CONFIG_PATH,
    devin_bin: str | None = None,
    start: Path | None = None,
) -> str:
    alias = (
        requested
        or os.getenv("DEVIN_MODEL")
        or _shared_model(start)
        or _configured_model(config_path)
    )
    rows = _model_rows(_models_payload(devin_bin))
    if not alias:
        chosen = _choose_free(rows)
        if not chosen:
            raise ModelPolicyError("no free Devin model is available")
        return str(chosen["alias"])
    chosen = next((row for row in rows if row["alias"] == alias), None)
    if not chosen:
        raise ModelPolicyError(f"Devin model is not available: {alias}")
    if chosen.get("cost_tier") != "Free":
        raise ModelPolicyError(
            f"Devin model is not free tier: {alias} ({chosen.get('cost_tier')})"
        )
    return alias
