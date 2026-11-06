from fastapi.testclient import TestClient

from docs_tool import dirs
from docs_tool.app import create_app


def test_dirs_crud(tmp_path):
    target = tmp_path / "work"
    target.mkdir()
    client = TestClient(create_app())

    response = client.post("/api/dirs", json={"path": str(target)})
    assert response.status_code == 200
    assert response.json()["directory"]["initialized"] is False

    response = client.post("/api/dirs/init", json={"path": str(target)})
    assert response.status_code == 200
    assert response.json()["directory"]["initialized"] is True

    response = client.get("/api/dirs")
    assert response.json()["directories"][0]["path"] == str(target.resolve())

    response = client.delete("/api/dirs", params={"path": str(target)})
    assert response.json()["directories"] == []


def test_launch_endpoints_delegate(monkeypatch):
    monkeypatch.setattr(dirs, "open_vscode", lambda path: {"ok": True, "path": path})
    monkeypatch.setattr(dirs, "open_browser", lambda url: {"ok": True, "url": url})
    monkeypatch.setattr(dirs, "open_claude", lambda path, url, document_id, prompt: {"ok": True})
    monkeypatch.setattr(dirs, "launch_all", lambda path, url, document_id, prompt: {"ok": True, "steps": []})
    monkeypatch.setattr(dirs, "launch_status", lambda: {"code": {}, "extension": {}})
    monkeypatch.setattr(dirs, "install_helper", lambda: {"ok": True})

    client = TestClient(create_app())
    assert client.get("/api/launch/status").status_code == 200
    assert client.post("/api/launch/vscode", json={"path": "/tmp"}).status_code == 200
    assert client.post("/api/launch/browser", json={"url": "https://example.com"}).status_code == 200
    assert (
        client.post(
            "/api/launch/claude",
            json={"path": "/tmp", "url": "https://example.com", "document_id": "d"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/launch/all",
            json={"path": "/tmp", "url": "https://example.com", "document_id": "d"},
        ).status_code
        == 200
    )
    assert client.post("/api/launch/helper").status_code == 200


def test_browser_rejects_bad_url():
    client = TestClient(create_app())
    response = client.post("/api/launch/browser", json={"url": "file:///etc/passwd"})
    assert response.status_code == 400


def test_mcp_endpoints(monkeypatch):
    monkeypatch.setattr(
        dirs, "user_mcp_status", lambda: {"installed": False, "server": None, "path": "/x", "exists": True}
    )
    monkeypatch.setattr(dirs, "install_user_mcp", lambda: {"installed": True, "server": {}})
    monkeypatch.setattr(dirs, "remove_user_mcp", lambda: {"installed": False, "server": None})
    monkeypatch.setattr(dirs, "test_user_mcp", lambda path="": {"ok": True, "output": "gdocs-bridge"})

    client = TestClient(create_app())
    assert client.get("/api/mcp/user").json()["installed"] is False
    assert client.post("/api/mcp/user").json()["installed"] is True
    assert client.delete("/api/mcp/user").json()["installed"] is False
    assert client.get("/api/mcp/test").json()["ok"] is True
