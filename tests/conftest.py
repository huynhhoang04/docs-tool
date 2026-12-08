"""Shared fixtures: isolated tool data dir and Google transport reset."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_doc(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def isolated_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("KEY_ROUTER_TOOL_DATA", str(tmp_path / "data"))
    for name in ("KEY_ROUTER_URL", "KEY_ROUTER_TOOL_TOKEN", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    from docs_tool import gdocs, google_auth

    google_auth.TRANSPORT = None
    google_auth._pending.clear()
    gdocs.clear_cache()
    yield
    google_auth.TRANSPORT = None
    google_auth._pending.clear()
    gdocs.clear_cache()
