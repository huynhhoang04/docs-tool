"""HTTP API for the Google Docs bridge."""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import google_auth, keyrouter, ops, state, terminal

API_VERSION = 1
router = APIRouter()
service = ops.ops


class GoogleClientIn(BaseModel):
    client_id: str
    client_secret: str = ""


class SettingsIn(BaseModel):
    ui: Optional[Dict[str, Any]] = None
    exports_dir: Optional[str] = None


class CreateDocIn(BaseModel):
    title: str
    markdown: str = ""
    folder_id: str = ""


class MarkdownIn(BaseModel):
    markdown: str
    anchor: Any = None
    expected_revision_id: Optional[str] = None
    dry_run: bool = False
    verify: bool = True


class ReplaceIn(BaseModel):
    find: str
    replace: str = ""
    all: bool = True
    match_case: bool = False
    expected_revision_id: Optional[str] = None
    dry_run: bool = False
    verify: bool = True


class FormatIn(BaseModel):
    start: int
    end: int
    style: Dict[str, Any]
    expected_revision_id: Optional[str] = None
    dry_run: bool = False


class DeleteIn(BaseModel):
    start: int
    end: int
    expected_revision_id: Optional[str] = None
    dry_run: bool = False


class BatchIn(BaseModel):
    requests: List[Dict[str, Any]] = Field(default_factory=list)
    expected_revision_id: Optional[str] = None
    dry_run: bool = False


class ExportIn(BaseModel):
    format: str = "docx"


def _settings_payload() -> Dict[str, Any]:
    saved = state.load_state()
    config = google_auth.client_config()
    return {
        "api_version": API_VERSION,
        "ui": saved["ui"],
        "exports_dir": saved["exports_dir"],
        "google": {
            **google_auth.status(),
            "client_id": config["client_id"],
            "client_secret_masked": keyrouter.mask(config["client_secret"]),
            "client_secret_set": bool(config["client_secret"]),
        },
        "managed": keyrouter.managed(),
        "terminal": {
            "claude_available": terminal.claude_available(),
            "mcp_config_path": str(terminal.mcp_config_path()),
            "mcp_config": terminal.mcp_config(),
        },
        "paths": {
            "data": str(state.state_dir()),
            "exports": str(service._exports_dir()),
        },
    }


