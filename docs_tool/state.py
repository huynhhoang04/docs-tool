"""Persistent tool state: UI preferences and the connected Google account."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict


def state_dir() -> Path:
    configured = os.environ.get("KEY_ROUTER_TOOL_DATA")
    if configured:
        return Path(configured)
    # Standalone: keep state inside the checkout, next to the code.
    return Path(__file__).resolve().parent.parent / ".key-router" / "data" / "docs-tool"


def state_path() -> Path:
    return state_dir() / "state.json"


def empty_state() -> Dict[str, Any]:
    return {
        "ui": {
            "last_document_id": "",
            "doc_view": "rendered",
            "split_ratio": 0.5,
            "terminal_command": "claude",
            "terminal_cwd": "",
            "auto_approve_docs": False,
            "right_tab": "chat",
            "chat_model": "",
            "permission_mode": "acceptEdits",
            "last_session_id": "",
        },
        "google": {
            "account_email": "",
            "connected_at": "",
            "scopes": [],
        },
        "exports_dir": "",
    }


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _ratio(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    return min(0.8, max(0.2, number))


def load_state() -> Dict[str, Any]:
    path = state_path()
    if not path.exists():
        return empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_state()
    if not isinstance(raw, dict):
        return empty_state()

    state = empty_state()

    ui = raw.get("ui")
    if isinstance(ui, dict):
        state["ui"]["last_document_id"] = _str(ui.get("last_document_id"))
        view = ui.get("doc_view")
        state["ui"]["doc_view"] = view if view in ("drive", "rendered") else "rendered"
        state["ui"]["split_ratio"] = _ratio(ui.get("split_ratio"))
        command = ui.get("terminal_command")
        state["ui"]["terminal_command"] = command if command in ("claude", "bash") else "claude"
        state["ui"]["terminal_cwd"] = _str(ui.get("terminal_cwd"))
        state["ui"]["auto_approve_docs"] = bool(ui.get("auto_approve_docs"))
        tab = ui.get("right_tab")
        state["ui"]["right_tab"] = tab if tab in ("chat", "terminal") else "chat"
        state["ui"]["chat_model"] = _str(ui.get("chat_model"))
        mode = ui.get("permission_mode")
        state["ui"]["permission_mode"] = (
            mode if mode in ("default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto") else "acceptEdits"
        )
        state["ui"]["last_session_id"] = _str(ui.get("last_session_id"))

    google = raw.get("google")
    if isinstance(google, dict):
        state["google"]["account_email"] = _str(google.get("account_email"))
        state["google"]["connected_at"] = _str(google.get("connected_at"))
        scopes = google.get("scopes")
        state["google"]["scopes"] = [item for item in scopes if isinstance(item, str)] if isinstance(scopes, list) else []

    state["exports_dir"] = _str(raw.get("exports_dir"))
    return state


def save_state(state: Dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def update_state(**sections: Any) -> Dict[str, Any]:
    """Merge one level deep into the persisted state and save it."""
    state = load_state()
    for key, value in sections.items():
        current = state.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            current.update(value)
        else:
            state[key] = value
    save_state(state)
    return state
