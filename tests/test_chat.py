import asyncio
from types import SimpleNamespace

import pytest

from claude_agent_sdk import types as T

from docs_tool import chat, state, workspace


class FakeOptions:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def make_sdk(script=None, sessions=None, rename_calls=None):
    holder = {"clients": []}

    class Client:
        def __init__(self, options):
            self.options = options
            self.queries = []
            self.script = list(script or [])
            self.interrupted = False
            self.disconnected = False
            holder["clients"].append(self)

        async def connect(self):
            self.connected = True

        async def query(self, prompt):
            async for message in prompt:
                self.queries.append(message)

        async def receive_response(self):
            for message in self.script:
                yield message

        async def interrupt(self):
            self.interrupted = True

        async def disconnect(self):
            self.disconnected = True

        async def set_permission_mode(self, mode):
            self.mode = mode

        async def set_model(self, model):
            self.model = model

    def rename_session(session_id, title, directory=None):
        if rename_calls is not None:
            rename_calls.append((session_id, title, directory))

    sdk = SimpleNamespace(
        ClaudeAgentOptions=FakeOptions,
        ClaudeSDKClient=Client,
        list_sessions=lambda **kwargs: list(sessions or []),
        rename_session=rename_session,
    )
    return sdk, holder


@pytest.fixture(autouse=True)
def fresh_manager(monkeypatch):
    manager = chat.ChatManager()
    monkeypatch.setattr(chat, "manager", manager)
    return manager


def _messages(session_id):
    return [
        T.StreamEvent("u1", session_id, {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}}),
        T.AssistantMessage(
            [T.TextBlock("Hello"), T.ToolUseBlock("t1", "gdocs_audit", {"document_id": "doc"})],
            "fake-model",
            session_id=session_id,
        ),
        T.UserMessage([T.ToolResultBlock("t1", "ok", False)]),
        T.ResultMessage(
            "success", 1, 1, False, 1, session_id, result="Hello", total_cost_usd=0.01, terminal_reason="completed"
        ),
    ]


def test_options_wire_the_workspace_and_mcp(monkeypatch):
    fake, _holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)

    session = chat.manager.create("doc-1", title="Doc")
    workspace.add_attached_dir("doc-1", str(workspace.workspace_dir("doc-1") / "knowledge"))
    options = session._options(fake)

    assert options.cwd == str(workspace.workspace_dir("doc-1"))
    assert options.permission_mode in ("acceptEdits", "default")
    assert options.include_partial_messages is True
    assert "mcp__gdocs-bridge__*" in options.allowed_tools
    assert options.mcp_servers["gdocs-bridge"]["env"]["DOCS_TOOL_DOC_ID"] == "doc-1"
    assert options.session_id == session.session_id
    assert options.skills == ["google-docs"]
    assert options.add_dirs

    session.resume = True
    resumed = session._options(fake)
    assert resumed.resume == session.session_id
    assert getattr(resumed, "session_id", None) is None


def test_send_streams_events_and_persists_transcript(monkeypatch):
    fake, holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)

    session = chat.manager.create("doc-1", title="Doc")
    placeholder = _messages(session.session_id)

    class Scripted(FakeOptions):
        pass

    # The client reads its script at construction time; rebuild the SDK now
    # that the session id is known.
    fake, holder = make_sdk(placeholder)
    monkeypatch.setattr(chat, "_sdk", lambda: fake)

    asyncio.run(session.send("Xin chào"))

    types = [event["type"] for event in session.events]
    assert "user" in types
    assert "assistant_delta" in types
    assert "assistant_text" in types
    assert "tool_use" in types
    assert "tool_result" in types
    assert "result" in types
    assert "done" in types
    assert session.status == "idle"

    client = holder["clients"][0]
    assert client.queries[0]["message"]["content"] == "Xin chào"

    stored = workspace.load_transcript("doc-1", session.session_id)
    stored_types = [event["type"] for event in stored]
    assert "user" in stored_types
    assert "assistant_text" in stored_types
    assert "assistant_delta" not in stored_types
    assert "result" in stored_types


def test_images_become_base64_content_blocks(monkeypatch):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    upload = chat.save_upload("shot.png", png)

    fake, holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1")

    asyncio.run(session.send("look", [upload["id"]]))
    content = holder["clients"][0].queries[0]["message"]["content"]
    assert isinstance(content, list)
    assert content[0] == {"type": "text", "text": "look"}
    assert content[1]["type"] == "image"
    assert content[1]["source"]["media_type"] == "image/png"
    assert content[1]["source"]["type"] == "base64"


def test_permission_allow_always_is_persisted(monkeypatch):
    fake, _holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1")

    async def scenario():
        queue, _replay = session.subscribe()
        task = asyncio.create_task(
            session._can_use_tool("Bash", {"command": "echo hi"}, SimpleNamespace(title="Run a command"))
        )
        event = await asyncio.wait_for(queue.get(), 2)
        assert event["type"] == "permission_request"
        assert event["tool"] == "Bash"
        assert chat.manager.resolve_permission(event["request_id"], True, always=True) is True
        return await asyncio.wait_for(task, 2)

    result = asyncio.run(scenario())
    assert result.behavior == "allow"
    assert "Bash" in session.allowed_always
    assert "Bash" in workspace.allowed_tools("doc-1")


def test_permission_deny(monkeypatch):
    fake, _holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1")

    async def scenario():
        queue, _replay = session.subscribe()
        task = asyncio.create_task(session._can_use_tool("Bash", {"command": "rm -rf /"}, SimpleNamespace()))
        event = await asyncio.wait_for(queue.get(), 2)
        chat.manager.resolve_permission(event["request_id"], False, always=False)
        return await asyncio.wait_for(task, 2)

    result = asyncio.run(scenario())
    assert result.behavior == "deny"
    assert "Bash" not in session.allowed_always


def test_permission_without_subscriber_is_denied(monkeypatch):
    fake, _holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1")
    result = asyncio.run(session._can_use_tool("Bash", {}, SimpleNamespace()))
    assert result.behavior == "deny"


def test_list_sessions_merges_sdk_and_local_metadata(monkeypatch):
    fake, _holder = make_sdk(
        sessions=[
            SimpleNamespace(
                session_id="sdk-session",
                summary="SDK summary",
                first_prompt="hello",
                last_modified=9_999_999_999_999,
                custom_title=None,
                created_at=100,
            )
        ]
    )
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1", title="Local session")
    sessions = chat.manager.list_sessions("doc-1")
    ids = {item["session_id"] for item in sessions}
    assert "sdk-session" in ids
    assert session.session_id in ids
    assert sessions[0]["session_id"] == "sdk-session"


def test_rename_updates_local_metadata(monkeypatch):
    calls = []
    fake, _holder = make_sdk(rename_calls=calls)
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    chat.manager.rename("doc-1", "sdk-session", "New name")
    assert calls[0][0] == "sdk-session"
    assert calls[0][1] == "New name"
    stored = workspace.load_sessions("doc-1")
    assert stored[0]["title"] == "New name"


def test_interrupt_calls_the_client(monkeypatch):
    fake, holder = make_sdk()
    monkeypatch.setattr(chat, "_sdk", lambda: fake)
    session = chat.manager.create("doc-1")

    class ConnectedClient:
        def __init__(self):
            self.interrupted = False

        async def interrupt(self):
            self.interrupted = True

    client = ConnectedClient()
    session.client = client
    asyncio.run(session.interrupt())
    assert client.interrupted is True
