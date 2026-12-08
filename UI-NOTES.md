# UI notes

Working notes for the v3 UI: document on the left, VS Code launcher on the right.

## Design language

The tool renders inside the key-router dashboard iframe, so it reuses the dashboard tokens (see `webui/src/styles.css`): `surface-950 #0a0a0b` page, `surface-900 #141415` bars, `surface-850 #1a1a1d` rows/inputs, `surface-800 #232326` hover, `border #262629` / strong `#3a3a3f`, text `#fafafa` / `#a1a1aa` / `#71717a`, brand sky `#38bdf8`, success/danger/accent. Inter/system for UI, system mono for ids, paths and versions.

Structure carries meaning: the document picker and Google status live in the top header; the left pane is the document; the right pane is a tabbed panel (`Agent | Audit`). No cards-in-cards.

## Shell

```
topbar    [GD Google Docs bridge] [document picker ▾]        [Google ●] [⚙]
banners   api mismatch / not connected / request error
┌──────────────────────────────┬─┬────────────────────────────────────┐
│ DocPane                      │ │ [Agent] [Audit]      mode          │
│ [title] [rev] Google|Rendered│ │ AgentPanel                         │
│ iframe (Rendered default)    │ │  status · directories · launch · MCP│
└──────────────────────────────┴─┴────────────────────────────────────┘
```

The divider is drag-real: pointer events, 20–85% clamp, ratio persisted through `PUT /api/settings` on release. `body.dragging` disables iframe pointer events so the drag is not swallowed.

## Document pane

Rendered is the default because it is built from the Docs API and shows the API's truth; Drive preview can be stale or cookie-dependent.

* **Rendered** — `/api/docs/{id}/render`, `<iframe sandbox="" srcDoc={html}>`.
* **Google** — `https://drive.google.com/file/d/<id>/preview`.
* **Source** — `/api/docs/{id}/view`, monospace `<pre>` showing exactly the text the agent reads (header, `pNN` gutter, markdown tables).
* Revision chip + 3s poll; any change reloads the mirror and the source view.
* **Audit** switches the right panel to the Audit tab.
* **Open ↗** opens the real Google Doc.

## Agent panel

`AgentPanel.jsx` is a vertical, scrollable panel with four sections:

### VS Code & SDK (read-only)
`code --version`, `claude --version`, `code --list-extensions --show-versions` for `anthropic.claude-code` and `docs-tool.docs-tool-launcher`. No install/update buttons; just status and Refresh.

### Directories
Global list stored in the tool state (not tied to a document). Add an absolute path, select it, Remove from the list (files untouched), Initialize. File badges show whether `CLAUDE.md`, the skill, `.mcp.json` and `.claude/settings.local.json` exist.

`Initialize` is idempotent: it replaces the marker block in `CLAUDE.md`, writes the skill only if missing, merges `.mcp.json` without dropping other servers, and merges `settings.local.json` (permissions/`enableAllProjectMcpServers`/`enabledMcpjsonServers`). It never creates `rule.md`; that file is the user's.

### Launch
Buttons: **Open VS Code** (`code <dir>`), **Open doc in VS Code browser**, **Open Claude Code**, **Launch all**. The document URL comes from the header selection. The Claude prompt includes the doc URL/ID, `rule.md` and the gdocs workflow. Results (URI, external fallback, step errors) render in a small step log.

### MCP server
Shows project `.mcp.json` readiness and user-scope status. **Install user-scope MCP** runs `claude mcp add --scope user gdocs-bridge ...` (writes `~/.claude.json`, no per-project approval). **Remove**, **Test** (`claude mcp list` in the selected directory) and **Copy JSON** are next to it. The project `.mcp.json` is a per-directory copy and may still be marked pending; user scope is the seamless path.

## Audit panel

`AuditPanel.jsx` calls `/api/docs/{id}/audit`, shows summary chips and a table of paragraphs with `body_looks_like_heading`, `heading_looks_like_body`, mixed fonts/sizes, manual numbering, direct formatting. **Fix** calls `/api/docs/{id}/paragraph-style` with the paragraph's current named style and `clear_direct: true`, then refreshes the report and the document mirror.

## Settings drawer

Google account (client id/secret, Connect/Reconnect/Disconnect with polling), VS Code binary override, paths and API version. The OAuth callback (`/oauth/callback`) is outside `/api/*` so Google's redirect is not blocked by the tool token.

## VS Code integration notes

* Claude extension commands: `claude-vscode.primaryEditor.open`, `sidebar.open`, `newConversation`, etc. It registers `vscode://anthropic.claude-code/open?prompt=&session=`.
* Simple Browser has no URI handler; `docs-tool.docs-tool-launcher` registers `vscode://docs-tool.docs-tool-launcher/open-browser?url=` and calls `simpleBrowser.show`. It is built as a VSIX with `zipfile` and installed with `code --install-extension`.
* `claude mcp add --scope user` is the only scope that avoids the "Pending approval" state for a `.mcp.json` server.
* `code chat` / `--agents` open VS Code's native chat/agents window, not the Claude extension, so the launcher uses the extension URI instead.

## Still open

* Codex (chat/CLI) support.
* Diff highlighting between the previous and current rendered mirror.
* Keyboard navigation in the document picker and audit table.
* Windows/macOS manual verification of URI launching and helper install.
* A one-click "open Claude with the selected session" once the extension exposes a session URI.
