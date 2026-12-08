from fastapi.testclient import TestClient

from docs_tool import routes
from docs_tool.app import create_app


def test_health_is_public():
    client = TestClient(create_app())
    payload = client.get("/health").json()
    assert payload == {"ok": True, "api_version": 2}


def test_settings_reports_unconfigured_google():
    client = TestClient(create_app())
    payload = client.get("/api/settings").json()
    assert payload["api_version"] == 2
    assert payload["google"]["connected"] is False
    assert payload["google"]["client_configured"] is False
    assert payload["ui"]["doc_view"] in ("drive", "rendered")


def test_auth_start_requires_client_credentials():
    client = TestClient(create_app())
    response = client.post("/api/auth/start")
    assert response.status_code == 400
    assert "client" in response.json()["detail"].lower()


def test_callback_without_state_fails_cleanly():
    client = TestClient(create_app())
    response = client.get("/oauth/callback", params={"code": "x", "state": "nope"})
    assert response.status_code == 400
    assert "expired" in response.text.lower() or "sign-in" in response.text.lower()


def test_docs_list(monkeypatch):
    client = TestClient(create_app())
    monkeypatch.setattr(
        routes.service,
        "list_documents",
        lambda **kwargs: {"documents": [{"id": "1", "name": "Doc"}], "next_page_token": ""},
    )
    payload = client.get("/api/docs", params={"query": "x"}).json()
    assert payload["documents"][0]["name"] == "Doc"


def test_view_endpoint_returns_agent_text(monkeypatch):
    class FakeView:
        document_id = "doc-1"
        title = "Report"
        revision = "rev-1"

    client = TestClient(create_app())
    monkeypatch.setattr(routes.service, "_agent_view", lambda document_id: FakeView())
    monkeypatch.setattr(routes.service, "read_text", lambda document_id, target=None, rows=40: "«Report» rev rev-1")
    payload = client.get("/api/docs/doc-1/view").json()
    assert payload["document_id"] == "doc-1"
    assert payload["title"] == "Report"
    assert payload["revision_id"] == "rev-1"
    assert payload["text"].startswith("«Report»")


def test_tool_token_is_enforced(monkeypatch):
    monkeypatch.setenv("KEY_ROUTER_TOOL_TOKEN", "secret")
    client = TestClient(create_app())
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-Tool-Token": "secret"}).status_code == 200
    assert client.get("/api/status", params={"token": "secret"}).status_code == 200
    assert client.get("/health").status_code == 200
