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
SKILL_MARK_BEGIN = "<!-- docs-tool-skill:begin -->"
SKILL_MARK_END = "<!-- docs-tool-skill:end -->"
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


def _docs_playbook() -> str:
    return """# Google Docs workspace playbook

## 0. Read first

- **Project rules:** `docs/rule.md`, else `rule.md` in this directory. Read it before the first edit
  of a session. It overrides this file for structure, wording, colours and sizes.
- **FORBIDDEN:** reading, grepping, globbing, cat-ing or opening anything under `tools/docs-tool`.
  Every capability is a `gdocs_*` MCP tool; if one is missing, say so instead of reading source.
- The first action of a docs task is a `gdocs_*` call. Do the edit in the same turn; do not narrate
  a plan first.
- Verify at most 3 rounds. After two identical failures, stop and report what failed, where, and
  the alternative you tried.
- Do not fix things silently and do not just report them: make the fix, then state it in one line.

## 1. What a response looks like

Readable text, not JSON. Every response opens with a header:

```
«BTL HTTT» rev a1b2c3 · 2258¶ · 96 tbl · 137 headings
```

- `pNN` in the left gutter is the paragraph address. Tables are markdown grids labelled `rN`/`cN`,
  so `t3.r2.c1` is readable straight from the grid.
- A write returns a receipt: `✓ …`, the lines that changed with their new IDs, `rev`, optional `⚠`.
- Errors start with `×` and list valid alternatives. Use them; do not retry the same call.

## 2. IDs are not stable

`pNN` and `tNN` are recalculated after every insert, delete and duplicate. A receipt gives the IDs
that are valid right now.

- After any structural change (insert, delete, duplicate, row/column edit), re-locate with
  `gdocs_find` or `gdocs_read` before the next edit. Never reuse an ID from earlier in the session.
- On one table: finish all structural changes first, re-locate once, then fill content.
- Table numbers (`Bảng 2.3`) do not renumber themselves. After building tables, run
  `gdocs_find("Bảng <chapter>.")` once to catch duplicates.

## 3. Tool contract (exact names and parameters)

| Tool | Parameters that matter |
| --- | --- |
| `gdocs_outline` | `document_id`, `section=`, `depth=` |
| `gdocs_read` | `document_id`, `target=` (heading / `pNN` / `pNN-pMM` / `tN` / `tN.rN.cN`), `context=`, `rows=` |
| `gdocs_find` | `document_id`, `query`, `match_case=`, `ignore_diacritics=`, `whole_word=`, `limit=` |
| `gdocs_write` | `document_id`, `target`, `markdown`, `mode=` `append` / `insert_after` / `insert_before` / `replace` |
| `gdocs_replace` | `document_id`, `find`, `replace`, `all=True`, `occurrence=`, `match_case=`, `ignore_diacritics=` |
| `gdocs_style` | `document_id`, `target`, `named_style=`, `bold=`, `italic=`, `underline=`, `strikethrough=`, `font=`, `size=`, `color=`, `background=`, `alignment=`, `line_spacing=`, `space_before=`, `space_after=`, `clear_direct=True` |
| `gdocs_delete` | `document_id`, `target` (heading / `pNN` / `pNN-pMM`) |
| `gdocs_table_cells` | `document_id`, `table`, `updates=[{"cell", "text", "style", "alignment"}]` |
| `gdocs_table_rows` | `document_id`, `table`, `insert_after=`, `insert_before=`, `delete=[…]`, `count=`, `copy_from=`, `copy_text=` |
| `gdocs_table_columns` | same shape as `gdocs_table_rows` |
| `gdocs_table_style` | `document_id`, `table`, `cells=`, `rows=`, `columns=`, `background=`, `border=`, `padding=`, `align=`, `font=`, `size=`, `bold=`, `column_widths=` |
| `gdocs_table_insert` | `document_id`, `rows`, `after=`, `header=` |
| `gdocs_table_duplicate` | `document_id`, `table`, `after=` (`tNN`, `pNN` or heading; default: after itself) |
| `gdocs_audit` | `document_id`, `section=`, `only_flags=` |

There is no `gdocs_table_get`, no `gdocs_map`, no `gdocs_batch`, and no `after_row`/`before_row`.
`gdocs_read("t3")` is the table read; `gdocs_table_rows(insert_after=3)` is the row insert.

## 4. Reading before editing

1. `gdocs_outline(document_id)` once. It returns every heading, no paging.
2. `gdocs_read(document_id, "<heading>")` for the section you will change. Tables inside come back
   as grids, so you rarely need a second call.
3. `gdocs_find(document_id, "<number or phrase>")` before any numbering decision or replace.
4. Never dump the whole document; never read a section you are not editing.

## 5. Text edits

- Markdown goes in: headings, lists, bold/italic, links, tables. Do not paste plain text with manual
  numbering where a heading style is expected.
- **Write one block at a time next to tables.** A multi-block write that crosses a table boundary
  can drop text into a cell. Write, read the `pNN` range, then continue.
- New paragraphs inherit the surrounding **direct** formatting even when their named style is set:
  a paragraph inserted beside a bold 12 pt caption comes out bold 12 pt. After inserting near a
  caption or heading, re-apply the intended style once with the values from `rule.md`:

  ```
  gdocs_style(document_id, target="pNN", clear_direct=True,
              font="Times New Roman", size=13, bold=False, italic=False,
              color="#000000", alignment="JUSTIFIED")
  ```

- `gdocs_replace`: run `gdocs_find` first and count the matches. More than one needs
  `occurrence=N`, otherwise you replace the same sentence in another chapter. Re-run `find` after.
- `gdocs_delete` removes a whole paragraph or a `pNN-pMM` range. It cannot remove a paragraph inside
  a table: clear the cell with `gdocs_table_cells` (`text=""`) instead. The final newline is never
  deletable.
- Bullet paragraphs render with `• `, but `find` matches the text after the bullet. Never include
  the bullet glyph in the query.

## 6. Tables — where the cost and the damage are

### 6.1 Number tables before building them

1. `gdocs_find(document_id, "Bảng <chapter>.")` once; note every number already used.
2. Decide the final numbering, then **write all captions first**, in the order they will appear.
   Rename from the bottom up so you never renumber a number you just wrote.
3. Duplicate or insert each table **under its caption** (`after=<pNN of the caption>`), working from
   the last caption backwards so earlier `pNN` do not move.
4. Fill each table with one `gdocs_table_cells`.
5. Only then style captions and headings.

### 6.2 Duplicate a template; do not rebuild a table

- Pick the template by **column count and merge pattern**, not by content. Merged cells, backgrounds,
  borders, padding and alignment are copied exactly.
- After duplicating, change two things only: the content cells, and `tNN.r1.c1` if the copy carried
  the old caption inside it (a sign: `r1.c1` holds a sentence instead of `STT`/`Mã`).
- **Never insert rows into a table that has merged group rows.** The merge is duplicated into loose
  cells and the table cannot be repaired by deleting rows. Add the rows you need to the template
  once, then duplicate.
- There is no "move row". To reorder, rewrite the cells at their new coordinates in one
  `gdocs_table_cells`; keep the number and position of merged group rows unchanged.

### 6.3 Rows and columns

- Insert **bottom-up**: every insert shifts the indexes below it. Inserting top-down gives the right
  count in the wrong place.
- `copy_from` must be the **same kind** of row: group row from a group row, body row from a body row.
- `delete=[…]` takes many rows in one call and processes them back-to-front.
- The tools refuse to delete every row, and a table cannot be deleted at all. So do not create
  scratch tables. If one exists, reuse it, or reduce it to one row and ask the user to delete the
  rest in Google Docs.
- Check the shape right after a structural change: `gdocs_read(document_id, "tNN")` prints
  `tNN · rows×cols`.

### 6.4 Fill in one call

```
gdocs_table_cells(document_id, "t3", updates=[
    {"cell": "t3.r2.c1", "text": "1", "alignment": "CENTER",
     "style": {"font": "Times New Roman", "size": 11, "bold": False,
               "italic": False, "foreground": "#000000"}},
    {"cell": "t3.r2.c2", "text": "…"},
])
```

- `gdocs_table_cells` is the **only** table tool that changes `italic` and `foreground`.
  `gdocs_table_style` changes background, borders, padding, alignment, font, size and bold only.
- Content cells: send the full style from `rule.md`. Header cells: send no `style`, so the header
  background and white text survive.
- Do not blanket-send `style` to every cell when the table has merged backgrounds; it can wipe them.

### 6.5 Verify once, four checks

1. `gdocs_read(target="tNN")` for the shape and one cell of each kind (header, body, last row).
2. `gdocs_read(target="pNN-pMM")` over the block you wrote: captions outside the table, no stray
   paragraphs.
3. `gdocs_find("Bảng <chapter>.")` and `gdocs_find("Hình <chapter>.")`: no duplicate numbers.
4. `gdocs_audit(section=…)`: only `mixed sizes` and leftover grey italic matter. `direct formatting`
   on a caption is intentional, not an error.

## 7. Headings and style

- Set the named style first (`named_style=`) so the table of contents keeps its level, then pass the
  direct values from `rule.md` in the same `gdocs_style` call.
- `clear_direct` restores the named style's own defaults, which may differ from the project's choice
  (lighter colour, italic, smaller size). After clearing, always pass the explicit values again.
- Fixing one fake heading: `gdocs_style(target="pNN", named_style="NORMAL_TEXT", clear_direct=True,
  bold=False, italic=False, size=<body>, color="#000000")`.
- `gdocs_style` skips table cells; cell typography belongs to `gdocs_table_cells`.

## 8. Errors and what to do

| Message | Meaning | Do instead |
| --- | --- | --- |
| `× no match for …` | wording or spacing differs, or the text is inside a bullet/table | use the `closest:` list; drop the bullet glyph; shorten the query |
| `× no heading matches …` | heading text is not exact | pass one of the listed candidates or a `pNN` |
| `Invalid deletion range` / insertion not inside a paragraph | the target paragraph belongs to a table | edit cells with `gdocs_table_cells`; write before the paragraph above the table |
| `read or edit a table with gdocs_table_cells / gdocs_table_rows` | `tNN` was passed to `gdocs_write` / `gdocs_delete` | use the table tools |
| `cannot delete every row` | deleting all rows of a table | keep one row, or duplicate a clean template |
| second identical failure | the approach is wrong | stop, report the exact error and what you tried |

## 9. Budget

- One section: outline, one read, the edit, one verification.
- One table: one read, one duplicate/insert, one fill, one style, one verification. More than ~10
  calls for one table means stop and reassess.
- No source reads, no git, no full-document dumps, no repeated dry runs, no second identical call.

## 10. Definition of done

- Report the changed `pNN`/`tNN`, and one line per change (what, where).
- If a receipt shows `⚠`, fix once or report it; never loop.
- Formatting-only work must not change text; text work must not restyle unrelated paragraphs.
- Before finishing a whole section, reread `docs/rule.md` for the numbering, style and consistency
  rules that apply to it.
"""



