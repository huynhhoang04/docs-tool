# Google Docs bridge + VS Code launcher

A key-router tool with two halves:

* **Left** — the Google Doc: picker, Google/Rendered preview, revisions.
* **Right** — a small launcher: manage directories, initialize them for Claude Code, manage the `gdocs-bridge` MCP server, check VS Code/CLI/extension versions, and open VS Code, the document in the VS Code Simple Browser, and Claude Code with a document prompt.

The agent itself runs in the **Claude Code VS Code extension** (`anthropic.claude-code`), not inside this tool. That is where images, slash commands, skills and session management live. This tool supplies the Google Docs MCP server (`gdocs_*`) and configures the workspace.

## What this tool does not do

* No chat panel, no terminal, no workspace-per-document, no sessions.
* No document-rules form or template system. Write a `rule.md` in the directory yourself; `CLAUDE.md` and the skill tell Claude to read it.
* It does not install the Claude CLI or the VS Code extension. It only shows whether they are present and their versions.

## Requires

* Python 3.11+
* A Google Cloud **Desktop app** OAuth client with the Docs API and Drive API enabled
* VS Code with the **Claude Code** extension (`anthropic.claude-code`)
* `code` and `claude` in `PATH` (the `code` binary can be set in Settings)
* Node only to rebuild the UI

## Run

```bash
pip install -r requirements.txt
python -m docs_tool --port 9110

python -m pytest -q
```

First run:

1. **Settings** → paste the OAuth client ID/secret → **Connect Google**.
2. **Agent → Directories** → add an absolute path → **Initialize**.
3. **Agent → MCP server** → **Install user-scope MCP** (recommended, one time).
4. Pick a Google Doc in the header, then **Open VS Code**, **Open doc in VS Code browser**, **Open Claude Code**, or **Launch all**.

key-router sets these environment variables when it starts the tool:

| Variable | Meaning |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth client for the Desktop app |
| `KEY_ROUTER_URL` | key-router base URL (credential storage) |
| `KEY_ROUTER_TOOL_TOKEN` | per-start session token; required by `/api/*` |
| `KEY_ROUTER_TOOL_DATA` | persistent data directory (default `.key-router/data/docs-tool`) |
| `TOOL_DIR` | installation directory |

## Directories

Directories are a **global list**; they are not tied to a Google Doc. `Initialize` is idempotent and writes:

```
<dir>/
  CLAUDE.md                         marker block; user text outside it is preserved
  .claude/skills/google-docs/SKILL.md
  .claude/settings.local.json       enableAllProjectMcpServers + permissions.allow
  .mcp.json                         gdocs-bridge stdio config
```

It never creates `rule.md` or a rules JSON. `rule.md` is yours; the skill and `CLAUDE.md` read it if present.

## MCP

`gdocs-bridge` is a stdio server (`python -m docs_tool.mcp`). Two scopes:

* **Project** — the `.mcp.json` written by `Initialize`. Claude Code may ask for approval once per project.
* **User** — `Install user-scope MCP` runs `claude mcp add --scope user gdocs-bridge ...`, which writes to `~/.claude.json` and is available in every project without approval. Recommended for VS Code.

The panel shows both states, can run `claude mcp list` in the selected directory, and copies the JSON.

The server env is `KEY_ROUTER_TOOL_DATA` / `DOCS_TOOL_DATA` (data dir, where the Google token lives) and `PYTHONPATH` (tool dir). It does **not** need the HTTP server; the MCP process talks to Google directly.

MCP tools:

`gdocs_list`, `gdocs_get`, `gdocs_outline`, `gdocs_create`, `gdocs_append`, `gdocs_insert`, `gdocs_replace`, `gdocs_format`, `gdocs_delete_range`, `gdocs_batch`, `gdocs_export`, `gdocs_audit`, `gdocs_apply_style`, `gdocs_set_paragraph_style`, `gdocs_clear_formatting`.

## Format engine

Kept because it is what makes docs edits effective:

