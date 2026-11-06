"""Claude Code chat runtime backed by claude-agent-sdk.

Each document workspace gets its own sessions. A ClaudeSDKClient is kept alive
for fast multi-turn chat and recreated with `resume` after an idle disconnect
or a tool restart. Images are sent as base64 content blocks; non-docs tools go
through a permission prompt in the UI.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterable, Deque, Dict, List, Optional, Set, Tuple

from . import state, workspace

UPLOAD_MAX_BYTES = 10 * 1024 * 1024
CLIENT_IDLE_SECONDS = 15 * 60
PERMISSION_TIMEOUT = 300
EVENT_LIMIT = 2000

CHAT_HINT = (
    "You are working beside a Google Doc in this workspace. Read CLAUDE.md and docs-rules.json before "
    "formatting. Use the gdocs_* tools. Always audit before changing style, use anchors instead of guessing "
    "indexes, and after every write read warnings/needs_review before reporting success. Reply in the "
    "document language unless the user asks otherwise."
)

MCP_SERVER = "gdocs-bridge"
BASE_ALLOWED = [
    "mcp__gdocs-bridge__*",
    "Read",
    "Glob",
    "Grep",
    "Write",
    "Edit",
]


class ChatError(RuntimeError):
    status = 400


def _sdk():
    try:
        import claude_agent_sdk as sdk
    except ImportError as exc:  # pragma: no cover - install-time error
        raise ChatError(
            "claude-agent-sdk is not installed. Run `pip install -r requirements.txt` and restart the tool."
        ) from exc
    return sdk


def _types():
    from claude_agent_sdk import types

    return types


async def _single(message: Dict[str, Any]) -> AsyncIterable[Dict[str, Any]]:
    yield message


def _block_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or json.dumps(item, ensure_ascii=False)))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return json.dumps(content, ensure_ascii=False)


def _image_mime(data: bytes) -> Optional[str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def uploads_dir() -> Path:
    path = state.state_dir() / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_upload(filename: str, data: bytes) -> Dict[str, Any]:
    if len(data) > UPLOAD_MAX_BYTES:
        raise ChatError(f"{filename or 'image'} is larger than 10 MB")
    mime = _image_mime(data)
    if not mime:
        raise ChatError(f"{filename or 'file'} is not a PNG, JPEG, GIF or WebP image")
    extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}[mime]
    upload_id = uuid.uuid4().hex + extension
    path = uploads_dir() / upload_id
    path.write_bytes(data)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {
        "id": upload_id,
        "name": filename or upload_id,
        "mime": mime,
        "size": len(data),
        "url": f"/api/chat/uploads/{upload_id}",
    }


def resolve_upload(upload_id: str) -> Path:
    name = Path(str(upload_id or "")).name
    if name != upload_id or not name:
        raise ChatError("Invalid upload id")
    path = (uploads_dir() / name).resolve()
    root = uploads_dir().resolve()
    if not str(path).startswith(str(root) + os.sep) or not path.is_file():
        raise ChatError("Upload not found")
    return path


def _content(text: str, image_paths: List[str]) -> Any:
    if not image_paths:
        return text
    blocks: List[Dict[str, Any]] = [{"type": "text", "text": text or "Look at the attached image."}]
    for value in image_paths:
        path = resolve_upload(Path(value).name)
        data = path.read_bytes()
        mime = _image_mime(data)
        if not mime:
            continue
        blocks.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode("ascii")},
            }
        )
    return blocks


def _ms(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value)).timestamp() * 1000)
    except Exception:
        return 0


class ChatSession:
    def __init__(
        self,
        manager: "ChatManager",
        doc_id: str,
        session_id: str,
        *,
        resume: bool,
        permission_mode: str = "acceptEdits",
        model: str = "",
    ) -> None:
        self.manager = manager
        self.doc_id = doc_id
        self.session_id = session_id
        self.workspace = workspace.workspace_dir(doc_id)
        if resume:
            try:
                sdk = _sdk()
                getter = getattr(sdk, "get_session_info", None)
                if getter is not None:
                    if getter(session_id, directory=str(self.workspace)) is None:
                        resume = False
            except Exception:
                pass
        self.resume = resume
        self.permission_mode = permission_mode or "acceptEdits"
        self.model = model or ""
        self.client: Any = None
        self.status = "idle"
        self.lock = asyncio.Lock()
        self.events: Deque[Dict[str, Any]] = deque(maxlen=EVENT_LIMIT)
        self.seq = 0
        self.subscribers: Set[asyncio.Queue] = set()
        self.allowed_always: Set[str] = set(workspace.allowed_tools(doc_id))
        self.last_active = time.time()
        self._connected_once = False

    # ---------------------------------------------------------- lifecycle

    def info(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "doc_id": self.doc_id,
            "status": self.status,
            "running": self.status == "running",
            "connected": self.client is not None,
            "permission_mode": self.permission_mode,
            "model": self.model,
        }

    async def ensure_client(self) -> None:
        if self.client is not None:
            return
        sdk = _sdk()
        options = self._options(sdk)
        client = sdk.ClaudeSDKClient(options=options)
        await client.connect()
        self.client = client
        self._connected_once = True

    def _options(self, sdk: Any) -> Any:
        attached = workspace.attached_dirs(self.doc_id)
        allowed = list(BASE_ALLOWED) + [name for name in self.allowed_always if name not in BASE_ALLOWED]
        options = sdk.ClaudeAgentOptions(
            cwd=str(self.workspace),
            mcp_servers=workspace.mcp_config(self.doc_id)["mcpServers"],
            allowed_tools=allowed,
            permission_mode=self.permission_mode,
            include_partial_messages=True,
            add_dirs=attached,
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code", "append": CHAT_HINT},
            can_use_tool=self._can_use_tool,
            env={
                "KEY_ROUTER_TOOL_DATA": str(state.state_dir()),
                "DOCS_TOOL_DATA": str(state.state_dir()),
                "DOCS_TOOL_WORKSPACE": str(self.workspace),
                "DOCS_TOOL_DOC_ID": self.doc_id,
            },
        )
        if self.resume:
            options.resume = self.session_id
        else:
            options.session_id = self.session_id
        if self.model:
            options.model = self.model
        if (self.workspace / workspace.SKILL_REL).is_file():
            options.skills = ["google-docs"]
        cli_path = os.environ.get("DOCS_TOOL_CLAUDE_CLI", "").strip()
        if cli_path:
            options.cli_path = cli_path
        return options

    async def disconnect(self) -> None:
        client = self.client
        self.client = None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def shutdown(self) -> None:
        if self.status == "running":
            await self.interrupt()
        await self.disconnect()

    # ------------------------------------------------------------- events

    async def publish(self, event: Dict[str, Any]) -> None:
        self.seq += 1
        payload = {
            **event,
            "seq": self.seq,
            "session_id": self.session_id,
            "doc_id": self.doc_id,
            "timestamp": time.time(),
        }
        self.events.append(payload)
        if payload.get("type") not in ("assistant_delta", "status"):
            try:
                workspace.append_transcript(self.doc_id, self.session_id, payload)
            except OSError:
                pass
        if payload.get("type") == "status":
            self.status = str(payload.get("status") or self.status)
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass
        self.last_active = time.time()

    def subscribe(self, last_seq: int = 0) -> Tuple[asyncio.Queue, List[Dict[str, Any]]]:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self.subscribers.add(queue)
        self.last_active = time.time()
        replay = [event for event in self.events if int(event.get("seq", 0)) > int(last_seq or 0)]
        return queue, replay

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.subscribers.discard(queue)
        self.last_active = time.time()

    # --------------------------------------------------------------- turn

    async def send(self, text: str, uploads: Optional[List[str]] = None) -> None:
        text = (text or "").strip()
        uploads = uploads or []
        if not text and not uploads:
            raise ChatError("Message is empty")
        if self.status == "running":
            raise ChatError("Claude is already answering in this session")
        async with self.lock:
            if self.status == "running":
                raise ChatError("Claude is already answering in this session")
            self.status = "running"
            self.last_active = time.time()
            if not self.events:
                existing = workspace.load_sessions(self.doc_id)
                has_title = any(item["session_id"] == self.session_id and item["title"] for item in existing)
                if not has_title:
                    workspace.upsert_session(self.doc_id, self.session_id, title=text[:70] or "Image message")

            await self.publish({"type": "user", "text": text, "images": [Path(item).name for item in uploads]})
            await self.publish({"type": "status", "status": "running"})
            try:
                await self.ensure_client()
                message = {
                    "type": "user",
                    "message": {"role": "user", "content": _content(text, uploads)},
                    "parent_tool_use_id": None,
                }
                await self.client.query(_single(message))
                async for item in self.client.receive_response():
                    await self._handle(item)
                self.resume = True
            except Exception as exc:
                await self.publish({"type": "error", "message": str(exc)})
                await self.disconnect()
            finally:
                self.last_active = time.time()
                await self.publish({"type": "status", "status": "idle"})
                await self.publish({"type": "done"})

    async def _handle(self, message: Any) -> None:
        types = _types()
        if isinstance(message, types.AssistantMessage):
            texts: List[str] = []
            for block in message.content or []:
                if isinstance(block, types.TextBlock):
                    texts.append(block.text)
                elif isinstance(block, types.ToolUseBlock):
                    await self.publish(
                        {
                            "type": "tool_use",
                            "tool_use_id": block.id,
                            "name": block.name,
                            "input": block.input,
                        }
                    )
            if texts:
                await self.publish({"type": "assistant_text", "text": "".join(texts)})
        elif isinstance(message, types.UserMessage):
            content = message.content
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, types.ToolResultBlock):
                        await self.publish(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.tool_use_id,
                                "content": _block_text(block.content),
                                "is_error": bool(block.is_error),
                            }
                        )
            elif message.tool_use_result:
                await self.publish(
                    {
                        "type": "tool_result",
                        "tool_use_id": str(message.tool_use_result.get("tool_use_id", "")),
                        "content": _block_text(message.tool_use_result.get("content")),
                        "is_error": bool(message.tool_use_result.get("is_error")),
                    }
                )
        elif isinstance(message, types.StreamEvent):
            event = message.event or {}
            if event.get("type") == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    await self.publish({"type": "assistant_delta", "text": delta["text"]})
        elif isinstance(message, types.SystemMessage):
            data = message.data or {}
            servers = data.get("mcp_servers")
            mcp = []
            if isinstance(servers, list):
                for server in servers:
                    if isinstance(server, dict):
                        mcp.append({"name": server.get("name"), "status": server.get("status")})
            await self.publish(
                {
                    "type": "system",
                    "subtype": message.subtype,
                    "model": data.get("model"),
                    "session_id": data.get("session_id"),
                    "cwd": data.get("cwd"),
                    "mcp_servers": mcp,
                }
            )
        elif isinstance(message, types.ResultMessage):
            await self.publish(
                {
                    "type": "result",
                    "subtype": message.subtype,
                    "is_error": message.is_error,
                    "result": message.result,
                    "cost_usd": message.total_cost_usd,
                    "usage": message.usage,
                    "terminal_reason": message.terminal_reason,
                    "errors": message.errors,
                    "permission_denials": message.permission_denials,
                }
            )

    async def interrupt(self) -> None:
        if self.client is not None:
            try:
                await self.client.interrupt()
            except Exception:
                pass

    async def set_permission_mode(self, mode: str) -> None:
        self.permission_mode = mode
        if self.client is not None:
            try:
                await self.client.set_permission_mode(mode)
            except Exception:
                pass

    async def set_model(self, model: str) -> None:
        self.model = model or ""
        if self.client is not None:
            try:
                await self.client.set_model(self.model or None)
            except Exception:
                pass

    # --------------------------------------------------------- permissions

    async def _can_use_tool(self, tool_name: str, input_data: Dict[str, Any], context: Any) -> Any:
        types = _types()
        if tool_name in self.allowed_always:
            return types.PermissionResultAllow(updated_input=input_data)
        if not self.subscribers:
            return types.PermissionResultDeny(
                message="No docs-tool chat is connected, so this tool call was denied. Open the chat and retry."
            )

        request_id = uuid.uuid4().hex
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.manager._pending[request_id] = {"future": future, "session": self, "tool": tool_name}
        title = getattr(context, "title", None) or f"Claude wants to use {tool_name}"
        await self.publish(
            {
                "type": "permission_request",
                "request_id": request_id,
                "tool": tool_name,
                "input": input_data,
                "title": title,
                "display_name": getattr(context, "display_name", None),
                "description": getattr(context, "description", None),
            }
        )
        try:
            decision = await asyncio.wait_for(future, timeout=PERMISSION_TIMEOUT)
        except asyncio.TimeoutError:
            decision = {"allow": False, "always": False}
        finally:
            self.manager._pending.pop(request_id, None)

        if decision.get("always"):
            self.allowed_always.add(tool_name)
            workspace.add_allowed_tool(self.doc_id, tool_name)
        await self.publish(
            {
                "type": "permission_resolved",
                "request_id": request_id,
                "allow": bool(decision.get("allow")),
                "always": bool(decision.get("always")),
            }
        )
        if decision.get("allow"):
            return types.PermissionResultAllow(updated_input=input_data)
        return types.PermissionResultDeny(message="The user denied this tool call.")


class ChatManager:
    def __init__(self) -> None:
        self.sessions: Dict[str, ChatSession] = {}
        self._pending: Dict[str, Dict[str, Any]] = {}
        self.tasks: Set[asyncio.Task] = set()

    def spawn(self, coro: Any) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def get(self, doc_id: str, session_id: str) -> ChatSession:
        session = self.sessions.get(session_id)
        if session is not None:
            return session
        workspace.ensure_workspace(doc_id)
        settings = state.load_state()["ui"]
        session = ChatSession(
            self,
            doc_id,
            session_id,
            resume=True,
            permission_mode=settings.get("permission_mode", "acceptEdits"),
            model=settings.get("chat_model", ""),
        )
        self.sessions[session_id] = session
        workspace.upsert_session(doc_id, session_id)
        return session

    def create(self, doc_id: str, title: str = "") -> ChatSession:
        workspace.ensure_workspace(doc_id)
        settings = state.load_state()["ui"]
        session_id = str(uuid.uuid4())
        workspace.upsert_session(doc_id, session_id, title=title)
        session = ChatSession(
            self,
            doc_id,
            session_id,
            resume=False,
            permission_mode=settings.get("permission_mode", "acceptEdits"),
            model=settings.get("chat_model", ""),
        )
        self.sessions[session_id] = session
        return session

    def list_sessions(self, doc_id: str) -> List[Dict[str, Any]]:
        workspace.ensure_workspace(doc_id)
        meta = {item["session_id"]: item for item in workspace.load_sessions(doc_id)}
        merged: Dict[str, Dict[str, Any]] = {}

        try:
            sdk = _sdk()
            for info in sdk.list_sessions(directory=workspace.workspace_path(doc_id), limit=100):
                session_id = info.session_id
                item = meta.get(session_id, {})
                merged[session_id] = {
                    "session_id": session_id,
                    "title": item.get("title") or info.custom_title or info.summary or info.first_prompt or "Session",
                    "summary": info.summary or "",
                    "first_prompt": info.first_prompt or "",
                    "last_modified": info.last_modified or 0,
                    "created_at": info.created_at or 0,
                    "doc_id": doc_id,
                }
        except Exception:
            pass

        for session_id, item in meta.items():
            if session_id in merged:
                continue
            merged[session_id] = {
                "session_id": session_id,
                "title": item.get("title") or "Session",
                "summary": item.get("title") or "",
                "first_prompt": "",
                "last_modified": _ms(item.get("last_used_at") or item.get("created_at")),
                "created_at": _ms(item.get("created_at")),
                "doc_id": doc_id,
            }

        sessions = list(merged.values())
        sessions.sort(key=lambda item: item.get("last_modified") or 0, reverse=True)
        return sessions

    def history(self, doc_id: str, session_id: str) -> List[Dict[str, Any]]:
        return workspace.load_transcript(doc_id, session_id)

    def rename(self, doc_id: str, session_id: str, title: str) -> Dict[str, Any]:
        title = (title or "").strip()
        if not title:
            raise ChatError("title is required")
        try:
            sdk = _sdk()
            sdk.rename_session(session_id, title, directory=workspace.workspace_path(doc_id))
        except Exception:
            pass
        entry = workspace.upsert_session(doc_id, session_id, title=title)
        session = self.sessions.get(session_id)
        if session is not None:
            session.last_active = time.time()
        return entry

    def resolve_permission(self, request_id: str, allow: bool, always: bool = False) -> bool:
        entry = self._pending.get(request_id)
        if not entry:
            return False
        future = entry.get("future")
        if future is None or future.done():
            return False
        future.set_result({"allow": bool(allow), "always": bool(always)})
        return True

    def info(self, session_id: str) -> Optional[Dict[str, Any]]:
        session = self.sessions.get(session_id)
        return session.info() if session is not None else None

    async def sweep(self) -> None:
        now = time.time()
        for session in list(self.sessions.values()):
            if session.status == "idle" and session.client is not None:
                if now - session.last_active > CLIENT_IDLE_SECONDS:
                    await session.disconnect()

    async def shutdown(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        self.tasks.clear()
        for session in list(self.sessions.values()):
            await session.shutdown()


manager = ChatManager()
