"""Global directories, per-directory Claude resources, MCP config and VS Code launch."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse

from . import state

TOOL_DIR = Path(__file__).resolve().parent.parent
MARK_BEGIN = "<!-- docs-tool:begin -->"
MARK_END = "<!-- docs-tool:end -->"
CLAUDE_NAME = "CLAUDE.md"
SKILL_REL = Path(".claude") / "skills" / "google-docs" / "SKILL.md"
SETTINGS_REL = Path(".claude") / "settings.local.json"
MCP_REL = Path(".mcp.json")

SERVER_NAME = "gdocs-bridge"
EXTENSION_ID = "anthropic.claude-code"
HELPER_ID = "docs-tool.docs-tool-launcher"
HELPER_VERSION = "0.0.1"


class LaunchError(RuntimeError):
    status = 400


# ----------------------------------------------------------------- helpers


def _atomic_write(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".docs-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _run(args: List[str], timeout: int = 15, cwd: Optional[str] = None) -> Dict[str, Any]:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=cwd,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "code": None, "stdout": "", "stderr": str(exc)}
    return {
        "ok": completed.returncode == 0,
        "code": completed.returncode,
        "stdout": completed.stdout or "",
        "stderr": completed.stderr or "",
    }


def _resolve_dir(value: str) -> Path:
    text = str(value or "").strip()
    if not text:
        raise LaunchError("path is required")
    try:
        path = Path(text).expanduser().resolve()
    except OSError as exc:
        raise LaunchError(f"Invalid path: {exc}") from exc
    if path == Path("/"):
        raise LaunchError("Refusing to use the filesystem root")
    if not path.is_dir():
        raise LaunchError(f"Directory does not exist: {path}")
    return path


def _code_binary() -> str:
    configured = state.load_state()["ui"].get("code_binary", "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(configured)
        if found:
            return found
    for name in ("code", "code-insiders", "codium"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _claude_binary() -> str:
    return shutil.which("claude") or ""


# ------------------------------------------------------------- directories


def dir_status(value: str) -> Dict[str, Any]:
    path = Path(value)
    files = {
        "claude_md": (path / CLAUDE_NAME).is_file(),
        "skill": (path / SKILL_REL).is_file(),
        "mcp": (path / MCP_REL).is_file(),
        "settings": (path / SETTINGS_REL).is_file(),
    }
    return {
        "path": str(path),
        "exists": path.is_dir(),
        "initialized": all(files.values()),
        "files": files,
    }


def list_directories() -> List[Dict[str, Any]]:
    return [dir_status(path) for path in state.load_state()["dirs"]]


def add_directory(value: str) -> Dict[str, Any]:
    path = _resolve_dir(value)
    dirs = state.load_state()["dirs"]
    if str(path) not in dirs:
        dirs.append(str(path))
    state.update_state(dirs=dirs)
    return dir_status(str(path))


def remove_directory(value: str) -> List[Dict[str, Any]]:
    try:
        target = str(Path(value).expanduser().resolve())
    except OSError:
        target = str(value)
    dirs = [item for item in state.load_state()["dirs"] if item != target]
    state.update_state(dirs=dirs)
    return list_directories()


# --------------------------------------------------------------- generated


def claude_md_block() -> str:
    return f"""{MARK_BEGIN}
# Google Docs workspace

- MCP server: `{SERVER_NAME}` (tools are `gdocs_*`).
- Document rules: `rule.md` in this directory, if present. Follow it exactly; do not invent rules.
- The document URL and ID are provided in the prompt when Claude is opened from the docs tool.

## Workflow

1. Read `rule.md` if it exists.
2. Read the document first: `gdocs_outline` (headings and indexes) or `gdocs_get`.
3. Resolve anchors (`after_heading`, `after_text`, `index`, `end`); never guess absolute indexes.
4. Run `gdocs_audit` before changing formatting.
5. Format with `gdocs_apply_style`, `gdocs_set_paragraph_style` or `gdocs_clear_formatting`.
   Use `clear_direct: true` to reset bold/size/color/font on a paragraph.
