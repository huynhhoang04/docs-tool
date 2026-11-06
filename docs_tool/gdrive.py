"""Minimal Google Drive v3 client over REST."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .gdocs import GoogleAPIError, request

API_BASE = "https://www.googleapis.com/drive/v3"

DOC_MIME = "application/vnd.google-apps.document"

EXPORT_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "odt": "application/vnd.oasis.opendocument.text",
    "rtf": "application/rtf",
    "txt": "text/plain",
    "html": "text/html",
}


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def list_documents(query: str = "", limit: int = 25, page_token: str = "") -> Dict[str, Any]:
    limit = max(1, min(int(limit or 25), 100))
    drive_query = f"mimeType = '{DOC_MIME}' and trashed = false"
    if query.strip():
        term = _escape(query.strip())
        drive_query += f" and (name contains '{term}' or fullText contains '{term}')"
    params: Dict[str, Any] = {
        "q": drive_query,
        "pageSize": limit,
        "orderBy": "modifiedTime desc",
        "fields": "files(id,name,modifiedTime,webViewLink,owners(displayName,emailAddress)),nextPageToken",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    if page_token:
        params["pageToken"] = page_token
    payload = request("GET", f"{API_BASE}/files", params=params)
    files = payload.get("files") if isinstance(payload, dict) else []
    return {
        "documents": files if isinstance(files, list) else [],
        "next_page_token": payload.get("nextPageToken", "") if isinstance(payload, dict) else "",
    }


def get_file(file_id: str) -> Dict[str, Any]:
    payload = request(
        "GET",
        f"{API_BASE}/files/{file_id}",
        params={
            "fields": "id,name,mimeType,modifiedTime,webViewLink,owners(displayName,emailAddress)",
            "supportsAllDrives": "true",
        },
    )
    return payload if isinstance(payload, dict) else {}


def create_document(title: str, folder_id: str = "") -> Dict[str, Any]:
    body: Dict[str, Any] = {"name": title, "mimeType": DOC_MIME}
    if folder_id:
        body["parents"] = [folder_id]
    payload = request(
        "POST",
        f"{API_BASE}/files",
        params={"fields": "id,name,mimeType,webViewLink", "supportsAllDrives": "true"},
        body=body,
    )
    return payload if isinstance(payload, dict) else {}


def export_file(file_id: str, mime_type: str) -> bytes:
    data = request(
        "GET",
        f"{API_BASE}/files/{file_id}/export",
        params={"mimeType": mime_type, "alt": "media", "supportsAllDrives": "true"},
        raw=True,
    )
    return data if isinstance(data, (bytes, bytearray)) else b""


def download_export(file_id: str, export_format: str, out_path: Path) -> Path:
    mime = EXPORT_MIME.get(export_format)
    if not mime:
        raise GoogleAPIError(f"Unsupported export format: {export_format}", 400)
    payload = export_file(file_id, mime)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(payload)
    return out_path
