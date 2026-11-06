"""Per-document workspace: rules, CLAUDE.md, the google-docs skill and sessions."""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import state

VERSION = 1
MARK_BEGIN = "<!-- docs-tool:begin -->"
MARK_END = "<!-- docs-tool:end -->"
RULES_NAME = "docs-rules.json"
SKILL_REL = ".claude/skills/google-docs/SKILL.md"
CLAUDE_NAME = "CLAUDE.md"

DEFAULT_RULES: Dict[str, Any] = {
    "configured": False,
    "mode": "blank",
    "template_document_id": "",
    "language": "vi",
    "body": {
        "font": "Times New Roman",
        "size": 13,
        "color": [0, 0, 0],
        "alignment": "JUSTIFIED",
        "line_spacing": 1.5,
        "space_after": 6,
        "first_line_indent": 0,
    },
    "headings": {
        "HEADING_1": {"size": 16, "bold": True, "color": [0, 0, 0]},
        "HEADING_2": {"size": 14, "bold": True, "color": [0, 0, 0]},
        "HEADING_3": {"size": 13, "bold": True, "color": [0, 0, 0]},
    },
    "title": {"size": 20, "bold": True, "color": [0, 0, 0]},
    "subtitle": {"size": 14, "italic": True, "color": [0.25, 0.25, 0.25]},
    "numbering": "decimal",
    "notes": "",
}


def default_rules() -> Dict[str, Any]:
    return copy.deepcopy(DEFAULT_RULES)


def _safe_id(doc_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(doc_id or ""))[:120] or "document"


def workspaces_root() -> Path:
    return state.state_dir() / "workspaces"


def workspace_dir(doc_id: str) -> Path:
    return workspaces_root() / _safe_id(doc_id)


def workspace_path(doc_id: str) -> str:
    return str(workspace_dir(doc_id))


def initialized(doc_id: str) -> bool:
    return workspace_dir(doc_id).is_dir()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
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


def _meta_path(doc_id: str) -> Path:
    return workspace_dir(doc_id) / "workspace.json"


