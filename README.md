# Google Docs bridge

A key-router tool that puts **Claude Code and the Google Doc side by side**. The left pane shows the document; the right pane is a Claude Code chat with image paste, resumable sessions, permission prompts, and a per-document workspace. A terminal tab is still available for debugging.

Standalone FastAPI backend + React/Vite UI served from `static/`. Claude talks to the docs through an MCP stdio server (`gdocs_*` tools, server name `gdocs-bridge`), and through `claude-agent-sdk` for the chat.

## v2 highlights

* **Chat, not just a TUI** — streaming replies, tool cards with applied ranges/warnings, paste or drag images, stop button.
* **Sessions** — list, rename, and resume conversations across restarts and days. Claude's transcripts live in the workspace, so context survives.
* **Workspace per document** — `CLAUDE.md`, a `google-docs` skill, `docs-rules.json`, `knowledge/`, attached directories, and its own sessions.
* **Rules interview** — the skill asks about blank vs template, fonts, sizes, colors, spacing, numbering, and saves the answers.
* **Formatting you can trust** — audit the real styles, reset direct formatting, turn a fake heading back into body text, apply a template, and verify every write.
* **Server-enforced revisions** — every `batchUpdate` carries `writeControl.requiredRevisionId`; stale writes fail with a 409 instead of landing on the wrong text.

## Requires

* Python 3.11+
* A Google Cloud **Desktop app** OAuth client with the Docs API and Drive API enabled
* The `claude` CLI (the Python SDK bundles one, or set `DOCS_TOOL_CLAUDE_CLI`)
* Node only if you rebuild the UI

## Run

```bash
pip install -r requirements.txt
python -m docs_tool --port 9110
# http://127.0.0.1:9110

python -m pytest -q
```

First run:

1. Settings → paste the OAuth client ID/secret → **Connect Google**.
2. Pick a document in the header.
3. Press **Rules** (or ask Claude to use the `google-docs` skill) and answer the formatting questions.
4. Preview and apply the rules, then ask Claude to edit the document.

key-router sets these environment variables when it starts the tool:

| Variable | Meaning |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth client for the Desktop app |
| `KEY_ROUTER_URL` | key-router base URL (credential storage) |
| `KEY_ROUTER_TOOL_TOKEN` | per-start session token; required by `/api/*`, `/ws/chat`, `/ws/terminal` |
| `KEY_ROUTER_TOOL_DATA` | persistent data directory (default `.key-router/data/docs-tool`) |
| `TOOL_DIR` | installation directory |
| `DOCS_TOOL_CLAUDE_CLI` | optional path to a specific `claude` binary |

## Chat

* **Sessions** are listed per document and stored under `<data>/workspaces/<doc_id>/`. Claude's own transcript is resumed with `--resume`; the panel's history is a JSONL transcript in the workspace.
* **Images** are uploaded to `<data>/uploads` and sent as base64 content blocks (PNG/JPEG/GIF/WebP, 10 MB each, 5 per message).
* **Permissions** — the docs tools and file reads/edits are pre-approved; anything else (Bash, network, …) shows Allow / Always allow / Deny in the chat. If no chat is connected, the call is denied rather than left hanging.
* **Modes** — `acceptEdits` (default), `default`, `plan`, `dontAsk`, `bypassPermissions`.
* **Workspace** — the chat runs with the document workspace as cwd, loads `CLAUDE.md` and the `google-docs` skill, and passes attached directories with `--add-dir`.
* **Models** — optional alias such as `sonnet`, `opus`, `haiku`, or a full model id.

## Document workspace

`<data>/workspaces/<doc_id>/`:

```
workspace.json         doc id/title, attached dirs, allowed tools
CLAUDE.md              marker block regenerated when the doc/rules change
.claude/skills/google-docs/SKILL.md
docs-rules.json        body/headings/title/template rules
knowledge/             reference material; add files here
sessions.json          session titles/timestamps
transcripts/<id>.jsonl
.mcp.json              same gdocs-bridge config for running claude manually
```

The **Workspace** drawer has Rules, Directories, Files, Audit, and Setup tabs. Rules can be blank-document values or a template; "Use current doc as template" reads the document's named styles and page setup into the form. Directories are passed to Claude as `--add-dir`. Files can be previewed and edited; edits to `CLAUDE.md` outside the marker block survive regeneration.

## Formatting engine

The Docs API reports effective styles, not whether a property is direct formatting. The audit and style tools recover enough of that distinction to fix the common failure mode where body paragraphs are painted with a heading style, or headings were pasted as bold body text.

