import time

import httpx

from docs_tool import gdrive, google_auth


def _token():
    google_auth.save_token({"access_token": "access", "expires_at": time.time() + 3600})


def test_list_documents_builds_drive_query():
    _token()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["params"] = dict(request.url.params)
        return httpx.Response(
            200,
            json={"files": [{"id": "1", "name": "Spec"}, {"id": "2", "name": "Notes"}], "nextPageToken": "next"},
        )

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    result = gdrive.list_documents(query="spec", limit=5)
    assert [item["name"] for item in result["documents"]] == ["Spec", "Notes"]
    assert result["next_page_token"] == "next"
    assert seen["params"]["pageSize"] == "5"
    assert "application/vnd.google-apps.document" in seen["params"]["q"]
    assert "name contains 'spec'" in seen["params"]["q"]
    assert seen["params"]["supportsAllDrives"] == "true"


def test_query_is_escaped():
    _token()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["q"] = request.url.params["q"]
        return httpx.Response(200, json={"files": []})

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    gdrive.list_documents(query="O'Brien", limit=1)
    assert "O\\'Brien" in seen["q"]


def test_create_document_posts_metadata():
    _token()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"id": "new", "name": "New doc", "webViewLink": "https://x"})

    google_auth.TRANSPORT = httpx.MockTransport(handler)
    result = gdrive.create_document("New doc")
    assert result["id"] == "new"
    assert seen["method"] == "POST"
    assert "application/vnd.google-apps.document" in seen["body"]
