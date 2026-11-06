# UI notes

Working notes for the split-screen UI (v2).

## Design language

The tool renders inside the key-router dashboard iframe, so it reuses the dashboard tokens (see `webui/src/styles.css`): `surface-950 #0a0a0b` page, `surface-900 #141415` bars, `surface-850 #1a1a1d` rows/inputs, `surface-800 #232326` hover, `border #262629` / strong `#3a3a3f`, text `#fafafa` / `#a1a1aa` / `#71717a`, brand sky `#38bdf8`, success/danger/accent. Inter/system for UI, system mono for ids, revisions and paths.

Structure carries meaning: the document picker and Google status live in the top header; each pane has a flat bar; the right side is a tabbed stack (Chat/Terminal) with its own slim tab strip; everything else is content. No card-in-card.

## Shell

```
topbar    [GD Google Docs bridge] [document picker ▾]        [Google ●] [⚙]
banners   api mismatch / not connected / request error
┌──────────────────────────────┬─┬──────────────────────────────────┐
│ DocPane                      │ │ [Chat] [Terminal]      [Workspace]│
│ [title] [rev] Google|Rendered│ │ ChatPane                          │
│ iframe (Rendered by default) │ │  sessions · mode · model          │
│                              │ │  messages · tool cards · composer │
└──────────────────────────────┴─┴──────────────────────────────────┘
```

The divider is drag-real: pointer events, 20–85% clamp, ratio persisted through `PUT /api/settings` on release. `body.dragging` disables iframe pointer events so the drag is not swallowed.

## Document pane

Rendered is the default view because it is built from the Docs API and shows what the API actually reports; the Drive preview is a read-only cross-check that can be stale or blocked by third-party cookies.

* **Rendered** — `/api/docs/{id}/render`, injected as `<iframe sandbox="" srcDoc={html}>`. Headings, lists, tables, bold/italic/underline/strike/links/inline code.
* **Google** — `https://drive.google.com/file/d/<id>/preview`. The Doc editor itself cannot be framed.
* Revision chip + 3s poll. Any revision change reloads the mirror; chat writes call `onDocChanged()` for an immediate reload.
* **Audit** opens the Workspace drawer's Audit tab.
* **Open ↗** opens the real Google Doc editor.

## Chat pane

`ChatPane.jsx` talks to `/ws/chat?doc_id=&session_id=&last_seq=&token=`.

* **Boot** — loads `/api/chat/config`, then the document's sessions. It prefers `ui.last_session_id` when it still exists, otherwise the newest session, otherwise it creates one.
* **History** — `GET /api/chat/sessions/{id}/messages` returns the JSONL transcript; the UI folds the events into messages and sets `last_seq` before connecting, so the server's replay does not duplicate history.
* **Live events** — `user`, `assistant_delta`, `assistant_text`, `tool_use`, `tool_result`, `permission_request`, `permission_resolved`, `system`, `result`, `error`, `done`. Deltas append to the streaming bubble; the final `assistant_text` replaces it even when a tool card sits in between.
* **Tool cards** — name, summary of the input, collapsible JSON input/result, `applied` count, and warnings coloured as a review state. Any `gdocs_*` tool result triggers the document reload.
* **Permissions** — Allow / Always allow / Deny. "Always" persists the tool name in the workspace metadata and adds it to the live client's allowed tools. No connected chat means the SDK call is denied with a message.
* **Composer** — textarea, Enter sends, Shift+Enter is a new line. Paste/drop/attach images; they upload to `/api/chat/upload` and show as chips. Up to five per message.
* **Sessions** — select, New, Rename. Renaming calls the SDK's `rename_session` and updates our metadata. The title defaults to the first prompt.

## Workspace drawer

560px right drawer, five tabs:

* **Rules** — blank vs template; language, numbering, body font/size/color/alignment/line spacing/space after/first-line indent; Heading 1–3 font/size/bold/color; title/subtitle size; notes. Save writes `docs-rules.json` and regenerates the marker block in `CLAUDE.md`. "Use current doc as template" reads the document's audit and fills the form. "Preview apply" calls `POST /api/docs/{id}/rules` with `dry_run: true`, lists the paragraph/request counts and a preview, then applies after confirmation and reports warnings.
* **Directories** — extra folders passed as `--add-dir`; files in the workspace `knowledge/` are always available.
* **Files** — generated files and `knowledge/`; click to read/edit and save. `docs-rules.json` edits go through the structured validator.
* **Audit** — summary flags and a table of problem paragraphs (index, text, named style, issues). "Fix" re-applies the paragraph's current named style with `clear_direct: true`, which turns a fake heading back into body text or restores a heading that lost its style.
* **Setup** — paths, rules state, init/regenerate, MCP JSON with copy.

## Terminal pane

Kept as a fallback. xterm.js + fit addon; same-origin `/ws/terminal?token=…`; ring buffer replay; `claude` or `bash`; POSIX PTY only. Requests the `gdocs-bridge` MCP config and `mcp__gdocs-bridge__*` auto-approval.

## Settings drawer

Google account (client id/secret, Connect/Reconnect/Disconnect with polling), terminal defaults, MCP JSON with copy, paths and API version. The OAuth callback (`/oauth/callback`) is mounted outside `/api/*` so Google's redirect is not blocked by the tool token.

## Still open

* Codex chat runtime and a `~/.codex/config.toml` snippet.
* Diff highlighting between the previous and current rendered mirror.
* Keyboard navigation in the document picker and message list.
* Grouping consecutive list items into one `<ul>` in the rendered HTML.
* Windows PTY (`pywinpty`/ConPTY).
* Streaming the audit of very large documents in pages.
