import pytest

from docs_tool import terminal


def test_mcp_config_points_at_the_module():
    config = terminal.mcp_config()
    server = config["mcpServers"]["gdocs-bridge"]
    assert server["args"] == ["-m", "docs_tool.mcp"]
    assert server["env"]["PYTHONPATH"]
    assert server["env"]["DOCS_TOOL_DATA"]
    assert server["env"]["KEY_ROUTER_TOOL_DATA"] == server["env"]["DOCS_TOOL_DATA"]


def test_bash_command_spec():
    spec = terminal.command_spec("bash")
    assert spec["command"] == "bash"
    assert spec["fallback"] is False


def test_missing_claude_falls_back_to_shell(monkeypatch):
    monkeypatch.setattr(terminal.shutil, "which", lambda name: None)
    spec = terminal.command_spec("claude")
    assert spec["fallback"] is True
    assert spec["command"] == "bash"
    assert "not found" in spec["message"]


def test_cwd_outside_allowed_roots_is_rejected(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    blocked = tmp_path / "blocked"
    allowed.mkdir()
    blocked.mkdir()
    monkeypatch.setattr(terminal, "_candidate_roots", lambda: [allowed.resolve()])
    with pytest.raises(terminal.TerminalError):
        terminal.allowed_cwd(str(blocked))

    assert terminal.allowed_cwd(str(allowed)) == allowed.resolve()


def test_tool_dir_is_allowed():
    resolved = terminal.allowed_cwd(str(terminal.tool_dir()))
    assert resolved == terminal.tool_dir().resolve()


def test_sessions_registry_shape():
    assert isinstance(terminal.list_sessions(), list)
