import { useEffect, useRef, useState } from 'react'
import { api, EXPECTED_API_VERSION } from './api'

export default function SettingsDrawer({ open, onClose, settings, onSaved }) {
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [command, setCommand] = useState('claude')
  const [cwd, setCwd] = useState('')
  const [autoApprove, setAutoApprove] = useState(false)
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const pollRef = useRef(null)

  useEffect(() => {
    if (!settings) return
    setClientId(settings.google.client_id || '')
    setClientSecret('')
    setCommand(settings.ui.terminal_command)
    setCwd(settings.ui.terminal_cwd || '')
    setAutoApprove(Boolean(settings.ui.auto_approve_docs))
  }, [settings, open])

  useEffect(() => () => clearInterval(pollRef.current), [])

  if (!open) return null

  async function refresh() {
    const updated = await api('/api/settings')
    onSaved?.(updated)
    return updated
  }

  async function saveClient() {
    setBusy('client')
    setMessage('')
    try {
      const updated = await api('/api/settings/google-client', {
        method: 'PUT',
        body: { client_id: clientId, client_secret: clientSecret },
      })
      setClientSecret('')
      onSaved?.(updated)
      setMessage('OAuth client saved.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function connect() {
    setBusy('connect')
    setMessage('')
    try {
      const started = await api('/api/auth/start', { method: 'POST' })
      window.open(started.auth_url, '_blank', 'noopener')
      setMessage('Finish the Google sign-in in the new tab; this panel will update automatically.')
      clearInterval(pollRef.current)
      let tries = 0
      pollRef.current = setInterval(async () => {
        tries += 1
        try {
          const status = await api('/api/auth/status')
          if (status.connected) {
            clearInterval(pollRef.current)
            await refresh()
            setMessage(`Connected as ${status.email || 'your Google account'}.`)
            setBusy('')
          }
        } catch (error) {
          /* keep polling */
        }
        if (tries > 60) {
          clearInterval(pollRef.current)
          setBusy('')
          setMessage('Sign-in timed out. Press Connect to try again.')
        }
      }, 2000)
    } catch (error) {
      setMessage(error.message)
      setBusy('')
    }
  }

  async function disconnect() {
    setBusy('disconnect')
    try {
      await api('/api/auth/disconnect', { method: 'POST' })
      await refresh()
      setMessage('Google account disconnected.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function saveTerminal() {
    setBusy('terminal')
    try {
      const updated = await api('/api/settings', {
        method: 'PUT',
        body: { ui: { terminal_command: command, terminal_cwd: cwd, auto_approve_docs: autoApprove } },
      })
      onSaved?.(updated)
      setMessage('Terminal defaults saved.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function copySnippet() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(settings.terminal.mcp_config, null, 2))
      setMessage('MCP config copied to the clipboard.')
    } catch (error) {
      setMessage('Could not access the clipboard.')
    }
  }

  const google = settings.google
  const versionMismatch = settings.api_version !== EXPECTED_API_VERSION

  return (
    <div className="drawer-overlay" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <aside className="drawer">
        <header className="drawer-head">
          <div>
            <h2>Settings</h2>
            <p className="muted small">Google connection, terminal defaults and MCP wiring.</p>
          </div>
          <button className="btn icon" onClick={onClose} title="Close">
            ×
          </button>
        </header>

        {message && <div className="drawer-message">{message}</div>}
        {versionMismatch && (
          <div className="banner warn">
            Tool backend is API v{settings.api_version}; this UI expects v{EXPECTED_API_VERSION}. Restart the tool from the
            dashboard.
          </div>
        )}

        <section className="drawer-section">
          <div className="section-title">
            <h3>Google account</h3>
            <span className={`chip ${google.connected ? 'ok' : 'warn'}`}>
              {google.connected ? google.email || 'connected' : 'not connected'}
            </span>
          </div>
          <div className="field">
            <label>OAuth client ID</label>
            <input value={clientId} onChange={(event) => setClientId(event.target.value)} placeholder="…apps.googleusercontent.com" />
          </div>
          <div className="field">
            <label>OAuth client secret</label>
            <input
              type="password"
              value={clientSecret}
              onChange={(event) => setClientSecret(event.target.value)}
              placeholder={google.client_secret_set ? `saved ${google.client_secret_masked}` : 'GOCSPX-…'}
            />
          </div>
          <div className="row">
            <button className="btn" onClick={saveClient} disabled={busy === 'client'}>
              {busy === 'client' ? 'Saving…' : 'Save client'}
            </button>
            <button className="btn primary" onClick={connect} disabled={!google.client_configured || busy === 'connect'}>
              {busy === 'connect' ? 'Waiting…' : google.connected ? 'Reconnect' : 'Connect Google'}
            </button>
            {google.connected && (
              <button className="btn danger" onClick={disconnect} disabled={busy === 'disconnect'}>
                Disconnect
              </button>
            )}
          </div>
          <div className="help">
            <b>One-time Google Cloud setup</b>
            <ol>
              <li>Enable the Google Docs API and Google Drive API in a Google Cloud project.</li>
              <li>Configure the OAuth consent screen (External, Testing) and add your account as a test user.</li>
              <li>Create an OAuth client of type <b>Desktop app</b>, then paste its ID and secret here.</li>
              <li>Connect. The tool asks for the <code>documents</code> and Drive scopes.</li>
            </ol>
          </div>
        </section>

        <section className="drawer-section">
          <h3>Terminal defaults</h3>
          <div className="row wrap">
            <div className="field inline">
              <label>Command</label>
              <select value={command} onChange={(event) => setCommand(event.target.value)}>
                <option value="claude">claude</option>
                <option value="bash">bash</option>
              </select>
            </div>
            <div className="field grow">
              <label>Working directory</label>
              <input value={cwd} onChange={(event) => setCwd(event.target.value)} placeholder="default: tool directory" />
            </div>
          </div>
          <label className="check">
            <input type="checkbox" checked={autoApprove} onChange={(event) => setAutoApprove(event.target.checked)} />
            Auto-approve the gdocs_* MCP tools when starting Claude
          </label>
          <div className="row">
            <button className="btn" onClick={saveTerminal} disabled={busy === 'terminal'}>
              {busy === 'terminal' ? 'Saving…' : 'Save terminal defaults'}
            </button>
            <span className={`chip ${settings.terminal.claude_available ? 'ok' : 'warn'}`}>
              {settings.terminal.claude_available ? 'claude found' : 'claude not in PATH'}
            </span>
          </div>
        </section>

        <section className="drawer-section">
          <h3>MCP setup</h3>
          <p className="muted small">
            The terminal launches Claude with this config automatically. Copy it if you want to use the tools in another
            Claude Code session.
          </p>
          <pre className="snippet">{JSON.stringify(settings.terminal.mcp_config, null, 2)}</pre>
          <div className="row">
            <button className="btn ghost" onClick={copySnippet}>
              Copy JSON
            </button>
            <span className="muted small mono">{settings.terminal.mcp_config_path}</span>
          </div>
        </section>

        <section className="drawer-section">
          <h3>Paths</h3>
          <dl className="paths">
            <dt>Data</dt>
            <dd className="mono">{settings.paths.data}</dd>
            <dt>Exports</dt>
            <dd className="mono">{settings.paths.exports}</dd>
            <dt>API</dt>
            <dd className="mono">v{settings.api_version}</dd>
            <dt>Mode</dt>
            <dd className="mono">{settings.managed ? 'key-router managed' : 'standalone'}</dd>
          </dl>
        </section>
      </aside>
    </div>
  )
}
