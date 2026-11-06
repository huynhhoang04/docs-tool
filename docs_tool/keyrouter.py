"""Bridge to key-router for tool-managed credentials.

When the tool runs under key-router, credentials live in key-router's
`secrets.json` and the tool only sees them through the tool-token-protected
credential endpoint. Standalone, the same values are kept in a 0600 file next
to the tool's state so the tool stays usable without the hub.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from . import state

BASE = (os.environ.get("KEY_ROUTER_URL") or "").rstrip("/")
TOOL_ID = os.environ.get("KEY_ROUTER_TOOL_ID") or "docs-tool"
TOOL_TOKEN = os.environ.get("KEY_ROUTER_TOOL_TOKEN") or ""

_cache: Dict[str, Optional[str]] = {}
_roots_cache: Dict[str, Any] = {"at": 0.0, "roots": []}


def managed() -> bool:
    return bool(BASE and TOOL_TOKEN)


def _headers() -> Dict[str, str]:
    return {"X-Tool-Token": TOOL_TOKEN}


def _url(name: str) -> str:
    return f"{BASE}/api/tools/{TOOL_ID}/credentials/{name}"


def _error(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", "")) or f"key-router returned {response.status_code}"
    except Exception:
        return f"key-router returned {response.status_code}"


def _local_path():
    return state.state_dir() / "credentials.json"


def _load_local() -> Dict[str, str]:
    path = _local_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items() if isinstance(key, str) and isinstance(value, str)}


def _save_local(values: Dict[str, str]) -> None:
    path = _local_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def get_credential(name: str) -> str:
    if managed():
        try:
            response = httpx.get(_url(name), headers=_headers(), timeout=3.0)
            if response.status_code == 200:
                return response.json().get("value", "") or ""
            if response.status_code == 404:
                return ""
        except Exception:
            pass
    return _load_local().get(name, "")


def set_credential(name: str, value: str) -> None:
    if managed():
        response = httpx.put(_url(name), headers=_headers(), json={"value": value}, timeout=5.0)
        if response.status_code >= 400:
            raise RuntimeError(_error(response))
    values = _load_local()
    if value:
        values[name] = value.strip()
    else:
        values.pop(name, None)
    _save_local(values)
    _cache.pop(name, None)


def delete_credential(name: str) -> None:
    if managed():
        response = httpx.delete(_url(name), headers=_headers(), timeout=5.0)
        if response.status_code not in (200, 404):
            raise RuntimeError(_error(response))
    values = _load_local()
    values.pop(name, None)
    _save_local(values)
    _cache.pop(name, None)


def mask(value: str) -> str:
    if not value:
        return ""
    return "****" if len(value) <= 8 else f"{value[:4]}****{value[-4:]}"


def allowed_roots() -> List[str]:
    """Roots allowed for the embedded terminal, from key-router's agents."""
    if not BASE:
        return []
    now = time.time()
    if now - float(_roots_cache["at"]) < 60:
        return list(_roots_cache["roots"])

    try:
        response = httpx.get(f"{BASE}/api/agents", timeout=3.0)
        if response.status_code == 200:
            settings = response.json().get("settings", {})
            roots = [
                root for root in settings.get("allowed_roots", [])
                if isinstance(root, str) and root
            ]
            _roots_cache.update({"at": now, "roots": roots})
            return list(roots)
    except Exception:
        pass
    return list(_roots_cache["roots"])