6. After every write, read `warnings` and `needs_review`; re-audit the touched paragraphs and fix mismatches.
7. Do not rebuild the document from markdown. Do not delete the final newline.
8. Only change text when the user asks; formatting-only tasks stay formatting-only.
{MARK_END}"""


def skill_text() -> str:
    return """---
name: google-docs
description: Read and edit a Google Doc through the gdocs-bridge MCP tools, audit formatting, and apply styles safely.
when_to_use: Use when the user asks to read, edit, format, restructure or audit a Google Doc.
---

# Google Docs

Read `rule.md` in the workspace before formatting if it exists. Follow it exactly.

1. Read first: `gdocs_outline` (headings with indexes) or `gdocs_get`.
2. Audit before formatting: `gdocs_audit` finds fake headings, direct formatting,
   mixed fonts/sizes and manual numbering.
3. Edit with anchors (`after_heading`, `after_text`, `index`, `end`); never guess indexes.
4. Format with `gdocs_apply_style`, `gdocs_set_paragraph_style` or
   `gdocs_clear_formatting`. `clear_direct: true` removes direct bold/size/color/font.
5. Verify: read `warnings`/`needs_review`, re-audit the touched paragraphs, fix
   mismatches before reporting success.
6. Never rebuild the document from markdown. Never delete the final newline.
"""


def _replace_marked(text: str, block: str) -> str:
    block = block.strip() + "\n"
    if MARK_BEGIN in text and MARK_END in text:
        start = text.index(MARK_BEGIN)
        end = text.index(MARK_END) + len(MARK_END)
        return text[:start] + block.strip() + text[end:]
    if text.strip():
        return text.rstrip() + "\n\n" + block
    return block


def mcp_server_config() -> Dict[str, Any]:
    return {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "docs_tool.mcp"],
        "env": {
            "KEY_ROUTER_TOOL_DATA": str(state.state_dir()),
            "DOCS_TOOL_DATA": str(state.state_dir()),
            "PYTHONPATH": str(TOOL_DIR),
        },
    }


def mcp_document() -> Dict[str, Any]:
    return {"mcpServers": {SERVER_NAME: mcp_server_config()}}


def _merge_project_mcp(root: Path) -> None:
    path = root / MCP_REL
    data = _read_json(path, {})
    if not isinstance(data, dict):
        data = {}
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[SERVER_NAME] = mcp_server_config()
    data["mcpServers"] = servers
    _atomic_write(path, json.dumps(data, indent=2) + "\n")


def _merge_project_settings(root: Path) -> None:
    path = root / SETTINGS_REL
    data = _read_json(path, {})
    if not isinstance(data, dict):
        data = {}
    data["enableAllProjectMcpServers"] = True
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}
    allow = permissions.get("allow")
    if not isinstance(allow, list):
        allow = []
    rule = f"mcp__{SERVER_NAME}__*"
    if rule not in allow:
        allow.append(rule)
    permissions["allow"] = allow
    data["permissions"] = permissions
    enabled = data.get("enabledMcpjsonServers")
    if not isinstance(enabled, list):
        enabled = []
    if SERVER_NAME not in enabled:
        enabled.append(SERVER_NAME)
    data["enabledMcpjsonServers"] = enabled
    _atomic_write(path, json.dumps(data, indent=2) + "\n")


def ensure_directory(value: str) -> Dict[str, Any]:
    root = _resolve_dir(value)

    claude_path = root / CLAUDE_NAME
    existing = claude_path.read_text(encoding="utf-8") if claude_path.is_file() else ""
    _atomic_write(claude_path, _replace_marked(existing, claude_md_block()))

    skill_path = root / SKILL_REL
    if not skill_path.is_file():
        _atomic_write(skill_path, skill_text())

    _merge_project_mcp(root)
    _merge_project_settings(root)
    return dir_status(str(root))


# --------------------------------------------------------------- user MCP


def _user_claude_json() -> Path:
    return Path.home() / ".claude.json"


def user_mcp_status() -> Dict[str, Any]:
    path = _user_claude_json()
    if not path.is_file():
        return {"path": str(path), "exists": False, "installed": False, "server": None}
    data = _read_json(path, None)
    if not isinstance(data, dict):
        return {"path": str(path), "exists": True, "installed": False, "server": None, "error": "invalid JSON"}
    servers = data.get("mcpServers")
    server = servers.get(SERVER_NAME) if isinstance(servers, dict) else None
    return {"path": str(path), "exists": True, "installed": isinstance(server, dict), "server": server}


def _backup_user_claude(path: Path) -> None:
    if not path.is_file():
        return
    try:
        shutil.copy2(path, path.with_name(path.name + ".docs-tool.bak"))
    except OSError:
        pass


def install_user_mcp() -> Dict[str, Any]:
    claude = _claude_binary()
    if claude:
        _run([claude, "mcp", "remove", "--scope", "user", SERVER_NAME], timeout=20)
        env = mcp_server_config()["env"]
        args = [claude, "mcp", "add", "--scope", "user", SERVER_NAME]
        for key, value in env.items():
            args.extend(["-e", f"{key}={value}"])
        args.extend(["--", sys.executable, "-m", "docs_tool.mcp"])
        result = _run(args, timeout=30)
        if result["ok"]:
            return user_mcp_status()
        text = (result["stdout"] + result["stderr"]).lower()
        if "already exists" not in text and "added stdio" not in text:
            raise LaunchError(result["stderr"] or result["stdout"] or "claude mcp add failed")

    path = _user_claude_json()
    data: Dict[str, Any] = {}
    if path.is_file():
        data = _read_json(path, None)
        if not isinstance(data, dict):
            raise LaunchError(f"{path} is not valid JSON; refusing to edit it")
        _backup_user_claude(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[SERVER_NAME] = mcp_server_config()
    data["mcpServers"] = servers
    _atomic_write(path, json.dumps(data, indent=2) + "\n", mode=0o600)
    return user_mcp_status()


def remove_user_mcp() -> Dict[str, Any]:
    claude = _claude_binary()
    if claude:
        _run([claude, "mcp", "remove", "--scope", "user", SERVER_NAME], timeout=20)

    path = _user_claude_json()
    if not path.is_file():
        return user_mcp_status()
    data = _read_json(path, None)
    if not isinstance(data, dict):
        raise LaunchError(f"{path} is not valid JSON; refusing to edit it")
    servers = data.get("mcpServers")
    if isinstance(servers, dict) and SERVER_NAME in servers:
        _backup_user_claude(path)
        servers.pop(SERVER_NAME, None)
        data["mcpServers"] = servers
        _atomic_write(path, json.dumps(data, indent=2) + "\n", mode=0o600)
    return user_mcp_status()


def test_user_mcp(path: str = "") -> Dict[str, Any]:
    claude = _claude_binary()
    if not claude:
        return {"ok": False, "output": "claude CLI not found in PATH"}
    cwd = None
    if path:
        try:
            cwd = str(_resolve_dir(path))
        except LaunchError:
            cwd = None
    result = _run([claude, "mcp", "list"], timeout=20, cwd=cwd)
    return {
        "ok": result["ok"],
        "output": (result["stdout"] or "") + (("\n" + result["stderr"]) if result["stderr"] else ""),
        "code": result["code"],
    }


# ------------------------------------------------------------------ detect

_detect_cache: Dict[str, Any] = {"at": 0.0, "value": None}


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def detect(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not force and _detect_cache["value"] is not None and now - float(_detect_cache["at"]) < 15:
        return _detect_cache["value"]

    code = _code_binary()
    claude = _claude_binary()
    info: Dict[str, Any] = {
        "code": {"path": code, "version": ""},
        "claude": {"path": claude, "version": ""},
        "extension": {"id": EXTENSION_ID, "installed": False, "version": ""},
        "helper": {"id": HELPER_ID, "installed": False, "version": ""},
    }

    if code:
        version = _run([code, "--version"], timeout=15)
        info["code"]["version"] = _first_line(version["stdout"]) or _first_line(version["stderr"])
        extensions = _run([code, "--list-extensions", "--show-versions"], timeout=30)
        for line in (extensions["stdout"] or "").splitlines():
            line = line.strip()
            if line.lower().startswith(EXTENSION_ID.lower() + "@"):
                info["extension"]["installed"] = True
                info["extension"]["version"] = line.split("@", 1)[1]
            if line.lower().startswith(HELPER_ID.lower() + "@"):
                info["helper"]["installed"] = True
                info["helper"]["version"] = line.split("@", 1)[1]

    if claude:
        version = _run([claude, "--version"], timeout=15)
        info["claude"]["version"] = _first_line(version["stdout"]) or _first_line(version["stderr"])

    info["mcp_user"] = user_mcp_status()
    _detect_cache["at"] = now
    _detect_cache["value"] = info
    return info


# ------------------------------------------------------------------ launch


def _open_uri(uri: str) -> Dict[str, Any]:
    system = platform.system()
    if system == "Darwin":
        command = ["open", uri]
    elif system == "Windows":
        command = ["cmd", "/c", "start", "", uri]
    else:
        opener = shutil.which("xdg-open")
        if not opener:
            raise LaunchError("xdg-open not found; cannot open a VS Code URI")
        command = [opener, uri]
    result = _run(command, timeout=15)
    if not result["ok"]:
        raise LaunchError(result["stderr"] or result["stdout"] or "could not open the VS Code URI")
    return {"ok": True, "command": command, "output": result["stdout"] or result["stderr"]}


def open_vscode(value: str) -> Dict[str, Any]:
    root = _resolve_dir(value)
    code = _code_binary()
    if not code:
        raise LaunchError("VS Code CLI (code) was not found. Set the binary in Settings.")
    result = _run([code, str(root)], timeout=20)
    if not result["ok"]:
        raise LaunchError(result["stderr"] or result["stdout"] or "VS Code did not open")
    return {"ok": True, "path": str(root), "code": code}


def validate_web_url(value: str) -> str:
    text = str(value or "").strip()
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise LaunchError("url must be an http(s) URL")
    return text


def open_browser(url: str, fallback: bool = True) -> Dict[str, Any]:
    target = validate_web_url(url)
    info = detect()
    if not info["helper"]["installed"]:
        if fallback:
            _open_uri(target)
            return {
                "ok": True,
                "external": True,
                "message": "VS Code helper is not installed; opened the external browser.",
            }
        raise LaunchError("VS Code helper is not installed. Install it from the Agent panel first.")
    uri = f"vscode://{HELPER_ID}/open-browser?url={quote(target, safe='')}"
    result = _open_uri(uri)
    return {"ok": True, "external": False, "uri": uri, "command": result.get("command")}


def build_prompt(url: str = "", document_id: str = "", custom: str = "") -> str:
    if custom.strip():
        return custom.strip()
    lines = [
        "Work on this Google Doc.",
        f"URL: {url}" if url else "",
        f"Document ID: {document_id}" if document_id else "",
        "Read rule.md in this workspace if it exists and follow it.",
        "Use the gdocs-bridge MCP tools (gdocs_*). Start with gdocs_outline or gdocs_get, "
        "use anchors instead of guessing indexes, run gdocs_audit before formatting, and read "
        "warnings/needs_review after every write.",
    ]
    return "\n".join(line for line in lines if line)


def _open_claude_uri(prompt: str) -> Dict[str, Any]:
    info = detect()
    if not info["extension"]["installed"]:
        raise LaunchError("Claude Code VS Code extension (anthropic.claude-code) is not installed.")
    uri = f"vscode://{EXTENSION_ID}/open?prompt={quote(prompt, safe='')}"
    result = _open_uri(uri)
    return {"ok": True, "uri": uri, "command": result.get("command")}


def open_claude(value: str, url: str = "", document_id: str = "", prompt: str = "") -> Dict[str, Any]:
    root = _resolve_dir(value)
    text = build_prompt(url, document_id, prompt)
    open_vscode(str(root))
    time.sleep(1.2)
    result = _open_claude_uri(text)
    result.update({"path": str(root), "prompt": text})
    return result


def launch_all(value: str, url: str, document_id: str = "", prompt: str = "") -> Dict[str, Any]:
    root = _resolve_dir(value)
    text = build_prompt(url, document_id, prompt)
    steps: List[Dict[str, Any]] = []

    try:
        result = open_vscode(str(root))
        steps.append({"step": "vscode", **result})
    except LaunchError as exc:
        steps.append({"step": "vscode", "ok": False, "error": str(exc)})
        return {"ok": False, "steps": steps, "prompt": text}

    time.sleep(1.2)

    try:
        result = open_browser(url, fallback=True)
        steps.append({"step": "browser", **result})
    except LaunchError as exc:
        steps.append({"step": "browser", "ok": False, "error": str(exc)})

    time.sleep(0.4)

    try:
        result = _open_claude_uri(text)
        steps.append({"step": "claude", **result})
    except LaunchError as exc:
        steps.append({"step": "claude", "ok": False, "error": str(exc)})

    return {"ok": all(step.get("ok") for step in steps), "steps": steps, "prompt": text}


# ------------------------------------------------------------ helper VSIX


def helper_vsix_path() -> Path:
    return state.state_dir() / "vscode" / "docs-tool-launcher.vsix"


def _helper_package() -> Dict[str, Any]:
    return {
        "name": "docs-tool-launcher",
        "displayName": "Docs Tool Launcher",
        "description": "Opens a URL in the VS Code Simple Browser for the docs tool.",
        "version": HELPER_VERSION,
        "publisher": "docs-tool",
        "engines": {"vscode": "^1.90.0"},
        "categories": ["Other"],
        "activationEvents": ["onUri"],
        "main": "./extension.js",
        "contributes": {},
    }


def _helper_extension_js() -> str:
    return """const vscode = require('vscode')
