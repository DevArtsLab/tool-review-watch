"""Handled-review dedupe state in data/state.json."""

import json
from pathlib import Path


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}

    def handled(self, pr_key: str, review_id: int) -> bool:
        return review_id in self.data.get(pr_key, {}).get("handled", [])

    def mark(self, pr_key: str, review_id: int) -> None:
        entry = self.data.setdefault(pr_key, {"handled": []})
        entry["handled"].append(review_id)
        self.save()

    def migrate(self, permission_mode: str) -> None:
        legacy = [k for k in self.data if k != "sessions" and "@" not in k]
        for key in legacy:
            self.data[f"{key}@{permission_mode}"] = self.data.pop(key)
        if legacy:
            self.save()

    def prune(self, active_keys: set[str]) -> None:
        dead = [
            k
            for k in self.data
            if k != "sessions" and k.rsplit("@", 1)[0] not in active_keys
        ]
        for key in dead:
            del self.data[key]
        if dead:
            self.save()

    def session_id(self, cwd: str) -> str | None:
        return self.data.get("sessions", {}).get(cwd)

    def set_session_id(self, cwd: str, session_id: str) -> None:
        self.data.setdefault("sessions", {})[cwd] = session_id
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2) + "\n")
