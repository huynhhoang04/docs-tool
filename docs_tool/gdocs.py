"""Minimal Google Docs v1 client over REST."""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

from . import google_auth

API_BASE = "https://docs.googleapis.com/v1"

# Reading the same document repeatedly is the dominant cost of a task: Google
# returns the whole JSON on every GET. Reads reuse a short-lived copy; writes
# invalidate it. Writes always fetch fresh so a lost update is impossible.
CACHE_TTL = float(os.environ.get("DOCS_TOOL_CACHE_TTL", "15"))

_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
_cache_guard = threading.Lock()


class GoogleAPIError(RuntimeError):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status if 400 <= int(status) < 600 else 502


class RevisionMismatch(GoogleAPIError):
    def __init__(self, message: str) -> None:
        super().__init__(message, 409)


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except Exception:
        return f"Google Docs API returned {response.status_code}"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str):
            return error
    return f"Google Docs API returned {response.status_code}"


def request(
    method: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    raw: bool = False,
) -> Any:
    token = google_auth.access_token()
    for attempt in range(2):
        with httpx.Client(timeout=60.0, transport=google_auth.TRANSPORT) as client:
            response = client.request(
                method,
                url,
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code == 401 and attempt == 0:
            token = google_auth.access_token(force_refresh=True)
            continue
        if response.status_code >= 400:
            raise GoogleAPIError(_error_message(response), response.status_code)
        if raw:
            return response.content
        try:
            return response.json()
        except Exception:
            return {}
    raise GoogleAPIError("Google Docs API request failed", 502)


def get_document(document_id: str, refresh: bool = False) -> Dict[str, Any]:
    if not refresh and CACHE_TTL > 0:
        with _cache_guard:
            entry = _cache.get(document_id)
        if entry and time.time() - entry[0] <= CACHE_TTL:
            return entry[1]
    payload = request("GET", f"{API_BASE}/documents/{document_id}")
    doc = payload if isinstance(payload, dict) else {}
    if CACHE_TTL > 0 and doc:
        with _cache_guard:
            _cache[document_id] = (time.time(), doc)
    return doc


def remember(document_id: str, doc: Dict[str, Any]) -> None:
    if CACHE_TTL > 0 and doc:
        with _cache_guard:
            _cache[document_id] = (time.time(), doc)


def forget(document_id: str) -> None:
    with _cache_guard:
        _cache.pop(document_id, None)


def clear_cache() -> None:
    with _cache_guard:
        _cache.clear()


def batch_update(
    document_id: str,
    requests: List[Dict[str, Any]],
    required_revision_id: Optional[str] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {"requests": requests}
    if required_revision_id:
        body["writeControl"] = {"requiredRevisionId": required_revision_id}
    try:
        payload = request(
            "POST",
            f"{API_BASE}/documents/{document_id}:batchUpdate",
            body=body,
        )
    except GoogleAPIError as exc:
        message = str(exc)
        if required_revision_id and "revision" in message.lower():
            raise RevisionMismatch(
                f"Document changed since it was read (revision {required_revision_id}). "
                "Read it again and retry with the new revision."
            ) from exc
        raise
    forget(document_id)
    return payload if isinstance(payload, dict) else {}


def revision_from_response(payload: Dict[str, Any]) -> str:
    control = payload.get("writeControl") if isinstance(payload, dict) else None
    if isinstance(control, dict):
        revision = control.get("requiredRevisionId")
        if isinstance(revision, str) and revision:
            return revision
    return ""
