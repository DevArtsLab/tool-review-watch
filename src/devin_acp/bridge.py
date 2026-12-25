"""Minimal ACP client for a local `devin acp` subprocess.

One bridge per working directory: newline-delimited JSON-RPC over stdio.
Replies are concatenated agent_message_chunk session/update payloads.
session/request_permission auto-answers allow* in auto mode, reject*
in readonly mode; auto falls back to the first option when none
matches, and the request is cancelled only when no option applies.
"""

import contextlib
import itertools
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .modelguard import ModelPolicyError, resolve_free_model


class AcpError(Exception):
    pass


_SECRET_RE = re.compile(
    r"(?i)(^|_)(API_?KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|PRIVATE_KEY|"
    r"CREDENTIALS?|ACCESS_KEY|SESSION_KEY)(_|$)"
)


def _child_env() -> dict:
    keep = set(os.environ.get("DEVIN_ACP_ENV_ALLOW", "").split(",")) - {""}
    env = {k: v for k, v in os.environ.items() if not _SECRET_RE.search(k) or k in keep}
    env["DEVIN_ACP_BRIDGE"] = "1"
    return env


def _devin_bin() -> str:
    return shutil.which("devin") or str(Path.home() / ".local/bin/devin")


class AcpBridge:
    PERMISSION_MODES = ("auto", "readonly")

    AGENT_TYPES = (None, "review")

    def __init__(
        self,
        cwd: str,
        permission_mode: str = "auto",
        client_name: str = "review-watch",
        agent_type: str | None = None,
        model: str | None = None,
    ):
        if permission_mode not in self.PERMISSION_MODES:
            raise ValueError(f"unknown permission_mode: {permission_mode!r}")
        if agent_type not in self.AGENT_TYPES:
            raise ValueError(f"unknown agent_type: {agent_type!r}")
        try:
            model = resolve_free_model(model, start=Path(cwd))
        except ModelPolicyError as e:
            raise AcpError(str(e)) from e
        self.cwd = cwd
        self.model = model
        argv = [_devin_bin(), "acp", "--model", model]
        if agent_type:
            argv += ["--agent-type", agent_type]
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            cwd=cwd,
            env=_child_env(),
        )
        self.session_id: str | None = None
        self.alive = True
        self.permission_mode = permission_mode
        self._ids = itertools.count(1)
        self._write_lock = threading.Lock()
        self._pending: dict[int, queue.Queue] = {}
        self._events: queue.Queue = queue.Queue()
        threading.Thread(target=self._read_loop, daemon=True).start()
        self._rpc(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {"name": client_name, "version": "1.0"},
            },
            timeout=30,
        )

    def _send(self, obj: dict) -> None:
        with self._write_lock:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()

    def _rpc(self, method: str, params: dict, timeout: float = 120) -> dict:
        rid = next(self._ids)
        q: queue.Queue = queue.Queue()
        self._pending[rid] = q
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            msg = q.get(timeout=timeout)
        except queue.Empty:
            self._pending.pop(rid, None)
            raise AcpError(f"{method}: no response in {timeout:.0f}s") from None
        if "error" in msg:
            raise AcpError(f"{method}: {msg['error'].get('message', msg['error'])}")
        return msg.get("result", {})

    def _read_loop(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "method" in msg and "id" in msg:
                self._handle_request(msg)
            elif "id" in msg:
                q = self._pending.pop(msg["id"], None)
                if q:
                    q.put(msg)
            else:
                self._events.put(msg)
        self.alive = False

    def _handle_request(self, msg: dict) -> None:
        rid, method, params = msg["id"], msg["method"], msg.get("params", {})
        if method == "session/request_permission":
            options = params.get("options", [])
            readonly = self.permission_mode == "readonly"
            kinds = ("reject",) if readonly else ("allow",)
            fallback = None if readonly else (options[0] if options else None)
            chosen = next(
                (o for o in options if str(o.get("kind", "")).startswith(kinds)),
                fallback,
            )
            result = (
                {"outcome": {"outcome": "selected", "optionId": chosen["optionId"]}}
                if chosen
                else {"outcome": {"outcome": "cancelled"}}
            )
            self._send({"jsonrpc": "2.0", "id": rid, "result": result})
        else:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32601, "message": f"{method} not supported"},
                }
            )

    def new_session(self) -> dict:
        result = self._rpc("session/new", {"cwd": self.cwd, "mcpServers": []}, timeout=60)
        self.session_id = result["sessionId"]
        return result

    def load_session(self, session_id: str) -> dict:
        result = self._rpc(
            "session/load",
            {"sessionId": session_id, "cwd": self.cwd, "mcpServers": []},
            timeout=60,
        )
        self.session_id = session_id
        return result

    def cancel(self) -> None:
        if self.session_id:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/cancel",
                    "params": {"sessionId": self.session_id},
                }
            )

    def prompt(self, text: str, timeout: float = 1800) -> str:
        if not self.session_id:
            raise AcpError("no session; call new_session() first")
        rid = next(self._ids)
        q: queue.Queue = queue.Queue()
        self._pending[rid] = q
        self._send(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "method": "session/prompt",
                "params": {
                    "sessionId": self.session_id,
                    "prompt": [{"type": "text", "text": text}],
                },
            }
        )
        chunks: list[str] = []
        deadline = time.time() + timeout
        while True:
            self._drain_events(chunks)
            if time.time() > deadline:
                raise AcpError(f"prompt: no response in {timeout:.0f}s")
            try:
                msg = q.get(timeout=0.25)
                self._drain_events(chunks)
                if "error" in msg:
                    raise AcpError(f"prompt: {msg['error'].get('message', msg['error'])}") from None
                return "".join(chunks).strip()
            except queue.Empty:
                if not self.alive:
                    raise AcpError("devin acp process exited") from None

    def _drain_events(self, chunks: list[str]) -> None:
        while True:
            try:
                msg = self._events.get_nowait()
            except queue.Empty:
                return
            if msg.get("method") != "session/update":
                continue
            update = msg.get("params", {}).get("update", {})
            if update.get("sessionUpdate") == "agent_message_chunk":
                text = update.get("content", {}).get("text", "")
                if text:
                    chunks.append(text)

    def close(self) -> None:
        self.alive = False
        with contextlib.suppress(Exception):
            self.proc.stdin.close()
        with contextlib.suppress(Exception):
            self.proc.wait(timeout=5)
        if self.proc.poll() is None:
            with contextlib.suppress(Exception):
                self.proc.kill()
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=5)
