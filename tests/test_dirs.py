import json
import zipfile

import pytest

from docs_tool import dirs, state


def test_add_init_and_status(tmp_path):
    target = tmp_path / "work"
    target.mkdir()

    entry = dirs.add_directory(str(target))
    assert entry["initialized"] is False
    assert dirs.list_directories()[0]["path"] == str(target.resolve())

    entry = dirs.ensure_directory(str(target))
    assert entry["initialized"] is True
    assert all(entry["files"].values())

    claude = (target / "CLAUDE.md").read_text(encoding="utf-8")
    assert "gdocs-bridge" in claude
    assert "rule.md" in claude
    assert dirs.MARK_BEGIN in claude

    skill = (target / dirs.SKILL_REL).read_text(encoding="utf-8")
    assert skill.startswith("---")
    assert "name: google-docs" in skill
    assert "gdocs_audit" in skill
    assert "gdocs_table_cells" in skill
    assert "FORBIDDEN" in skill
    assert "tools/docs-tool" in claude
    assert "gdocs_table_cells" in claude

    mcp = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))
    server = mcp["mcpServers"]["gdocs-bridge"]
    assert server["args"] == ["-m", "docs_tool.mcp"]
    assert server["env"]["DOCS_TOOL_DATA"]

    settings = json.loads((target / dirs.SETTINGS_REL).read_text(encoding="utf-8"))
    assert settings["enableAllProjectMcpServers"] is True
    assert "mcp__gdocs-bridge__*" in settings["permissions"]["allow"]
    tool_root = dirs.TOOL_DIR.resolve().as_posix().lstrip("/")
    assert f"Read(//{tool_root}/**)" in settings["permissions"]["deny"]
    assert "gdocs-bridge" in settings["enabledMcpjsonServers"]

    assert not (target / "docs-rules.json").exists()
    assert not (target / "rule.md").exists()


def test_init_is_idempotent_and_preserves_user_content(tmp_path):
    target = tmp_path / "work"
    target.mkdir()
    (target / "rule.md").write_text("My own rules", encoding="utf-8")
    (target / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}), encoding="utf-8"
    )
    (target / dirs.SETTINGS_REL).parent.mkdir(parents=True, exist_ok=True)
    (target / dirs.SETTINGS_REL).write_text(
        json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "keep": 2}), encoding="utf-8"
    )

    dirs.ensure_directory(str(target))
    claude = target / "CLAUDE.md"
    claude.write_text("# My notes\n\nKeep me.\n\n" + claude.read_text(encoding="utf-8"), encoding="utf-8")

    dirs.ensure_directory(str(target))

    text = claude.read_text(encoding="utf-8")
    assert "# My notes" in text
    assert "Keep me." in text
    assert text.count(dirs.MARK_BEGIN) == 1

    assert (target / "rule.md").read_text(encoding="utf-8") == "My own rules"

    mcp = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))
    assert "other" in mcp["mcpServers"]
    assert "gdocs-bridge" in mcp["mcpServers"]
    assert mcp["keep"] == 1

    settings = json.loads((target / dirs.SETTINGS_REL).read_text(encoding="utf-8"))
    assert settings["keep"] == 2
    assert "Bash(ls)" in settings["permissions"]["allow"]
    assert "mcp__gdocs-bridge__*" in settings["permissions"]["allow"]


def test_remove_directory(tmp_path):
    target = tmp_path / "work"
    target.mkdir()
    dirs.add_directory(str(target))
    assert dirs.remove_directory(str(target)) == []
    assert state.load_state()["dirs"] == []


def test_invalid_directory_is_rejected(tmp_path):
    with pytest.raises(dirs.LaunchError):
        dirs.add_directory(str(tmp_path / "missing"))


