"""Chat HTTP + WebSocket surface for the Claude Code panel."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import chat, state, terminal, workspace

router = APIRouter()


class NewSessionIn(BaseModel):
    doc_id: str
    title: str = ""


class RenameSessionIn(BaseModel):
    doc_id: str
    title: str


class PermissionIn(BaseModel):
    request_id: str
    allow: bool
    always: bool = False


class InterruptIn(BaseModel):
    doc_id: str
    session_id: str


class ModeIn(BaseModel):
    doc_id: str
    session_id: str
    mode: str


class ModelIn(BaseModel):
    doc_id: str
    session_id: str
    model: str = ""


def _token() -> str:
    return os.environ.get("KEY_ROUTER_TOOL_TOKEN", "")


def _sdk_available() -> bool:
    try:
        import claude_agent_sdk  # noqa: F401

        return True
    except Exception:
        return False


@router.get("/api/chat/config")
def chat_config() -> Dict[str, Any]:
    saved = state.load_state()["ui"]
    return {
        "claude_available": terminal.claude_available(),
        "sdk_available": _sdk_available(),
        "model": saved.get("chat_model", ""),
        "permission_mode": saved.get("permission_mode", "acceptEdits"),
        "permission_modes": ["default", "acceptEdits", "plan", "dontAsk", "bypassPermissions"],
        "allowed_tools": chat.BASE_ALLOWED,
        "mcp_server": chat.MCP_SERVER,
    }


@router.get("/api/chat/sessions")
def list_sessions(doc_id: str) -> Dict[str, Any]:
    if not doc_id:
        raise HTTPException(status_code=400, detail="doc_id is required")
    return {
        "doc_id": doc_id,
        "workspace": workspace.workspace_path(doc_id),
        "sessions": chat.manager.list_sessions(doc_id),
    }


@router.post("/api/chat/sessions")
async def create_session(body: NewSessionIn) -> Dict[str, Any]:
    if not body.doc_id:
        raise HTTPException(status_code=400, detail="doc_id is required")
    session = chat.manager.create(body.doc_id, title=body.title)
    return {"session": session.info(), "workspace": workspace.workspace_path(body.doc_id)}


@router.patch("/api/chat/sessions/{session_id}")
def rename_session(session_id: str, body: RenameSessionIn) -> Dict[str, Any]:
    try:
        entry = chat.manager.rename(body.doc_id, session_id, body.title)
    except chat.ChatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"session": entry}


@router.get("/api/chat/sessions/{session_id}/messages")
def session_messages(session_id: str, doc_id: str) -> Dict[str, Any]:
    if not doc_id:
        raise HTTPException(status_code=400, detail="doc_id is required")
    return {
        "session_id": session_id,
        "doc_id": doc_id,
        "messages": chat.manager.history(doc_id, session_id),
    }


@router.post("/api/chat/permission")
def permission(body: PermissionIn) -> Dict[str, Any]:
    resolved = chat.manager.resolve_permission(body.request_id, body.allow, body.always)
    return {"ok": resolved}


@router.post("/api/chat/interrupt")
async def interrupt(body: InterruptIn) -> Dict[str, Any]:
    session = chat.manager.get(body.doc_id, body.session_id)
    await session.interrupt()
    return {"ok": True}


@router.post("/api/chat/mode")
async def set_mode(body: ModeIn) -> Dict[str, Any]:
    session = chat.manager.get(body.doc_id, body.session_id)
    await session.set_permission_mode(body.mode)
    return {"ok": True, "mode": body.mode}


@router.post("/api/chat/model")
async def set_model(body: ModelIn) -> Dict[str, Any]:
    session = chat.manager.get(body.doc_id, body.session_id)
    await session.set_model(body.model)
    return {"ok": True, "model": body.model}


@router.post("/api/chat/upload")
async def upload(request: Request) -> Dict[str, Any]:
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > chat.UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=413, detail="image is larger than 10 MB")
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="empty upload")
    filename = request.headers.get("x-filename", "image")
    try:
        result = chat.save_upload(filename, data)
    except chat.ChatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    token = _token()
    suffix = f"?token={token}" if token else ""
    result["url"] = f"/api/chat/uploads/{result['id']}{suffix}"
    return result


@router.get("/api/chat/uploads/{upload_id}")
def get_upload(upload_id: str):
    try:
        path = chat.resolve_upload(upload_id)
    except chat.ChatError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path)


def _token_ok(token: str) -> bool:
    expected = _token()
    return not expected or token == expected


@router.websocket("/ws/chat")
async def chat_socket(
    websocket: WebSocket,
    token: str = "",
    doc_id: str = "",
    session_id: str = "",
    last_seq: int = 0,
) -> None:
    if not _token_ok(token):
        await websocket.close(code=4401)
        return
    if not doc_id or not session_id:
        await websocket.close(code=4400)
        return

    await websocket.accept()
    session = chat.manager.get(doc_id, session_id)
    queue, replay = session.subscribe(last_seq)
    await websocket.send_json(
        {
            "type": "subscribed",
            "session_id": session_id,
            "doc_id": doc_id,
            "status": session.status,
            "last_seq": session.seq,
            "replay": len(replay),
        }
    )
    for event in replay:
        await websocket.send_json(event)

    async def pump() -> None:
        try:
            while True:
                event = await queue.get()
                await websocket.send_json(event)
        except Exception:
            return

    async def run_send(text: str, images: List[str]) -> None:
        try:
            await session.send(text, images)
        except chat.ChatError as exc:
            await session.publish({"type": "error", "message": str(exc)})
            await session.publish({"type": "done"})
        except Exception as exc:
            await session.publish({"type": "error", "message": str(exc)})
            await session.publish({"type": "done"})

    pump_task = asyncio.create_task(pump())

    try:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                continue
            kind = message.get("type")
            if kind == "send":
                text = str(message.get("text") or "")
                images = message.get("images") or []
                if not isinstance(images, list):
                    images = []
                chat.manager.spawn(run_send(text, [str(item) for item in images]))
            elif kind == "interrupt":
                await session.interrupt()
            elif kind == "permission":
                chat.manager.resolve_permission(
                    str(message.get("request_id", "")),
                    bool(message.get("allow")),
                    bool(message.get("always")),
                )
            elif kind == "set_mode":
                await session.set_permission_mode(str(message.get("mode") or "acceptEdits"))
            elif kind == "set_model":
                await session.set_model(str(message.get("model") or ""))
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        session.unsubscribe(queue)
        pump_task.cancel()
        try:
            await pump_task
        except (asyncio.CancelledError, Exception):
            pass
