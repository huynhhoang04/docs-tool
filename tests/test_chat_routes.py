import pytest
from fastapi.testclient import TestClient

from docs_tool import chat
from docs_tool.app import create_app

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture(autouse=True)
def fresh_manager(monkeypatch):
    manager = chat.ChatManager()
    monkeypatch.setattr(chat, "manager", manager)
    return manager


def test_chat_config():
    client = TestClient(create_app())
    payload = client.get("/api/chat/config").json()
    assert payload["sdk_available"] is True
    assert "acceptEdits" in payload["permission_modes"]
    assert payload["mcp_server"] == "gdocs-bridge"


def test_sessions_create_list_and_history():
    client = TestClient(create_app())
    created = client.post("/api/chat/sessions", json={"doc_id": "doc-chat"}).json()
    session_id = created["session"]["session_id"]
    assert created["workspace"].endswith("doc-chat")

    listed = client.get("/api/chat/sessions", params={"doc_id": "doc-chat"}).json()
    ids = {item["session_id"] for item in listed["sessions"]}
    assert session_id in ids

    history = client.get(
        f"/api/chat/sessions/{session_id}/messages", params={"doc_id": "doc-chat"}
    ).json()
    assert history["messages"] == []


def test_rename_session():
    client = TestClient(create_app())
    client.post("/api/chat/sessions", json={"doc_id": "doc-chat"})
    response = client.patch(
        "/api/chat/sessions/some-session", json={"doc_id": "doc-chat", "title": "Renamed"}
    )
    assert response.status_code == 200
    assert response.json()["session"]["title"] == "Renamed"


def test_upload_and_serve_image():
    client = TestClient(create_app())
    response = client.post(
        "/api/chat/upload",
        content=PNG,
        headers={"X-Filename": "shot.png", "Content-Type": "image/png"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["mime"] == "image/png"
    assert payload["url"].startswith("/api/chat/uploads/")

    served = client.get(f"/api/chat/uploads/{payload['id']}")
    assert served.status_code == 200
    assert served.content == PNG


def test_upload_rejects_non_images():
    client = TestClient(create_app())
    response = client.post(
        "/api/chat/upload",
        content=b"not an image",
        headers={"X-Filename": "notes.txt", "Content-Type": "text/plain"},
    )
    assert response.status_code == 400


def test_upload_url_carries_the_tool_token(monkeypatch):
    monkeypatch.setenv("KEY_ROUTER_TOOL_TOKEN", "secret")
    client = TestClient(create_app())
    response = client.post(
        "/api/chat/upload",
        content=PNG,
        headers={"X-Filename": "shot.png", "X-Tool-Token": "secret"},
    )
    assert response.status_code == 200
    assert "token=secret" in response.json()["url"]


def test_unknown_permission_request():
    client = TestClient(create_app())
    response = client.post(
        "/api/chat/permission", json={"request_id": "missing", "allow": True, "always": False}
    )
    assert response.json() == {"ok": False}


def test_websocket_handshake_and_ping():
    client = TestClient(create_app())
    with client.websocket_connect("/ws/chat?doc_id=doc-ws&session_id=sess-ws") as ws:
        first = ws.receive_json()
        assert first["type"] == "subscribed"
        assert first["session_id"] == "sess-ws"
        assert first["doc_id"] == "doc-ws"

        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_websocket_requires_doc_and_session():
    client = TestClient(create_app())
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/chat") as ws:
            ws.receive_json()
