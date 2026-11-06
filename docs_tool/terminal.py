"""PTY-backed terminal sessions for the Claude Code pane (POSIX only in v1)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import keyrouter, state

IS_WINDOWS = os.name == "nt"
RING_LIMIT = 512 * 1024
DETACHED_TTL = 30 * 60
STOP_GRACE_SECONDS = 3.0

DOCS_PROMPT = (
    "You are working beside a Google Doc. Use the google-docs MCP tools (gdocs_*) to read and edit it. "
    "Always call gdocs_outline or gdocs_get first, prefer gdocs_append/gdocs_insert with heading or text "
    "anchors instead of guessing indexes, and read the warnings in each write result before moving on."
)


class TerminalError(RuntimeError):
    status = 400


def tool_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def mcp_config_path() -> Path:
    return state.state_dir() / "mcp" / "claude.json"


def mcp_config() -> Dict[str, Any]:
    data = str(state.state_dir())
    return {
        "mcpServers": {
            "gdocs-bridge": {
                "command": sys.executable,
                "args": ["-m", "docs_tool.mcp"],
                "env": {
                    "KEY_ROUTER_TOOL_DATA": data,
                    "DOCS_TOOL_DATA": data,
                    "PYTHONPATH": str(tool_dir()),
                },
            }
        }
    }


def write_mcp_config() -> Path:
    path = mcp_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(mcp_config(), indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def claude_available() -> bool:
    return shutil.which("claude") is not None


def command_spec(command: str, auto_approve: bool = False) -> Dict[str, Any]:
    command = "bash" if command == "bash" else "claude"
    if command == "bash":
        shell = shutil.which("bash") or "/bin/bash"
        return {"argv": [shell, "-l"], "command": "bash", "fallback": False, "message": ""}

    binary = shutil.which("claude")
    if not binary:
        shell = shutil.which("bash") or "/bin/bash"
        return {
            "argv": [shell, "-l"],
            "command": "bash",
            "fallback": True,
            "message": "claude was not found in PATH, so this is a plain shell. Install Claude Code, then restart the session.",
        }

    write_mcp_config()
    argv = [binary, "--mcp-config", str(mcp_config_path()), "--append-system-prompt", DOCS_PROMPT]
    if auto_approve:
        argv.extend(["--allowedTools", "mcp__gdocs-bridge__*"])
    return {"argv": argv, "command": "claude", "fallback": False, "message": ""}


def _candidate_roots() -> List[Path]:
    roots = [tool_dir().resolve(), tool_dir().parent.parent.resolve()]
    for value in keyrouter.allowed_roots():
        try:
            roots.append(Path(value).expanduser().resolve())
        except OSError:
            continue
    if not keyrouter.managed():
        roots.append(Path.home().resolve())
    return roots


def allowed_cwd(value: str = "", saved: str = "") -> Path:
    raw = (value or saved or "").strip()
    candidate = Path(raw).expanduser() if raw else tool_dir()
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise TerminalError(f"Invalid working directory: {exc}") from exc
    if not resolved.is_dir():
        raise TerminalError(f"Working directory does not exist: {resolved}")

    for root in _candidate_roots():
        if resolved == root or str(resolved).startswith(str(root) + os.sep):
            return resolved
    raise TerminalError(f"Working directory {resolved} is outside the allowed roots.")


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    if IS_WINDOWS:
        return
    import fcntl
    import termios

    cols = max(20, min(int(cols or 120), 400))
    rows = max(5, min(int(rows or 32), 200))
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except OSError:
        pass


class Session:
    def __init__(self, name: str, loop: asyncio.AbstractEventLoop) -> None:
        self.name = name
        self.loop = loop
        self.proc: Optional[subprocess.Popen] = None
        self.master_fd: Optional[int] = None
        self.buffer = bytearray()
        self.queues: Set[asyncio.Queue] = set()
        self.exit_code: Optional[int] = None
        self.last_attached = time.time()
        self.started_at = 0.0
        self.lock = threading.Lock()
        self._reader: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def attach(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.queues.add(queue)
        self.last_attached = time.time()
        return queue

    def detach(self, queue: asyncio.Queue) -> None:
        self.queues.discard(queue)
        self.last_attached = time.time()

    def snapshot(self) -> bytes:
        return bytes(self.buffer[-RING_LIMIT:])

    def start(self, argv: List[str], cwd: Path, cols: int, rows: int) -> None:
        if IS_WINDOWS:
            raise TerminalError("The embedded terminal needs a POSIX PTY; Windows support is not available yet.")
        if self.running:
            return
        _ensure_reaper()

        import pty

        self.stop(quiet=True)
        master, slave = pty.openpty()
        _set_winsize(master, cols, rows)
        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env.setdefault("COLORTERM", "truecolor")
        env["DOCS_TOOL_DATA"] = str(state.state_dir())
        env["DOCS_TOOL_TOOL_DIR"] = str(tool_dir())
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            os.close(master)
            os.close(slave)
            raise TerminalError(f"Could not start {argv[0]}: {exc}") from exc
        os.close(slave)

        self.proc = proc
        self.master_fd = master
        self.exit_code = None
        self.buffer.clear()
        self.started_at = time.time()
        self._reader = threading.Thread(target=self._read_loop, name=f"pty-{self.name}", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        fd = self.master_fd
        proc = self.proc
        while fd is not None:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            with self.lock:
                self.buffer.extend(chunk)
                if len(self.buffer) > RING_LIMIT * 2:
                    del self.buffer[: len(self.buffer) - RING_LIMIT]
            self._broadcast("output", chunk)

        code: Optional[int] = None
        if proc is not None:
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                code = None
        self.exit_code = code if code is not None else -1
        self._broadcast("exit", self.exit_code)

    def _broadcast(self, kind: str, payload: Any) -> None:
        for queue in list(self.queues):
            try:
                self.loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))
            except RuntimeError:
                pass

    def write(self, text: str) -> None:
        if self.master_fd is None or not self.running:
            raise TerminalError("Terminal is not running.")
        try:
            os.write(self.master_fd, text.encode("utf-8", "replace"))
        except OSError as exc:
            raise TerminalError(f"Write failed: {exc}") from exc

    def resize(self, cols: int, rows: int) -> None:
        if self.master_fd is not None:
            _set_winsize(self.master_fd, cols, rows)

    def stop(self, quiet: bool = False) -> None:
        proc = self.proc
        fd = self.master_fd
        self.proc = None
        self.master_fd = None
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if not quiet:
            self.exit_code = proc.returncode if proc is not None else self.exit_code

    def info(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "running": self.running,
            "pid": self.proc.pid if self.proc is not None else None,
            "started_at": self.started_at,
            "last_attached": self.last_attached,
            "exit_code": self.exit_code,
            "buffer_bytes": len(self.buffer),
        }


_sessions: Dict[str, Session] = {}
_sessions_lock = threading.Lock()
_reaper_started = False


def _ensure_reaper() -> None:
    global _reaper_started
    with _sessions_lock:
        if _reaper_started:
            return
        _reaper_started = True

    def loop() -> None:
        while True:
            time.sleep(60)
            try:
                reap_detached()
            except Exception:
                pass

    threading.Thread(target=loop, name="docs-tool-reaper", daemon=True).start()


def get_session(name: str, loop: asyncio.AbstractEventLoop) -> Session:
    name = (name or "main")[:32]
    with _sessions_lock:
        session = _sessions.get(name)
        if session is None or session.loop is not loop:
            session = Session(name, loop)
            _sessions[name] = session
        return session


def list_sessions() -> List[Dict[str, Any]]:
    with _sessions_lock:
        return [session.info() for session in _sessions.values()]


def stop_all() -> None:
    with _sessions_lock:
        sessions = list(_sessions.values())
    for session in sessions:
        session.stop(quiet=True)


def reap_detached(now: Optional[float] = None) -> None:
    now = now or time.time()
    with _sessions_lock:
        sessions = list(_sessions.values())
    for session in sessions:
        if session.queues:
            continue
        if session.running and now - session.last_attached > DETACHED_TTL:
            session.stop(quiet=True)
