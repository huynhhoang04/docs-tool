"""Minimal Google Docs v1 client over REST."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from . import google_auth

API_BASE = "https://docs.googleapis.com/v1"


class GoogleAPIError(RuntimeError):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status if 400 <= int(status) < 600 else 502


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


def get_document(document_id: str) -> Dict[str, Any]:
    payload = request("GET", f"{API_BASE}/documents/{document_id}")
    return payload if isinstance(payload, dict) else {}


def batch_update(document_id: str, requests: List[Dict[str, Any]]) -> Dict[str, Any]:
    payload = request(
        "POST",
        f"{API_BASE}/documents/{document_id}:batchUpdate",
        body={"requests": requests},
    )
    return payload if isinstance(payload, dict) else {}
