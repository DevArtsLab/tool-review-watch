"""Handled-review dedupe state in data/state.json."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

_DISPATCH_BACKOFF_BASE = 300
_DISPATCH_BACKOFF_CAP = 21600


def _stamp(ts: datetime) -> str:
    return ts.replace(microsecond=0).isoformat().replace("+00:00", "Z")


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
        state = dict(self.lessons_publish())
        new = dict(state)
        for key, value in fields.items():
            if value == "":
                new.pop(key, None)
            else:
                new[key] = value
        if new == state:
            return
        if new:
            self.data["lessons_publish"] = new
        else:
            self.data.pop("lessons_publish", None)
        self.save()

    def _backoff(self) -> dict:
        backoff = self.data.get("backoff")
        if not isinstance(backoff, dict):
            backoff = self.data["backoff"] = {}
        return backoff

    def dispatch_ready(self, pr_key: str) -> bool:
        entry = self._backoff().get(pr_key)
        stamp = entry.get("next_attempt") if isinstance(entry, dict) else None
        if not stamp:
            return True
        try:
            nxt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            return True
        return nxt <= datetime.now(UTC)

    def backoff_dispatch(self, pr_key: str) -> None:
        entry = self._backoff().get(pr_key)
        failures = entry.get("failures") if isinstance(entry, dict) else None
        failures = failures + 1 if isinstance(failures, int) else 1
        delay = min(_DISPATCH_BACKOFF_BASE * 2 ** (failures - 1), _DISPATCH_BACKOFF_CAP)
        self._backoff()[pr_key] = {
            "failures": failures,
            "next_attempt": _stamp(datetime.now(UTC) + timedelta(seconds=delay)),
        }
        self.save()

    def clear_backoff(self, pr_key: str) -> None:
        backoff = self._backoff()
        if backoff.pop(pr_key, None) is None:
            return
        if not backoff:
            self.data.pop("backoff", None)
        self.save()

    def retire(self, keys: set[str]) -> None:
        dead = [k for k in keys if k in self.data]
        for key in dead:
            del self.data[key]
        backoff = self._backoff()
        stale = [k for k in keys if k in backoff]
        for key in stale:
            del backoff[key]
        if not backoff:
            self.data.pop("backoff", None)
        if dead or stale:
            self.save()

    def session_id(self, cwd: str) -> str | None:
        return self.data.get("sessions", {}).get(cwd)

    def set_session_id(self, cwd: str, session_id: str) -> None:
        self.data.setdefault("sessions", {})[cwd] = session_id
        self.save()

    def drop_session_id(self, cwd: str) -> None:
        sessions = self.data.get("sessions")
        if not isinstance(sessions, dict) or sessions.pop(cwd, None) is None:
            return
        if not sessions:
            self.data.pop("sessions", None)
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2) + "\n")