def test_user_scope_mcp_install_and_remove(tmp_path, monkeypatch):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}), encoding="utf-8"
    )
    monkeypatch.setattr(dirs, "_user_claude_json", lambda: claude_json)
    monkeypatch.setattr(dirs, "_claude_binary", lambda: "")
    monkeypatch.setattr(dirs, "_run", lambda args, timeout=15: {"ok": True, "stdout": "", "stderr": "", "code": 0})

    status = dirs.install_user_mcp()
    assert status["installed"] is True
    data = json.loads(claude_json.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"]
    assert data["mcpServers"]["gdocs-bridge"]["args"] == ["-m", "docs_tool.mcp"]
    assert data["keep"] == 1
    assert (tmp_path / ".claude.json.docs-tool.bak").is_file()

    status = dirs.remove_user_mcp()
    assert status["installed"] is False
    data = json.loads(claude_json.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"]
    assert "gdocs-bridge" not in data["mcpServers"]
    assert data["keep"] == 1


def test_invalid_user_json_is_not_overwritten(tmp_path, monkeypatch):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(dirs, "_user_claude_json", lambda: claude_json)
    monkeypatch.setattr(dirs, "_claude_binary", lambda: "")
    with pytest.raises(dirs.LaunchError):
        dirs.install_user_mcp()
    assert claude_json.read_text(encoding="utf-8") == "{not json"


def test_user_scope_uses_claude_mcp_add(monkeypatch):
    commands = []

    def fake_run(args, timeout=15):
        commands.append(args)
        return {"ok": True, "stdout": "Added stdio MCP server", "stderr": "", "code": 0}

    monkeypatch.setattr(dirs, "_claude_binary", lambda: "/usr/bin/claude")
    monkeypatch.setattr(dirs, "_run", fake_run)
    monkeypatch.setattr(
        dirs, "user_mcp_status", lambda: {"installed": True, "server": {}, "path": "/x", "exists": True}
    )
    status = dirs.install_user_mcp()
    assert status["installed"] is True
    add = [command for command in commands if command[:3] == ["/usr/bin/claude", "mcp", "add"]][0]
    assert "--scope" in add and "user" in add
    assert "gdocs-bridge" in add
    assert add[-2:] == ["-m", "docs_tool.mcp"]


def test_build_helper_vsix_has_expected_files():
    path = dirs.build_helper_vsix()
    assert path.is_file()
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        assert {
            "[Content_Types].xml",
            "extension.vsixmanifest",
            "extension/package.json",
            "extension/extension.js",
        } <= names
        package = json.loads(archive.read("extension/package.json"))
        assert package["publisher"] == "docs-tool"
        assert package["activationEvents"] == ["onUri"]
        js = archive.read("extension/extension.js").decode("utf-8")
        assert "simpleBrowser.show" in js
        assert "registerUriHandler" in js


def test_detect_parses_versions(monkeypatch):
    dirs._detect_cache["value"] = None
    monkeypatch.setattr(dirs, "_code_binary", lambda: "code")
    monkeypatch.setattr(dirs, "_claude_binary", lambda: "claude")
    monkeypatch.setattr(dirs, "user_mcp_status", lambda: {"installed": False, "server": None, "path": "", "exists": False})

    def fake_run(args, timeout=15):
        if args == ["code", "--version"]:
            return {"ok": True, "stdout": "1.129.1\nhash\nx64\n", "stderr": "", "code": 0}
        if args[:2] == ["code", "--list-extensions"]:
            return {
                "ok": True,
                "stdout": "anthropic.claude-code@2.1.318\ndocs-tool.docs-tool-launcher@0.0.1\n",
                "stderr": "",
                "code": 0,
            }
        if args == ["claude", "--version"]:
            return {"ok": True, "stdout": "2.1.318 (Claude Code)\n", "stderr": "", "code": 0}
        return {"ok": True, "stdout": "", "stderr": "", "code": 0}

    monkeypatch.setattr(dirs, "_run", fake_run)
    info = dirs.detect(force=True)
    assert info["code"]["version"] == "1.129.1"
    assert info["claude"]["version"] == "2.1.318 (Claude Code)"
    assert info["extension"]["installed"] is True
    assert info["extension"]["version"] == "2.1.318"
    assert info["helper"]["installed"] is True


def test_open_vscode_and_uris_use_expected_commands(tmp_path, monkeypatch):
    commands = []

    def fake_run(args, timeout=15):
        commands.append(args)
        return {"ok": True, "stdout": "", "stderr": "", "code": 0}

    monkeypatch.setattr(dirs, "_code_binary", lambda: "/usr/bin/code")
    monkeypatch.setattr(dirs, "_run", fake_run)
    target = tmp_path / "work"
    target.mkdir()

    result = dirs.open_vscode(str(target))
    assert result["ok"] is True
    assert commands[0] == ["/usr/bin/code", str(target.resolve())]

    monkeypatch.setattr(dirs, "detect", lambda force=False: {"helper": {"installed": True}, "extension": {"installed": True}})
    monkeypatch.setattr(dirs.platform, "system", lambda: "Linux")
    monkeypatch.setattr(dirs.shutil, "which", lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None)

    dirs.open_browser("https://example.com/doc")
    assert commands[-1][0] == "/usr/bin/xdg-open"
    assert "vscode://docs-tool.docs-tool-launcher/open-browser?url=https%3A%2F%2Fexample.com%2Fdoc" in commands[-1][1]

    monkeypatch.setattr(dirs, "open_vscode", lambda path: {"ok": True})
    monkeypatch.setattr(dirs.time, "sleep", lambda seconds: None)
    dirs.open_claude(str(target), "https://example.com/doc", "doc-1")
    assert commands[-1][0] == "/usr/bin/xdg-open"
    assert commands[-1][1].startswith("vscode://anthropic.claude-code/open?prompt=")


def test_browser_rejects_non_http_urls(monkeypatch):
    monkeypatch.setattr(dirs, "detect", lambda force=False: {"helper": {"installed": True}})
    with pytest.raises(dirs.LaunchError):
        dirs.open_browser("file:///etc/passwd")


def test_launch_all_reports_steps(tmp_path, monkeypatch):
    target = tmp_path / "work"
    target.mkdir()
    monkeypatch.setattr(dirs, "open_vscode", lambda path: {"ok": True})
    monkeypatch.setattr(dirs, "open_browser", lambda url, fallback=True: {"ok": True})
    monkeypatch.setattr(dirs, "_open_claude_uri", lambda prompt: {"ok": True})
    monkeypatch.setattr(dirs.time, "sleep", lambda seconds: None)

    result = dirs.launch_all(str(target), "https://example.com/doc", "doc-1")
    assert result["ok"] is True
    assert [step["step"] for step in result["steps"]] == ["vscode", "browser", "claude"]