* `gdocs_audit` — named styles, direct formatting, fake headings, missing heading styles, mixed fonts/sizes, manual numbering.
* `gdocs_apply_style` — apply a named style and style spec to a scope. `clear_direct: true` resets bold/size/color/font/background/link to the paragraph's named style; paragraph style is written before text style.
* `gdocs_set_paragraph_style` — fix one paragraph (for example a `HEADING_2` that should be `NORMAL_TEXT`).
* `gdocs_clear_formatting` — reset a scope to `NORMAL_TEXT`.

Every write uses `writeControl.requiredRevisionId`, re-reads the document and returns `warnings`/`needs_review`. Anchors (`after_heading`, `after_text`, `index`, `end`) are the safe way to write; the agent should never guess indexes.

## VS Code integration

* **Open VS Code** — runs `code <dir>`.
* **Open doc in VS Code browser** — the Claude extension has no browser command; a tiny helper extension (`docs-tool.docs-tool-launcher`) registers
  `vscode://docs-tool.docs-tool-launcher/open-browser?url=...` and calls `simpleBrowser.show`.
  Install it from the panel (built as a VSIX and installed with `code --install-extension`). If it is missing, the button falls back to the external browser.
* **Open Claude Code** — opens the folder, then
  `vscode://anthropic.claude-code/open?prompt=<urlencoded>` (the extension's URI handler calls `claude-vscode.primaryEditor.open`).
  The prompt contains the doc URL/ID and the instruction to read `rule.md` and use the `gdocs_*` tools with anchors/audit/verify.
* **Launch all** — VS Code, Simple Browser, Claude; each step is reported in a small log.

## CLI

```bash
python -m docs_tool.cli list --query "spec" --limit 20
python -m docs_tool.cli get <doc_id> --format outline
python -m docs_tool.cli append <doc_id> --markdown-file notes.md
python -m docs_tool.cli insert <doc_id> --after-heading "Results" --markdown-file section.md
python -m docs_tool.cli replace <doc_id> --find old --replace new
python -m docs_tool.cli audit <doc_id>
python -m docs_tool.cli apply-style <doc_id> --named-style NORMAL_TEXT --dry-run
python -m docs_tool.cli export <doc_id> --format pdf
python -m docs_tool.cli auth-status
```

## UI

`static/` holds the built UI. After changing `webui/src`:

```bash
cd webui && npm install && npm run build
```

Right tabs: **Agent** (status, directories, launch, MCP) and **Audit** (format report with a Fix button per paragraph). The doc pane stays on the left; **Rendered** is the default mirror, **Google** is the Drive preview cross-check.

## Google Cloud setup

1. Enable **Google Docs API** and **Google Drive API**.
2. OAuth consent screen: External, Testing, add your account as a test user.
3. Create an OAuth client ID of type **Desktop app**.
4. Paste the ID/secret into Settings, then Connect.

Scopes: `documents`, `drive.metadata.readonly`, `drive.readonly`, `drive.file`. The "Google hasn't verified this app" notice is expected in Testing.

## Install from key-router

Register the folder in the dashboard's Tools tab, or:

```bash
curl -X POST http://127.0.0.1:<key-router-port>/api/tools/install \
  -H 'Content-Type: application/json' \
  -d '{"local_path": "'"$PWD"'"}'
```

`tool.json` declares `default_port: 9110`.

## Tests

`python -m pytest -q` covers auth/refresh, Drive, markdown ↔ Docs, anchors, revisions, the format audit/style engine, MCP tools, directory initialization, MCP user/project config, VSIX packaging and launch command construction. CI runs Linux + Windows and builds the UI on Linux.

## Limitations

* Chat/sessions/images are in the Claude extension, not here.
* Windows/macOS URI opening uses `start`/`open`; the launcher is primarily tested on Linux.
* The Simple Browser helper may need a VS Code reload after the first install.
* Claude Code cannot change Google Docs named-style definitions, list/table style definitions, comments, or suggestion mode through the API.
* The tool shows versions; it does not install or update the CLI/extension.