* `gdocs_audit` — named styles, document style, per-paragraph runs, flags: `body_looks_like_heading`, `heading_looks_like_body`, `mixed_fonts`, `mixed_sizes`, `manual_numbering`, `manual_bullet`, `direct_formatting`.
* `gdocs_apply_style` — apply a named style and target text style to a scope (document, anchor, anchor range or index range). `clear_direct: true` uses `fields:"*"` to reset bold/size/color/font/background/link to the paragraph's named style; paragraph style is written **before** text style.
* `gdocs_set_paragraph_style` — fix one paragraph (for example `HEADING_2` → `NORMAL_TEXT` with direct formatting cleared).
* `gdocs_clear_formatting` — reset a scope to `NORMAL_TEXT`.
* `gdocs_apply_rules` — apply `docs-rules.json` or a template; template mode copies named styles and page setup.
* `gdocs_rules_get` / `gdocs_rules_save` — the workspace rules file.

List items keep their tabs; inline code and links are re-applied after the reset. Large restyles are chunked and re-read the revision between batches; `dry_run: true` returns the exact requests and a preview.

## Editing model

Anchors are the safe way to write. All of these are accepted by `gdocs_insert` / `docs_tool.cli insert`:

```json
{"type": "after_heading", "text": "Results"}
{"type": "before_heading", "text": "Appendix"}
{"type": "after_text", "text": "Total revenue"}
{"type": "index", "index": 42}
"end"
```

Add `"occurrence": 2` when several paragraphs match; an ambiguous anchor fails with the candidate list. `match_case` defaults to false. Every write re-reads the document and returns `warnings`/`needs_review`.

## MCP tools

`python -m docs_tool.mcp` exposes:

`gdocs_list`, `gdocs_get`, `gdocs_outline`, `gdocs_create`, `gdocs_append`, `gdocs_insert`, `gdocs_replace`, `gdocs_format`, `gdocs_delete_range`, `gdocs_batch`, `gdocs_export`, `gdocs_audit`, `gdocs_apply_style`, `gdocs_apply_rules`, `gdocs_set_paragraph_style`, `gdocs_clear_formatting`, `gdocs_rules_get`, `gdocs_rules_save`.

## CLI

```bash
python -m docs_tool.cli list --query "spec" --limit 20
python -m docs_tool.cli get <doc_id> --format outline
python -m docs_tool.cli append <doc_id> --markdown-file notes.md
python -m docs_tool.cli insert <doc_id> --after-heading "Results" --markdown-file section.md
python -m docs_tool.cli replace <doc_id> --find old --replace new
python -m docs_tool.cli audit <doc_id>
python -m docs_tool.cli rules <doc_id> [--file docs-rules.json]
python -m docs_tool.cli apply-style <doc_id> --named-style NORMAL_TEXT --dry-run
python -m docs_tool.cli apply-rules <doc_id> --dry-run
python -m docs_tool.cli export <doc_id> --format pdf
python -m docs_tool.cli auth-status
```

## UI

`static/` holds the built UI. After changing `webui/src`:

```bash
cd webui && npm install && npm run build
```

Left pane: **Rendered** (default) is an HTML mirror built from the Docs API; **Google** embeds the Drive preview (read-only, cookie-dependent). The revision chip and the 3s poll keep the mirror current; the Audit button opens the format report. Right pane: **Chat** or **Terminal**. The divider is draggable and the ratio is persisted.

## Google Cloud setup

1. Create (or pick) a Google Cloud project.
2. Enable **Google Docs API** and **Google Drive API**.
3. Configure the OAuth consent screen: External, Testing, and add your Google account as a test user.
4. Create credentials → OAuth client ID → **Desktop app**.
5. Paste the client ID and secret into Settings, then Connect.

Scopes: `documents`, `drive.metadata.readonly`, `drive.readonly`, `drive.file`. The "Google hasn't verified this app" notice is expected while the app is in Testing.

## Install from key-router

Register the folder in the dashboard's Tools tab, or:

```bash
curl -X POST http://127.0.0.1:<key-router-port>/api/tools/install \
  -H 'Content-Type: application/json' \
  -d '{"local_path": "'"$PWD"'"}'
```

`tool.json` declares `default_port: 9110`.

## Tests

`python -m pytest -q` covers OAuth/refresh, Drive queries, markdown → batchUpdate ranges (UTF-16, nested lists), Docs → markdown/outline/HTML, anchors, revisions, table ordering, the format audit/style engine, workspace files/rules/sessions, the chat runtime with a fake SDK, uploads, chat routes and tokens. CI runs Linux + Windows (PTY and live Claude tests skip where unavailable) and builds the UI on Linux.

## Limitations

* Chat is Claude Code only (no Codex runtime yet).
* The VS Code extension is not embedded; this is an equivalent chat panel inside the dashboard.
* Windows PTY is not supported; the chat works, the terminal tab does not.
* Google Docs cannot change named-style definitions, list/table style definitions, comments, or suggestion mode through the API.
* The SDK wheel bundles a Claude Code CLI; `DOCS_TOOL_CLAUDE_CLI` lets you point at another build.
