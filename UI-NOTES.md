# UI notes

Working notes for the split-screen UI.

## Design language

The tool renders inside the key-router dashboard iframe, so it reuses the dashboard tokens (see `webui/src/styles.css`): `surface-950 #0a0a0b` page, `surface-900 #141415` bars, `surface-850 #1a1a1d` rows/inputs, `surface-800 #232326` hover, `border #262629` / strong `#3a3a3f`, text `#fafafa` / `#a1a1aa` / `#71717a`, brand sky `#38bdf8`, success/danger/accent. Inter/system for UI, system mono for ids, revisions and paths.

Structure carries meaning: the document picker and Google status live in the top header; each pane has a flat 46px bar with its own controls; everything else is content. No card-in-card.

## Shell

```
topbar    [GD Google Docs bridge] [document picker ▾]        [Google ●] [⚙]
banners   api mismatch / not connected / request error
┌──────────────────────────────┬─┬──────────────────────────────┐
│ DocPane                      │ │ TerminalPane                 │
│ [title] [rev] Google|Rendered│ │ [claude ▾] [cwd] [auto] Start │
│ iframe (Drive preview)       │ │ xterm.js                     │
└──────────────────────────────┴─┴──────────────────────────────┘
```

The divider is drag-real: pointer events, 20–85% clamp, ratio persisted through `PUT /api/settings` on release. `body.dragging` disables iframe pointer events so the drag does not get swallowed.

## Document pane

Two views, deliberately:

* **Google** — `https://drive.google.com/file/d/<id>/preview` in an iframe. This is the only Google surface that can be framed; the Doc editor sends `X-Frame-Options: DENY`. Drive preview is read-only and depends on the browser's Google cookies; a blank frame falls back to the rendered view via the hint under the frame.
* **Rendered** — HTML built from the Docs API by `render_out.to_html`, served by `/api/docs/{id}/render`, injected as `srcdoc` inside `<iframe sandbox="">`. It mirrors headings, lists, tables, bold/italic/underline/strike/links/inline code and is the reliable "what does the API think this looks like" view.

The revision chip shows the Docs API `revisionId`. A 3s poll compares revisions; when it changes, the rendered pane reloads in place and the title updates. Manual `↻` forces both. Opening the real doc is an explicit `↗` action, not the default.

## Terminal pane

xterm.js + fit addon. The WebSocket is same-origin (`/ws/terminal?token=…`), because browsers cannot set headers on `WebSocket` — the token comes from the iframe query string and is kept in `sessionStorage` (same pattern as the git tool). A single `main` session survives detach; the server keeps a 512 KiB ring buffer and replays it on reconnect.

Protocol: client `init | input | resize | restart | stop`; server `output | started | status | error | exit`. The reader thread pushes bytes through an `asyncio.Queue` via `call_soon_threadsafe`, and an incremental UTF-8 decoder prevents split multi-byte characters from turning into replacement glyphs.

Start launches `claude --mcp-config <data>/mcp/claude.json --append-system-prompt …`; `auto-approve` adds `--allowedTools mcp__google-docs__*`. If `claude` is missing the pane starts a login shell and prints a notice instead of failing. `bash` is available for debugging. Only POSIX PTYs are supported in v1.

## Settings drawer

Right-side drawer, 480px. Sections: Google account (client id/secret, Connect/Reconnect/Disconnect, poll-based status because the OAuth popup is cross-origin), terminal defaults, MCP config JSON with copy, and paths (data, exports, API version, managed/standalone).

The Connect button opens Google in a new tab; the panel polls `/api/auth/status` every 2s for up to two minutes. The callback page (`/oauth/callback`) is mounted outside `/api/*` so Google's redirect is not blocked by the tool token, and it both posts a message to the opener and lets the polling catch it.

## Still open

* keyboard navigation in the document picker
* a diff view between the rendered mirror before/after a write (currently revision-only)
* Codex terminal support and a `~/.codex/config.toml` snippet
* grouping consecutive list items into one `<ul>` in the rendered HTML
* Windows PTY (`pywinpty` or a ConPTY bridge)
