import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_stdio_server_lists_the_docs_tools(tmp_path):
    env = os.environ.copy()
    env["KEY_ROUTER_TOOL_DATA"] = str(tmp_path / "data")
    env["PYTHONPATH"] = str(ROOT)
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    payload = "\n".join(json.dumps(message) for message in messages) + "\n"
    completed = subprocess.run(
        [sys.executable, "-m", "docs_tool.mcp"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=40,
        cwd=str(ROOT),
        env=env,
    )
    responses = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                responses.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    listing = next((item for item in responses if item.get("id") == 2), None)
    assert listing is not None, completed.stderr
    names = {tool["name"] for tool in listing["result"]["tools"]}
    assert {
        "gdocs_list",
        "gdocs_get",
        "gdocs_append",
        "gdocs_insert",
        "gdocs_batch",
        "gdocs_audit",
        "gdocs_apply_style",
        "gdocs_apply_rules",
        "gdocs_set_paragraph_style",
        "gdocs_clear_formatting",
        "gdocs_rules_get",
        "gdocs_rules_save",
    } <= names


def test_stdio_call_without_google_returns_actionable_error(tmp_path):
    env = os.environ.copy()
    env["KEY_ROUTER_TOOL_DATA"] = str(tmp_path / "data")
    env["PYTHONPATH"] = str(ROOT)
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "gdocs_list", "arguments": {"limit": 1}},
        },
    ]
    payload = "\n".join(json.dumps(message) for message in messages) + "\n"
    completed = subprocess.run(
        [sys.executable, "-m", "docs_tool.mcp"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=40,
        cwd=str(ROOT),
        env=env,
    )
    responses = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                responses.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    call = next((item for item in responses if item.get("id") == 2), None)
    assert call is not None, completed.stderr
    body = json.loads(call["result"]["content"][0]["text"])
    assert body["ok"] is False
    assert "not connected" in body["error"].lower()
