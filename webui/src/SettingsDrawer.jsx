import { useEffect, useRef, useState } from 'react'
import { api, EXPECTED_API_VERSION } from './api'

export default function SettingsDrawer({ open, onClose, settings, onSaved }) {
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [codeBinary, setCodeBinary] = useState('')
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const pollRef = useRef(null)

  useEffect(() => {
    if (!settings) return
    setClientId(settings.google.client_id || '')
    setClientSecret('')
    setCodeBinary(settings.ui.code_binary || '')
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

  async function saveCodeBinary() {
    setBusy('code')
    try {
      const updated = await api('/api/settings', { method: 'PUT', body: { ui: { code_binary: codeBinary } } })
      onSaved?.(updated)
      setMessage('VS Code binary saved.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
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
            <p className="muted small">Google connection, VS Code binary and paths.</p>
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
              <li>Connect. The MCP server uses the stored token for every Claude session.</li>
            </ol>
          </div>
        </section>

        <section className="drawer-section">
          <h3>VS Code</h3>
          <div className="field">
            <label>VS Code CLI binary</label>
            <input
              value={codeBinary}
              onChange={(event) => setCodeBinary(event.target.value)}
              placeholder="code (leave empty to auto-detect)"
            />
          </div>
          <div className="row">
            <button className="btn" onClick={saveCodeBinary} disabled={busy === 'code'}>
              {busy === 'code' ? 'Saving…' : 'Save binary'}
            </button>
          </div>
          <p className="muted small">
            Used by the Agent panel to open folders and the Simple Browser. The helper extension is installed from there.
          </p>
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
