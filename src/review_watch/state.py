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

    def migrate(self, legacy_mode: str | None) -> None:
        if not legacy_mode:
            return
        moved = False
        for key in [
            k
            for k in self.data
            if k != "sessions"
            and "@" not in k
            and not k.startswith("harvest")
            and isinstance(self.data[k], dict)
            and isinstance(self.data[k].get("handled"), list)
        ]:
            dest = self.data.setdefault(f"{key}@{legacy_mode}", {"handled": []})
            known = set(dest["handled"])
            dest["handled"] += [i for i in self.data.pop(key)["handled"] if i not in known]
            moved = True
        if moved:
            self.save()

    def pr_keys(self) -> list[str]:
        return [k for k in self.data if "#" in k]

    def harvest_since(self) -> str | None:
        return self.data.get("harvest_since")

    def set_harvest_since(self, ts: str) -> None:
        self.data["harvest_since"] = ts
        self.save()

    def lessons_publish(self) -> dict:
        state = self.data.get("lessons_publish", {})
        return state if isinstance(state, dict) else {}

    def set_lessons_publish(self, **fields) -> None:
        state = self.lessons_publish()
        for key, value in fields.items():
            if value == "":
                state.pop(key, None)
            else:
                state[key] = value
        if state:
            self.data["lessons_publish"] = state
        else:
            self.data.pop("lessons_publish", None)
        self.save()

    def retire(self, keys: set[str]) -> None:
        dead = [k for k in keys if k in self.data]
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