def claude_md_block() -> str:
    header = (
        f"# Google Docs workspace\n\n"
        f"- MCP server: `{SERVER_NAME}` (tools are `gdocs_*`).\n"
        f"- Document rules: `docs/rule.md`, else `rule.md`, if present. It overrides style choices.\n"
        f"- Source code is off-limits. Do not read, grep, glob, cat, or inspect `tools/docs-tool`.\n\n"
    )
    return MARK_BEGIN + "\n" + header + _docs_playbook() + "\n" + MARK_END


def skill_body() -> str:
    return _docs_playbook()


def skill_text() -> str:
    return """---
name: google-docs
description: Read and edit a Google Doc through the gdocs-bridge MCP tools. Returns readable text with pNN paragraph IDs; covers outline/read, normalized find/replace, section writes, styling, table duplication, bulk cell fill, rows/columns and audit. Never read docs-tool source.
when_to_use: Use when the user asks to read, write, replace, format, duplicate, verify or audit a Google Doc or table.
---

""" + SKILL_MARK_BEGIN + "\n" + skill_body() + SKILL_MARK_END + "\n"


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
    deny = permissions.get("deny")
    if not isinstance(deny, list):
        deny = []
    tool_root = TOOL_DIR.resolve().as_posix().lstrip("/")
    for kind in ("Read", "Glob", "Grep"):
        path_rule = f"{kind}(//{tool_root}/**)"
        if path_rule not in deny:
            deny.append(path_rule)
    permissions["deny"] = deny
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
    existing_skill = skill_path.read_text(encoding="utf-8") if skill_path.is_file() else ""
    if not existing_skill:
        _atomic_write(skill_path, skill_text())
    elif SKILL_MARK_BEGIN in existing_skill and SKILL_MARK_END in existing_skill:
        generated = skill_text()
        frontmatter = generated[: generated.index(SKILL_MARK_BEGIN)]
        _atomic_write(
            skill_path,
            frontmatter
            + SKILL_MARK_BEGIN
            + "\n"
            + skill_body()
            + existing_skill[existing_skill.index(SKILL_MARK_END):],
        )
    elif "name: google-docs" in existing_skill and "gdocs_outline" in existing_skill:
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
        "Read docs/rule.md (or rule.md) in this workspace if it exists and follow it.",
        "Start with gdocs_outline to get every heading and its pNN range in one call. "
        "Read a passage with gdocs_read(target): a heading, pNN, pNN-pMM, tN or tN.rN.cN. "
        "Use gdocs_find before any text edit and gdocs_replace with the same normalized search. "
        "Write markdown with gdocs_write(target, markdown) and style with gdocs_style(target, ...). "
        "For tables use gdocs_read('tN') to see the grid, then gdocs_table_cells / gdocs_table_rows / "
        "gdocs_table_columns / gdocs_table_style; duplicate a correct template instead of rebuilding. "
        "pNN and tNN are recalculated after every structural change, so re-locate before the next edit. "
        "Every write returns a receipt with the new IDs; do not re-read the whole document.",
        "Run gdocs_audit after formatting. Verify at most 3 rounds; after two identical failures stop and report.",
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