function activate(context) {
  context.subscriptions.push(vscode.window.registerUriHandler({
    handleUri(uri) {
      const params = new URLSearchParams(uri.query)
      if (uri.path === '/open-browser') {
        const url = params.get('url')
        if (url) vscode.commands.executeCommand('simpleBrowser.show', url)
      } else if (uri.path === '/open-claude') {
        vscode.commands.executeCommand('claude-vscode.sidebar.open')
      }
    }
  }))
}
exports.activate = activate
"""


def _vsix_manifest() -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="docs-tool-launcher" Version="{HELPER_VERSION}" Publisher="docs-tool" />
    <DisplayName>Docs Tool Launcher</DisplayName>
    <Description xml:space="preserve">Opens a URL in the VS Code Simple Browser for the docs tool.</Description>
    <Tags>docs,google</Tags>
    <Categories>Other</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="^1.90.0" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
  </Assets>
</PackageManifest>
"""


def _content_types() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json" />
  <Default Extension="js" ContentType="application/javascript" />
  <Default Extension="vsixmanifest" ContentType="text/xml" />
</Types>
"""


def build_helper_vsix() -> Path:
    path = helper_vsix_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _content_types())
        archive.writestr("extension.vsixmanifest", _vsix_manifest())
        archive.writestr("extension/package.json", json.dumps(_helper_package(), indent=2) + "\n")
        archive.writestr("extension/extension.js", _helper_extension_js())
    return path


def install_helper() -> Dict[str, Any]:
    code = _code_binary()
    if not code:
        raise LaunchError("VS Code CLI (code) was not found.")
    vsix = build_helper_vsix()
    result = _run([code, "--install-extension", str(vsix), "--force"], timeout=60)
    if not result["ok"]:
        raise LaunchError(result["stderr"] or result["stdout"] or "VS Code did not install the helper")
    _detect_cache["at"] = 0.0
    return {
        "ok": True,
        "path": str(vsix),
        "output": (result["stdout"] or "") + (("\n" + result["stderr"]) if result["stderr"] else ""),
    }


def launch_status() -> Dict[str, Any]:
    info = detect(force=True)
    info["dirs"] = list_directories()
    return info
