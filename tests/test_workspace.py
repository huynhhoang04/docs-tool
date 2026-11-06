import json

import pytest

from docs_tool import workspace

from conftest import load_doc


def test_ensure_workspace_creates_generated_files():
    root = workspace.ensure_workspace("doc-1", title="My Doc")
    assert root.is_dir()
    assert (root / "CLAUDE.md").is_file()
    assert (root / workspace.SKILL_REL).is_file()
    assert (root / "docs-rules.json").is_file()
    assert (root / "knowledge").is_dir()
    assert (root / ".mcp.json").is_file()

    claude = (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert workspace.MARK_BEGIN in claude
    assert "gdocs-bridge" in claude
    assert "My Doc" in claude

    skill = (root / workspace.SKILL_REL).read_text(encoding="utf-8")
    assert skill.startswith("---")
    assert "name: google-docs" in skill
    assert "gdocs_rules_save" in skill


def test_marker_block_preserves_user_notes():
    root = workspace.ensure_workspace("doc-1", title="My Doc")
    path = root / "CLAUDE.md"
    path.write_text("# My own notes\n\nKeep this.\n\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    workspace.save_rules("doc-1", {"configured": True, "language": "en"})
    text = path.read_text(encoding="utf-8")
    assert "# My own notes" in text
    assert "Keep this." in text
    assert text.count(workspace.MARK_BEGIN) == 1
    assert "Reply in en" in text


def test_rules_round_trip_and_normalization():
    workspace.ensure_workspace("doc-1")
    saved = workspace.save_rules(
        "doc-1",
        {
            "mode": "template",
            "template_document_id": "tpl",
            "language": "vi",
            "body": {"font": "Times New Roman", "size": 13},
            "headings": {"HEADING_1": {"size": 16}, "NOT_A_HEADING": {"size": 99}},
        },
    )
    assert saved["configured"] is True
    assert saved["mode"] == "template"
    assert "NOT_A_HEADING" not in saved["headings"]
    loaded = workspace.load_rules("doc-1")
    assert loaded["body"]["size"] == 13
    assert loaded["template_document_id"] == "tpl"


def test_attached_dirs_are_validated(tmp_path):
    workspace.ensure_workspace("doc-1")
    good = tmp_path / "notes"
    good.mkdir()
    result = workspace.set_attached_dirs("doc-1", [str(good), str(tmp_path / "missing")])
    assert result == [str(good.resolve())]
    assert workspace.attached_dirs("doc-1") == result

    removed = workspace.remove_attached_dir("doc-1", str(good))
    assert removed == []


def test_files_and_traversal(tmp_path):
    root = workspace.ensure_workspace("doc-1")
    knowledge = root / "knowledge" / "notes.md"
    knowledge.write_text("hello", encoding="utf-8")

    listing = workspace.list_files("doc-1")
    assert any(item["path"] == "knowledge/notes.md" for item in listing)

    read = workspace.read_file("doc-1", "knowledge/notes.md")
    assert read["content"] == "hello"

    written = workspace.write_file("doc-1", "knowledge/new.md", "new")
    assert written["content"] == "new"

    with pytest.raises(ValueError):
        workspace.read_file("doc-1", "../outside.txt")
    with pytest.raises(ValueError):
        workspace.write_file("doc-1", "secret.txt", "no")


def test_sessions_and_transcripts():
    workspace.ensure_workspace("doc-1")
    entry = workspace.upsert_session("doc-1", "abc", title="")
    assert entry["session_id"] == "abc"
    workspace.upsert_session("doc-1", "abc", title="Renamed")
    sessions = workspace.load_sessions("doc-1")
    assert sessions[0]["title"] == "Renamed"

    workspace.append_transcript("doc-1", "abc", {"type": "user", "text": "hi"})
    events = workspace.load_transcript("doc-1", "abc")
    assert events[0]["text"] == "hi"

    workspace.remove_session("doc-1", "abc")
    assert workspace.load_sessions("doc-1") == []


def test_mcp_config_targets_this_workspace():
    workspace.ensure_workspace("doc-1")
    config = workspace.mcp_config("doc-1")
    server = config["mcpServers"]["gdocs-bridge"]
    assert server["args"] == ["-m", "docs_tool.mcp"]
    assert server["env"]["DOCS_TOOL_DOC_ID"] == "doc-1"
    assert server["env"]["DOCS_TOOL_WORKSPACE"] == workspace.workspace_path("doc-1")
