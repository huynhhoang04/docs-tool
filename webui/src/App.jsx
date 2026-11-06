import { useCallback, useEffect, useRef, useState } from 'react'
import { api, EXPECTED_API_VERSION } from './api'
import DocPicker from './DocPicker'
import DocPane from './DocPane'
import SettingsDrawer from './SettingsDrawer'
import SplitPane from './SplitPane'
import TerminalPane from './TerminalPane'

export default function App() {
  const [settings, setSettings] = useState(null)
  const [doc, setDoc] = useState(null)
  const [revision, setRevision] = useState('')
  const [html, setHtml] = useState('')
  const [htmlLoading, setHtmlLoading] = useState(false)
  const [view, setView] = useState('drive')
  const [ratio, setRatio] = useState(0.5)
  const [error, setError] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [booting, setBooting] = useState(true)

  const revisionRef = useRef('')
  const initialized = useRef(false)

  const loadHtml = useCallback(async (id) => {
    if (!id) return
    setHtmlLoading(true)
    try {
      const rendered = await api(`/api/docs/${id}/render`)
      setHtml(rendered.html)
      setRevision(rendered.revision_id)
      revisionRef.current = rendered.revision_id
    } catch (caught) {
      setError(caught.message)
    } finally {
      setHtmlLoading(false)
    }
  }, [])

  const openDocument = useCallback(
    async (next) => {
      setDoc(next)
      setRevision('')
      revisionRef.current = ''
      setHtml('')
      api('/api/settings', { method: 'PUT', body: { ui: { last_document_id: next.id } } })
        .then(setSettings)
        .catch(() => {})
      try {
        const current = await api(`/api/docs/${next.id}/revision`)
        setRevision(current.revision_id)
        revisionRef.current = current.revision_id
        if (!next.title) setDoc({ id: next.id, title: current.title })
        loadHtml(next.id)
      } catch (caught) {
        setError(caught.message)
      }
    },
    [loadHtml],
  )

  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        const loaded = await api('/api/settings')
        if (!alive) return
        setSettings(loaded)
        if (!initialized.current) {
          initialized.current = true
          setView(loaded.ui.doc_view || 'drive')
          setRatio(loaded.ui.split_ratio || 0.5)
          if (loaded.ui.last_document_id) {
            openDocument({ id: loaded.ui.last_document_id, title: '' })
          }
        }
      } catch (caught) {
        if (alive) setError(caught.message)
      } finally {
        if (alive) setBooting(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [openDocument])

  useEffect(() => {
    if (!doc) return undefined
    const timer = setInterval(async () => {
      try {
        const current = await api(`/api/docs/${doc.id}/revision`)
        if (current.revision_id !== revisionRef.current) {
          setRevision(current.revision_id)
          revisionRef.current = current.revision_id
          setDoc((previous) => (previous ? { ...previous, title: current.title || previous.title } : previous))
          if (view === 'rendered') loadHtml(doc.id)
        }
      } catch (caught) {
        /* polling errors are noisy; keep the last good state */
      }
    }, 3000)
    return () => clearInterval(timer)
  }, [doc, view, loadHtml])

  function changeView(next) {
    setView(next)
    if (next === 'rendered' && doc) loadHtml(doc.id)
    api('/api/settings', { method: 'PUT', body: { ui: { doc_view: next } } })
      .then(setSettings)
      .catch(() => {})
  }

  function commitRatio(value) {
    api('/api/settings', { method: 'PUT', body: { ui: { split_ratio: value } } })
      .then(setSettings)
      .catch(() => {})
  }

  function refreshDocument() {
    if (doc) loadHtml(doc.id)
    if (doc) {
      api(`/api/docs/${doc.id}/revision`)
        .then((current) => {
          setRevision(current.revision_id)
          revisionRef.current = current.revision_id
        })
        .catch((caught) => setError(caught.message))
    }
  }

  const google = settings?.google
  const versionMismatch = settings && settings.api_version !== EXPECTED_API_VERSION

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="logo">GD</span>
          <div className="brand-text">
            <h1>Google Docs bridge</h1>
            <p>Claude edits the doc beside you</p>
          </div>
        </div>

        <DocPicker
          current={doc}
          connected={Boolean(google?.connected)}
          onSelect={(item) => openDocument({ id: item.id, title: item.name })}
          onCreated={(created) => openDocument({ id: created.document_id, title: created.title })}
          onError={setError}
        />

        <div className="topbar-status">
          <button
            className={`chip status-chip ${google?.connected ? 'ok' : 'warn'}`}
            onClick={() => setSettingsOpen(true)}
            title="Open Google settings"
          >
            <span className="dot" />
            {google?.connected ? google.email || 'Google connected' : 'Connect Google'}
          </button>
          <button className="btn icon" onClick={() => setSettingsOpen(true)} title="Settings">
            ⚙
          </button>
        </div>
      </header>

      {versionMismatch && (
        <div className="banner warn">
          Tool backend is API v{settings.api_version}; this UI expects v{EXPECTED_API_VERSION}. Restart the tool from the
          dashboard.
        </div>
      )}
      {settings && !google?.connected && (
        <div className="banner info">
          Google is not connected. <button className="link" onClick={() => setSettingsOpen(true)}>Open settings</button> to add
          an OAuth client and sign in.
        </div>
      )}
      {error && (
        <div className="banner danger">
          <span>{error}</span>
          <button className="btn icon" onClick={() => setError('')} title="Dismiss">
            ×
          </button>
        </div>
      )}

      <SplitPane
        ratio={ratio}
        onRatio={setRatio}
        onCommit={commitRatio}
        left={
          <DocPane
            doc={doc}
            view={view}
            onView={changeView}
            html={html}
            loading={htmlLoading}
            revision={revision}
            onRefresh={refreshDocument}
          />
        }
        right={<TerminalPane settings={settings} doc={doc} onSaved={setSettings} onError={setError} />}
      />

      {booting && <div className="boot">Loading…</div>}

      {settings && (
        <SettingsDrawer
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          settings={settings}
          onSaved={setSettings}
        />
      )}
    </div>
  )
}
