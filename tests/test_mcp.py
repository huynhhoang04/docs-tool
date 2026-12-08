import json
import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_mcp(messages, env):
    payload = "\n".join(json.dumps(message) for message in messages) + "\n"
    env["PYTHONIOENCODING"] = "utf-8"
    process = subprocess.Popen(
        [sys.executable, "-m", "docs_tool.mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT),
        env=env,
    )
    lines = []
    found = threading.Event()

    def reader():
        try:
            for line in process.stdout:
                lines.append(line)
                if '"id":2' in line.replace(" ", ""):
                    found.set()
        except Exception:
            pass

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    process.stdin.write(payload)
    process.stdin.flush()
    found.wait(timeout=20)
    try:
        process.stdin.close()
    except OSError:
        pass
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    thread.join(timeout=2)
    stderr = process.stderr.read()

    responses = []
    for line in lines:
        line = line.strip()
        if line.startswith("{"):
            try:
                responses.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return responses, stderr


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
    responses, stderr = run_mcp(messages, env)
    listing = next((item for item in responses if item.get("id") == 2), None)
    assert listing is not None, stderr
    names = {tool["name"] for tool in listing["result"]["tools"]}
    assert {
        "gdocs_list",
        "gdocs_outline",
        "gdocs_read",
        "gdocs_find",
        "gdocs_audit",
        "gdocs_write",
        "gdocs_replace",
        "gdocs_style",
        "gdocs_delete",
        "gdocs_table_cells",
        "gdocs_table_rows",
        "gdocs_table_columns",
        "gdocs_table_style",
        "gdocs_table_insert",
        "gdocs_table_duplicate",
        "gdocs_create",
        "gdocs_export",
    } <= names
    assert len(names - {"gdocs_list"}) == 16
    for removed in ("gdocs_map", "gdocs_paragraph", "gdocs_batch", "gdocs_get", "gdocs_append"):
        assert removed not in names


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
    responses, stderr = run_mcp(messages, env)
    call = next((item for item in responses if item.get("id") == 2), None)
    assert call is not None, stderr
    body = call["result"]["content"][0]["text"]
    assert body.startswith("× ")
    assert "not connected" in body.lower()
