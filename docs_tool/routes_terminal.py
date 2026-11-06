"""WebSocket bridge between xterm.js and the PTY sessions."""
from __future__ import annotations

import asyncio
import codecs
import os
from typing import Any, Dict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from . import state, terminal

router = APIRouter()


def _token_ok(token: str) -> bool:
    expected = os.environ.get("KEY_ROUTER_TOOL_TOKEN", "")
    return not expected or token == expected


@router.websocket("/ws/terminal")
async def terminal_socket(
    websocket: WebSocket,
    token: str = "",
    session: str = "main",
    cols: int = 120,
    rows: int = 32,
) -> None:
    if not _token_ok(token):
        await websocket.close(code=4401)
        return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    terminal.reap_detached()
    current = terminal.get_session(session, loop)
    queue = current.attach()

    async def send(payload: Dict[str, Any]) -> None:
        await websocket.send_json(payload)

    await send({"type": "status", "state": "running" if current.running else "stopped", "session": current.name})
    snapshot = current.snapshot()
    if snapshot:
        await send({"type": "output", "data": snapshot.decode("utf-8", "replace")})
    if current.exit_code is not None and not current.running:
        await send({"type": "exit", "code": current.exit_code})

    async def pump() -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                kind, payload = await queue.get()
                if kind == "output":
                    text = decoder.decode(payload)
                    if text:
                        await send({"type": "output", "data": text})
                elif kind == "exit":
                    await send({"type": "exit", "code": payload})
                    return
        except Exception:
            return

    pump_task = asyncio.create_task(pump())

    try:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                continue
            kind = message.get("type")

            if kind == "init":
                if current.running:
                    await send({"type": "status", "state": "running", "session": current.name})
                    continue
                saved = state.load_state()["ui"]
                try:
                    cwd = terminal.allowed_cwd(str(message.get("cwd") or ""), saved["terminal_cwd"])
                    command = message.get("command") or saved["terminal_command"]
                    spec = terminal.command_spec(command, bool(message.get("autoApprove", saved["auto_approve_docs"])))
                    current.start(spec["argv"], cwd, message.get("cols", cols), message.get("rows", rows))
                except Exception as exc:
                    await send({"type": "error", "message": str(exc)})
                    await send({"type": "status", "state": "stopped", "session": current.name})
                    continue
                await send(
                    {
                        "type": "started",
                        "session": current.name,
                        "command": spec["command"],
                        "fallback": spec["fallback"],
                        "message": spec["message"],
                        "cwd": str(cwd),
                        "pid": current.proc.pid if current.proc is not None else None,
                    }
                )
                await send({"type": "status", "state": "running", "session": current.name})
            elif kind == "input":
                try:
                    current.write(str(message.get("data", "")))
                except Exception as exc:
                    await send({"type": "error", "message": str(exc)})
            elif kind == "resize":
                current.resize(int(message.get("cols", cols)), int(message.get("rows", rows)))
            elif kind == "restart":
                current.stop(quiet=True)
                saved = state.load_state()["ui"]
                try:
                    cwd = terminal.allowed_cwd(str(message.get("cwd") or ""), saved["terminal_cwd"])
                    command = message.get("command") or saved["terminal_command"]
                    spec = terminal.command_spec(command, bool(message.get("autoApprove", saved["auto_approve_docs"])))
                    current.start(spec["argv"], cwd, message.get("cols", cols), message.get("rows", rows))
                except Exception as exc:
                    await send({"type": "error", "message": str(exc)})
                    await send({"type": "status", "state": "stopped", "session": current.name})
                    continue
                await send(
                    {
                        "type": "started",
                        "session": current.name,
                        "command": spec["command"],
                        "fallback": spec["fallback"],
                        "message": spec["message"],
                        "cwd": str(cwd),
                        "pid": current.proc.pid if current.proc is not None else None,
                    }
                )
                await send({"type": "status", "state": "running", "session": current.name})
            elif kind == "stop":
                current.stop()
                await send({"type": "status", "state": "stopped", "session": current.name})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        current.detach(queue)
        pump_task.cancel()
        try:
            await pump_task
        except (asyncio.CancelledError, Exception):
            pass
