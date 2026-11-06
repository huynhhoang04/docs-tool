# Google Docs bridge

A small tool for key-router that lets **Claude Code read and edit real Google Docs** while you watch the document. The UI is split in two: the Google Doc on the left, a Claude Code terminal on the right.

Standalone FastAPI backend + a React/Vite UI served from `static/`. Claude talks to the docs through an MCP stdio server (`gdocs_*` tools); a CLI covers agents that prefer shell.

The editing engine is deliberately conservative, because "format errors" in docs tools usually come from rebuilding the whole document, guessing indexes, or writing before reading:

* edits are surgical: one `batchUpdate` per logical operation at an anchor
* every offset is UTF-16 code units (emoji and non-BMP characters do not shift later edits)
* nested lists use leading tabs, and bullet creation runs last and back-to-front
* writes can carry `expected_revision_id`; a mismatch returns `409` with the current revision
* every write re-reads the document and returns `warnings` when text or styles do not match

## Requires

* Python 3.11+
* A Google Cloud **Desktop app** OAuth client with the Docs API and Drive API enabled
* `claude` in `PATH` for the embedded terminal (optional; the CLI/MCP still work without it)
* Node only if you rebuild the UI

## Run

```bash
pip install -r requirements.txt
python -m docs_tool --port 9110
# http://127.0.0.1:9110

# tests
python -m pytest tests/
```

First run:

1. Open **Settings** and paste the OAuth client ID and secret.
2. Press **Connect Google**, finish the sign-in in the popup tab.
3. Pick a document from the header, then press **Start** in the right pane.
4. Ask Claude to edit the doc; the left pane refreshes after every write.

key-router sets these environment variables when it starts the tool:

| Variable | Meaning |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth client for the Desktop app |
| `KEY_ROUTER_URL` | key-router base URL (credential storage) |
| `KEY_ROUTER_TOOL_TOKEN` | per-start session token; required by `/api/*` and the terminal WebSocket |
| `KEY_ROUTER_TOOL_DATA` | persistent data directory (default `.key-router/data/docs-tool`) |
| `TOOL_DIR` | installation directory |

The OAuth refresh token is stored in `google_token.json` (0600) inside the data directory and is never returned to the UI.

## Google Cloud setup

1. Create (or pick) a Google Cloud project.
2. Enable **Google Docs API** and **Google Drive API**.
3. Configure the OAuth consent screen: External, Testing, and add your Google account as a test user.
4. Create credentials → OAuth client ID → **Desktop app**.
5. Paste the client ID and secret into Settings, then Connect.

Scopes requested: `documents`, `drive.metadata.readonly`, `drive.readonly`, `drive.file`. The consent screen shows the standard "Google hasn't verified this app" notice while the app is in Testing; that is expected for personal use.

## Editing model

Anchors are the safe way to write. All of these are accepted by `gdocs_insert` / `docs_tool.cli insert`:

```json
{"type": "after_heading", "text": "Results"}
{"type": "before_heading", "text": "Appendix"}
{"type": "after_text", "text": "Total revenue"}
{"type": "index", "index": 42}
"end"
```

Add `"occurrence": 2` when several paragraphs match; an ambiguous anchor fails with the candidate list instead of guessing. `match_case` defaults to false. `dry_run: true` returns the exact `batchUpdate` requests without writing.

### MCP

`python -m docs_tool.mcp` exposes:

`gdocs_list`, `gdocs_get`, `gdocs_outline`, `gdocs_create`, `gdocs_append`, `gdocs_insert`, `gdocs_replace`, `gdocs_format`, `gdocs_delete_range`, `gdocs_batch`, `gdocs_export`

The terminal pane generates `claude --mcp-config <data>/mcp/claude.json` automatically and appends a short system prompt telling Claude to read first and verify writes.

### CLI

```bash
python -m docs_tool.cli list --query "spec" --limit 20
python -m docs_tool.cli get <doc_id> --format outline
python -m docs_tool.cli append <doc_id> --markdown-file notes.md
python -m docs_tool.cli insert <doc_id> --after-heading "Results" --markdown-file section.md
python -m docs_tool.cli replace <doc_id> --find old --replace new
python -m docs_tool.cli export <doc_id> --format pdf
python -m docs_tool.cli auth-status
```

## UI

`static/` holds the built UI so the tool runs without Node. After changing `webui/src`:

```bash
cd webui && npm install && npm run build
```

Left pane: **Google** embeds the Drive preview (read-only; Google blocks the Doc editor from being framed) and **Rendered** shows an HTML mirror built from the Docs API. Right pane: an xterm.js terminal backed by a POSIX PTY. Windows terminal support is not available in this version.

## Install from key-router

Register the folder in the dashboard's Tools tab, or:

```bash
curl -X POST http://127.0.0.1:<key-router-port>/api/tools/install \
  -H 'Content-Type: application/json' \
  -d '{"local_path": "'"$PWD"'"}'
```

`tool.json` declares `default_port: 9110`, so the hub picks 9110 or the next free port.

## Tests

`python -m pytest -q` covers OAuth/refresh, Drive queries, markdown → batchUpdate request ranges (including UTF-16 offsets and nested lists), Docs → markdown/outline/HTML, anchors and ambiguity, the write guard, revision conflicts, table cell ordering, the HTTP routes and token enforcement. CI runs the suite on Linux and Windows (PTY tests skip on Windows) and builds the UI on Linux.