def load_meta(doc_id: str) -> Dict[str, Any]:
    raw = _read_json(_meta_path(doc_id), {})
    if not isinstance(raw, dict):
        raw = {}
    return {
        "doc_id": str(raw.get("doc_id") or doc_id),
        "title": str(raw.get("title") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "last_opened_at": str(raw.get("last_opened_at") or ""),
        "attached_dirs": [item for item in raw.get("attached_dirs", []) if isinstance(item, str)],
        "allowed_tools": [item for item in raw.get("allowed_tools", []) if isinstance(item, str)],
        "version": int(raw.get("version") or VERSION),
    }


def save_meta(doc_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    payload = {
        "doc_id": str(meta.get("doc_id") or doc_id),
        "title": str(meta.get("title") or ""),
        "created_at": str(meta.get("created_at") or time.strftime("%Y-%m-%dT%H:%M:%S")),
        "last_opened_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "attached_dirs": [item for item in meta.get("attached_dirs", []) if isinstance(item, str)],
        "allowed_tools": [item for item in meta.get("allowed_tools", []) if isinstance(item, str)],
        "version": VERSION,
    }
    _atomic_write(_meta_path(doc_id), json.dumps(payload, indent=2) + "\n")
    return payload


def _replace_marked(text: str, block: str) -> str:
    block = block.strip() + "\n"
    if MARK_BEGIN in text and MARK_END in text:
        start = text.index(MARK_BEGIN)
        end = text.index(MARK_END) + len(MARK_END)
        return text[:start] + block.strip() + text[end:]
    if text.strip():
        return text.rstrip() + "\n\n" + block
    return block


def render_claude_md(meta: Dict[str, Any], rules: Dict[str, Any]) -> str:
    configured = "yes" if rules.get("configured") else "no — run the google-docs skill first"
    language = rules.get("language") or "vi"
    block = f"""{MARK_BEGIN}
# Google Doc workspace

- Document: {meta.get('title') or '(untitled)'}
- Document ID: `{meta.get('doc_id')}`
- Rules: `{RULES_NAME}` (configured: {configured})
- Reference material: `knowledge/`
- MCP server: `gdocs-bridge` (tools are `gdocs_*`)

## Workflow

1. Read `{RULES_NAME}`. If it is not configured, invoke the `google-docs` skill and interview the user before editing formatting.
2. Call `gdocs_audit` before touching formatting and `gdocs_outline` before inserting content.
3. Resolve anchors (`after_heading`, `before_text`, `index`, `end`). Never guess absolute indexes.
4. Format with `gdocs_apply_style`, `gdocs_set_paragraph_style` or `gdocs_apply_rules`. Use `clear_direct: true` to remove direct bold/size/color.
5. After every write, read `warnings` and `needs_review`, then re-audit the touched paragraphs. Fix mismatches before reporting success.
6. Never rebuild the document from markdown. Never delete the final newline.

## Guardrails

- Only change formatting when the user asks; do not silently rewrite content.
- One logical operation per batch; re-read after a revision conflict instead of retrying blindly.
- Reply in {language}.
{MARK_END}"""
    return block


def render_skill() -> str:
    return """---
name: google-docs
description: Set up and enforce Google Doc formatting rules (blank document or template), audit style problems, and apply a consistent font/size/color/heading scheme.
when_to_use: Use when starting a document, when formatting looks wrong, or when the user mentions template, font, heading, cỡ chữ, màu chữ, căn lề, or giãn dòng.
---

# Google Docs rules and formatting

You are working on a Google Doc through the `gdocs_*` MCP tools. Formatting is
data, not an afterthought: inspect it, apply it deliberately, then verify it.

## 1. Interview (once per document)

Ask in the user's language, in one compact form:

1. Is this a **blank document** with new rules, or should it follow a **template**? If a template, which document ID (or "use the current document")?
2. Document language, and should existing content be translated or only reformatted?
3. Body font and size; heading font and sizes for H1/H2/H3; title/subtitle sizes.
4. Text color, heading color, alignment, line spacing, space after a paragraph, first-line indent.
5. Numbering style (`1.`, `1.1`) and whether tables need a specific look.
6. Anything that must stay exactly as it is.

Save the answers with `gdocs_rules_save` using this shape:

```json
{
  "configured": true,
  "mode": "blank",
  "template_document_id": "",
  "language": "vi",
  "body": {"font": "Times New Roman", "size": 13, "color": [0,0,0], "alignment": "JUSTIFIED", "line_spacing": 1.5, "space_after": 6, "first_line_indent": 0},
  "headings": {"HEADING_1": {"size": 16, "bold": true, "color": [0,0,0]}, "HEADING_2": {"size": 14, "bold": true, "color": [0,0,0]}},
  "title": {"size": 20, "bold": true},
  "subtitle": {"size": 14, "italic": true},
  "numbering": "decimal",
  "notes": ""
}
```

For a template, set `"mode": "template"` and `"template_document_id"`, then
call `gdocs_apply_rules` — it copies the template's named styles and document
style.

## 2. Audit before applying

Call `gdocs_audit`. Report, briefly:

- paragraphs that are `NORMAL_TEXT` but look like headings (`body_looks_like_heading`)
- headings that look like body text (`heading_looks_like_body`)
- direct formatting, mixed fonts/sizes, manual numbering/bullets

Do not guess from the markdown view; the audit is the source of truth.

## 3. Apply

- Whole document: `gdocs_apply_rules` (dry_run first, then apply after the user confirms).
- One paragraph: `gdocs_set_paragraph_style` with an anchor such as
  `{"type": "after_heading", "text": "Results"}` and
  `named_style: "NORMAL_TEXT"`, `clear_direct: true`.
- A range: `gdocs_apply_style` with `clear_direct: true`.

`clear_direct: true` resets bold, size, color, font, background and link on the
range to the paragraph's named style; this is what removes a heading style
that was painted onto body text.

## 4. Verify

Re-run `gdocs_audit` on the touched paragraphs. If `needs_review` or warnings
remain, fix them before telling the user the formatting is done. Open the
Rendered pane so the user sees the result.

## Guardrails

- Never rebuild the whole document from markdown.
- Never delete the document's final newline.
- Do not change text when the task is only formatting.
- If a write reports a revision conflict, re-read the document and retry with
  anchors; do not reuse old absolute indexes.
"""


def _ensure_dirs(doc_id: str) -> Path:
    root = workspace_dir(doc_id)
    (root / ".claude" / "skills" / "google-docs").mkdir(parents=True, exist_ok=True)
    (root / "knowledge").mkdir(parents=True, exist_ok=True)
    (root / "transcripts").mkdir(parents=True, exist_ok=True)
    return root


def ensure_workspace(doc_id: str, title: str = "") -> Path:
    root = _ensure_dirs(doc_id)
    meta = load_meta(doc_id)
    if title:
        meta["title"] = title
    if not meta.get("created_at"):
        meta["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    meta = save_meta(doc_id, meta)

    rules = load_rules(doc_id)
    claude_path = root / CLAUDE_NAME
    existing = claude_path.read_text(encoding="utf-8") if claude_path.exists() else ""
    _atomic_write(claude_path, _replace_marked(existing, render_claude_md(meta, rules)))

    skill_path = root / SKILL_REL
    if not skill_path.exists():
        _atomic_write(skill_path, render_skill())

    if not (root / RULES_NAME).exists():
        _atomic_write(root / RULES_NAME, json.dumps(default_rules(), indent=2) + "\n")

    write_mcp_config(doc_id)
    return root


def _deep_merge(base: Dict[str, Any], value: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, item in value.items():
        if isinstance(item, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], item)
        else:
            result[key] = item
    return result


def _normalize_rules(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("rules must be an object")
    rules = _deep_merge(default_rules(), raw)
    if rules.get("mode") not in ("blank", "template"):
        rules["mode"] = "blank"
    if not isinstance(rules.get("language"), str) or not rules["language"].strip():
        rules["language"] = "vi"
    for key in ("body", "headings", "title", "subtitle"):
        if not isinstance(rules.get(key), dict):
            rules[key] = copy.deepcopy(DEFAULT_RULES.get(key, {}))
    for name, spec in list(rules["headings"].items()):
        if not re.match(r"^HEADING_[1-6]$", str(name)):
            rules["headings"].pop(name, None)
        elif not isinstance(spec, dict):
            rules["headings"][name] = {}
    rules["configured"] = bool(rules.get("configured"))
    rules["template_document_id"] = str(rules.get("template_document_id") or "")
    rules["numbering"] = str(rules.get("numbering") or "")
    rules["notes"] = str(rules.get("notes") or "")
    return rules


def rules_path(doc_id: str) -> Path:
    return workspace_dir(doc_id) / RULES_NAME


def load_rules(doc_id: str) -> Dict[str, Any]:
    raw = _read_json(rules_path(doc_id), {})
    try:
        return _normalize_rules(raw)
    except ValueError:
        return default_rules()


def save_rules(doc_id: str, rules: Dict[str, Any]) -> Dict[str, Any]:
    root = _ensure_dirs(doc_id)
    normalized = _normalize_rules(rules)
    normalized["configured"] = True
    _atomic_write(root / RULES_NAME, json.dumps(normalized, indent=2) + "\n")

    meta = load_meta(doc_id)
    claude_path = root / CLAUDE_NAME
    existing = claude_path.read_text(encoding="utf-8") if claude_path.exists() else ""
    _atomic_write(claude_path, _replace_marked(existing, render_claude_md(meta, normalized)))
    return normalized


def attached_dirs(doc_id: str) -> List[str]:
    return load_meta(doc_id).get("attached_dirs", [])


def set_attached_dirs(doc_id: str, values: List[str]) -> List[str]:
    result: List[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved == Path("/") or not resolved.is_dir():
            continue
        if str(resolved) not in result:
            result.append(str(resolved))
    meta = load_meta(doc_id)
    meta["attached_dirs"] = result
    save_meta(doc_id, meta)
    return result


def add_attached_dir(doc_id: str, value: str) -> List[str]:
    return set_attached_dirs(doc_id, attached_dirs(doc_id) + [value])


def remove_attached_dir(doc_id: str, value: str) -> List[str]:
    target = str(Path(value).expanduser().resolve()) if value else ""
    return set_attached_dirs(doc_id, [item for item in attached_dirs(doc_id) if item != target])


def allowed_tools(doc_id: str) -> List[str]:
    return load_meta(doc_id).get("allowed_tools", [])


def add_allowed_tool(doc_id: str, name: str) -> List[str]:
    if not name:
        return allowed_tools(doc_id)
    meta = load_meta(doc_id)
    values = [item for item in meta.get("allowed_tools", []) if item]
    if name not in values:
        values.append(name)
    meta["allowed_tools"] = values
    save_meta(doc_id, meta)
    return values


def knowledge_files(doc_id: str) -> List[Dict[str, Any]]:
    root = workspace_dir(doc_id) / "knowledge"
    if not root.is_dir():
        return []
    files: List[Dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append(
            {
                "path": str(path.relative_to(workspace_dir(doc_id))).replace(os.sep, "/"),
                "size": stat.st_size,
                "modified": int(stat.st_mtime),
            }
        )
    return files[:200]


def list_files(doc_id: str) -> List[Dict[str, Any]]:
    root = workspace_dir(doc_id)
    if not root.is_dir():
        return []
    files: List[Dict[str, Any]] = []
    for rel in (CLAUDE_NAME, RULES_NAME, ".mcp.json", SKILL_REL):
        path = root / rel
        if path.is_file():
            files.append(
                {
                    "path": rel.replace(os.sep, "/"),
                    "size": path.stat().st_size,
                    "modified": int(path.stat().st_mtime),
                }
            )
    files.extend(knowledge_files(doc_id))
    return files


ALLOWED_TEXT = {
    CLAUDE_NAME,
    RULES_NAME,
    ".mcp.json",
    SKILL_REL.replace(os.sep, "/"),
}


def safe_join(doc_id: str, rel: str) -> Path:
    root = workspace_dir(doc_id).resolve()
    candidate = (root / str(rel or "")).resolve()
    if candidate != root and not str(candidate).startswith(str(root) + os.sep):
        raise ValueError("path escapes the workspace")
    return candidate


def read_file(doc_id: str, rel: str) -> Dict[str, Any]:
    normalized = str(rel or "").replace("\\", "/").lstrip("/")
    if normalized not in ALLOWED_TEXT and not normalized.startswith("knowledge/"):
        raise ValueError("file is not readable")
    path = safe_join(doc_id, normalized)
    if not path.is_file():
        raise FileNotFoundError(normalized)
    if path.stat().st_size > 1_000_000:
        raise ValueError("file is larger than 1 MB")
    return {"path": normalized, "content": path.read_text(encoding="utf-8", errors="replace")}


def write_file(doc_id: str, rel: str, content: str) -> Dict[str, Any]:
    normalized = str(rel or "").replace("\\", "/").lstrip("/")
    if normalized not in ALLOWED_TEXT and not normalized.startswith("knowledge/"):
        raise ValueError("file is not writable")
    if len(content.encode("utf-8")) > 1_000_000:
        raise ValueError("file is larger than 1 MB")
    if normalized == RULES_NAME:
        data = json.loads(content)
        saved = save_rules(doc_id, data)
        return {"path": normalized, "content": json.dumps(saved, indent=2) + "\n"}
    path = safe_join(doc_id, normalized)
    _atomic_write(path, content)
    return {"path": normalized, "content": content}


def mcp_config(doc_id: str) -> Dict[str, Any]:
    env = {
        "KEY_ROUTER_TOOL_DATA": str(state.state_dir()),
        "DOCS_TOOL_DATA": str(state.state_dir()),
        "DOCS_TOOL_WORKSPACE": workspace_path(doc_id),
        "DOCS_TOOL_DOC_ID": doc_id,
        "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
    }
    return {
        "mcpServers": {
            "gdocs-bridge": {
                "type": "stdio",
                "command": sys.executable,
                "args": ["-m", "docs_tool.mcp"],
                "env": env,
            }
        }
    }


def write_mcp_config(doc_id: str) -> Path:
    path = workspace_dir(doc_id) / ".mcp.json"
    _atomic_write(path, json.dumps(mcp_config(doc_id), indent=2) + "\n")
    return path


# ------------------------------------------------------------------ sessions


def sessions_path(doc_id: str) -> Path:
    return workspace_dir(doc_id) / "sessions.json"


def load_sessions(doc_id: str) -> List[Dict[str, Any]]:
    raw = _read_json(sessions_path(doc_id), [])
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        session_id = item.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            continue
        result.append(
            {
                "session_id": session_id,
                "title": str(item.get("title") or ""),
                "created_at": str(item.get("created_at") or ""),
                "last_used_at": str(item.get("last_used_at") or ""),
                "doc_id": str(item.get("doc_id") or doc_id),
            }
        )
    return result


def save_sessions(doc_id: str, sessions: List[Dict[str, Any]]) -> None:
    _atomic_write(sessions_path(doc_id), json.dumps(sessions, indent=2) + "\n")


def upsert_session(doc_id: str, session_id: str, title: str = "", touch: bool = True) -> Dict[str, Any]:
    sessions = load_sessions(doc_id)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for item in sessions:
        if item["session_id"] == session_id:
            if title:
                item["title"] = title
            if touch:
                item["last_used_at"] = now
            save_sessions(doc_id, sessions)
            return item
    entry = {
        "session_id": session_id,
        "title": title or "",
        "created_at": now,
        "last_used_at": now if touch else "",
        "doc_id": doc_id,
    }
    sessions.append(entry)
    save_sessions(doc_id, sessions)
    return entry


def remove_session(doc_id: str, session_id: str) -> None:
    save_sessions(doc_id, [item for item in load_sessions(doc_id) if item["session_id"] != session_id])


def transcript_path(doc_id: str, session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:120] or "session"
    return workspace_dir(doc_id) / "transcripts" / f"{safe}.jsonl"


def append_transcript(doc_id: str, session_id: str, event: Dict[str, Any]) -> None:
    path = transcript_path(doc_id, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def load_transcript(doc_id: str, session_id: str) -> List[Dict[str, Any]]:
    path = transcript_path(doc_id, session_id)
    if not path.is_file():
        return []
    events: List[Dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return events
