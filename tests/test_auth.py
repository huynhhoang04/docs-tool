import time

import httpx
import pytest

from docs_tool import gdocs, google_auth

from conftest import load_doc


def _future_token():
    google_auth.save_token(
        {"access_token": "access", "refresh_token": "refresh", "expires_at": time.time() + 3600}
    )


def test_start_auth_requires_client():
    with pytest.raises(google_auth.AuthError):
        google_auth.start_auth("http://127.0.0.1:9110/oauth/callback")


def test_start_auth_builds_pkce_url():
    google_auth.save_client_config("client-id", "client-secret")
    started = google_auth.start_auth("http://127.0.0.1:9110/oauth/callback")
    url = started["auth_url"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "code_challenge_method=S256" in url
    assert "access_type=offline" in url
    assert "scope=" in url
    assert started["state"]


def test_finish_auth_stores_refresh_token_and_email():
    google_auth.save_client_config("client-id", "client-secret")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com" and request.url.path == "/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "at",
                    "refresh_token": "rt",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": "a b",
                },
            )
        if request.url.host == "www.googleapis.com" and request.url.path == "/oauth2/v3/userinfo":
            return httpx.Response(200, json={"email": "me@example.com"})
        return httpx.Response(404)

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    started = google_auth.start_auth("http://127.0.0.1:9110/oauth/callback")
    result = google_auth.finish_auth("the-code", started["state"])
    assert result["email"] == "me@example.com"
    token = google_auth.load_token()
    assert token["refresh_token"] == "rt"
    assert token["access_token"] == "at"
    assert google_auth.connected() is True


def test_access_token_refreshes_when_expired():
    google_auth.save_client_config("client-id", "client-secret")
    google_auth.save_token({"access_token": "old", "refresh_token": "rt", "expires_at": time.time() - 10})

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/token"
        return httpx.Response(
            200,
            json={"access_token": "fresh", "expires_in": 3600, "token_type": "Bearer", "scope": "a"},
        )

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    assert google_auth.access_token() == "fresh"
    assert google_auth.load_token()["access_token"] == "fresh"
    assert google_auth.load_token()["refresh_token"] == "rt"


def test_not_connected_without_token():
    with pytest.raises(google_auth.NotConnected):
        google_auth.access_token()


def test_docs_client_uses_bearer_and_raises_api_message():
    _future_token()
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/documents/doc-1"):
            return httpx.Response(200, json={"documentId": "doc-1", "title": "T"})
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    assert gdocs.get_document("doc-1")["documentId"] == "doc-1"
    assert seen[0].headers["authorization"] == "Bearer access"
    with pytest.raises(gdocs.GoogleAPIError) as caught:
        gdocs.batch_update("doc-1", [{"insertText": {}}])
    assert "bad request" in str(caught.value)
    assert caught.value.status == 400


def test_docs_client_retries_once_on_401():
    _future_token()
    calls = {"get": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(
                200,
                json={"access_token": "new", "expires_in": 3600, "token_type": "Bearer", "scope": "a"},
            )
        calls["get"] += 1
        if calls["get"] == 1:
            return httpx.Response(401, json={"error": {"message": "expired"}})
        return httpx.Response(200, json={"documentId": "doc-1"})

    google_auth.save_client_config("client-id", "client-secret")
    google_auth.TRANSPORT = httpx.MockTransport(handler)
    assert gdocs.get_document("doc-1")["documentId"] == "doc-1"
    assert calls["get"] == 2