@router.get("/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "api_version": API_VERSION}


@router.get("/api/status")
def status() -> Dict[str, Any]:
    return {
        "api_version": API_VERSION,
        "google": google_auth.status(),
        "managed": keyrouter.managed(),
        "terminal": {"claude_available": terminal.claude_available()},
    }


@router.get("/api/settings")
def get_settings() -> Dict[str, Any]:
    return _settings_payload()


@router.put("/api/settings")
def update_settings(body: SettingsIn) -> Dict[str, Any]:
    updates: Dict[str, Any] = {}
    if body.ui is not None:
        updates["ui"] = body.ui
    if body.exports_dir is not None:
        updates["exports_dir"] = body.exports_dir.strip()
    if updates:
        state.update_state(**updates)
    return _settings_payload()


@router.put("/api/settings/google-client")
def save_google_client(body: GoogleClientIn) -> Dict[str, Any]:
    if not body.client_id.strip():
        raise google_auth.AuthError("client_id is required")
    existing = google_auth.client_config()
    secret = body.client_secret.strip() or existing.get("client_secret", "")
    if not secret:
        raise google_auth.AuthError("client_secret is required the first time")
    google_auth.save_client_config(body.client_id, secret)
    return _settings_payload()


@router.delete("/api/settings/google-client")
def remove_google_client() -> Dict[str, Any]:
    google_auth.clear_client_config()
    google_auth.clear_token()
    return _settings_payload()


@router.post("/api/auth/start")
def auth_start(request: Request) -> Dict[str, Any]:
    base = str(request.base_url).rstrip("/")
    redirect_uri = f"{base}/oauth/callback"
    started = google_auth.start_auth(redirect_uri)
    return {"auth_url": started["auth_url"], "redirect_uri": redirect_uri}


@router.get("/api/auth/status")
def auth_status() -> Dict[str, Any]:
    return google_auth.status()


@router.post("/api/auth/disconnect")
def auth_disconnect() -> Dict[str, Any]:
    google_auth.revoke()
    return {"ok": True, "google": google_auth.status()}


def _callback_page(ok: bool, message: str) -> str:
    safe = html.escape(message)
    state_text = "connected" if ok else "failed"
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Google Docs bridge</title>
<style>
body {{ background:#0a0a0b; color:#fafafa; font-family:Inter,system-ui,sans-serif;
       display:flex; align-items:center; justify-content:center; height:100vh; margin:0; }}
.box {{ background:#141415; border:1px solid #262629; border-radius:12px; padding:28px 32px; max-width:440px; }}
h1 {{ font-size:16px; margin:0 0 8px; color:{'#22c55e' if ok else '#ef4444'}; }}
p {{ color:#a1a1aa; font-size:13px; line-height:1.6; margin:0; word-break:break-word; }}
</style></head>
<body><div class="box"><h1>Google {state_text}</h1><p>{safe}</p>
<p style="margin-top:12px">You can close this tab.</p></div>
<script>
try {{ window.opener && window.opener.postMessage({{type:'docs-tool-auth', ok:{str(ok).lower()}}}, '*'); }} catch (e) {{}}
if ({str(ok).lower()}) {{ setTimeout(function(){{ window.close(); }}, 1200); }}
</script></body></html>"""


@router.get("/oauth/callback", response_class=HTMLResponse)
def oauth_callback(code: str = "", state: str = "", error: str = "") -> HTMLResponse:
    if error:
        return HTMLResponse(_callback_page(False, f"Google returned: {error}"), status_code=400)
    if not code or not state:
        return HTMLResponse(_callback_page(False, "The callback is missing its code or state."), status_code=400)
    try:
        result = google_auth.finish_auth(code, state)
    except Exception as exc:
        return HTMLResponse(_callback_page(False, str(exc)), status_code=400)
    return HTMLResponse(_callback_page(True, result.get("email", "Signed in.")))


# ------------------------------------------------------------------- docs

@router.get("/api/docs")
def list_documents(query: str = "", limit: int = 25) -> Dict[str, Any]:
    return service.list_documents(query=query, limit=limit)


@router.post("/api/docs")
def create_document(body: CreateDocIn) -> Dict[str, Any]:
    return service.create_document(body.title, markdown=body.markdown, folder_id=body.folder_id)


@router.get("/api/docs/{document_id}")
def get_document(
    document_id: str,
    format: str = "markdown",
    start: Optional[int] = None,
    end: Optional[int] = None,
    max_chars: int = ops.MAX_READ_CHARS,
) -> Dict[str, Any]:
    return service.get_document(document_id, fmt=format, start=start, end=end, max_chars=max_chars)


@router.get("/api/docs/{document_id}/outline")
def get_outline(document_id: str) -> Dict[str, Any]:
    return service.get_outline(document_id)


@router.get("/api/docs/{document_id}/render")
def render_document(document_id: str) -> Dict[str, Any]:
    return service.render_html(document_id)


@router.get("/api/docs/{document_id}/revision")
def document_revision(document_id: str) -> Dict[str, Any]:
    return service.revision(document_id)


@router.post("/api/docs/{document_id}/append")
def append_markdown(document_id: str, body: MarkdownIn) -> Dict[str, Any]:
    return service.append_markdown(
        document_id,
        body.markdown,
        anchor=body.anchor,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
        verify=body.verify,
    )


@router.post("/api/docs/{document_id}/insert")
def insert_markdown(document_id: str, body: MarkdownIn) -> Dict[str, Any]:
    return service.insert_markdown(
        document_id,
        body.markdown,
        anchor=body.anchor,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
        verify=body.verify,
    )


@router.post("/api/docs/{document_id}/replace")
def replace_text(document_id: str, body: ReplaceIn) -> Dict[str, Any]:
    return service.replace_text(
        document_id,
        body.find,
        body.replace,
        replace_all=body.all,
        match_case=body.match_case,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
        verify=body.verify,
    )


@router.post("/api/docs/{document_id}/format")
def format_range(document_id: str, body: FormatIn) -> Dict[str, Any]:
    return service.format_range(
        document_id,
        body.start,
        body.end,
        body.style,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
    )


@router.post("/api/docs/{document_id}/delete")
def delete_range(document_id: str, body: DeleteIn) -> Dict[str, Any]:
    return service.delete_range(
        document_id,
        body.start,
        body.end,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
    )


@router.post("/api/docs/{document_id}/batch")
def batch_update(document_id: str, body: BatchIn) -> Dict[str, Any]:
    return service.batch_update(
        document_id,
        body.requests,
        expected_revision_id=body.expected_revision_id,
        dry_run=body.dry_run,
    )


@router.post("/api/docs/{document_id}/export")
def export_document(document_id: str, body: ExportIn) -> Dict[str, Any]:
    return service.export_document(document_id, fmt=body.format)


# --------------------------------------------------------------- terminal

@router.get("/api/terminal/config")
def terminal_config() -> Dict[str, Any]:
    saved = state.load_state()
    return {
        "command": saved["ui"]["terminal_command"],
        "cwd": saved["ui"]["terminal_cwd"],
        "claude_available": terminal.claude_available(),
        "claude_argv": terminal.command_spec(saved["ui"]["terminal_command"], saved["ui"]["auto_approve_docs"]),
        "mcp_config_path": str(terminal.mcp_config_path()),
        "mcp_config": terminal.mcp_config(),
        "sessions": terminal.list_sessions(),
    }


@router.get("/api/terminal/sessions")
def terminal_sessions() -> Dict[str, Any]:
    return {"sessions": terminal.list_sessions()}


@router.post("/api/terminal/stop")
def terminal_stop() -> Dict[str, Any]:
    terminal.stop_all()
    return {"ok": True, "sessions": terminal.list_sessions()}
