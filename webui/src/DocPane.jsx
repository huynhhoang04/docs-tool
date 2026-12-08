import { drivePreviewUrl, googleDocUrl } from './api'

export default function DocPane({ doc, view, onView, html, source, loading, revision, onRefresh, onAudit }) {
  if (!doc) {
    return (
      <section className="doc-pane">
        <div className="empty-pane">
          <div className="empty-logo">GD</div>
          <h2>No document selected</h2>
          <p>Pick a Google Doc above, or create a new one. The right pane runs Claude Code with the docs tools ready.</p>
        </div>
      </section>
    )
  }

  return (
    <section className="doc-pane">
      <div className="pane-bar">
        <div className="pane-title">
          <span className="doc-title" title={doc.title}>
            {doc.title}
          </span>
          <span className="chip mono" title="Docs API revision">
            {revision ? revision.slice(0, 10) : 'rev —'}
          </span>
        </div>
        <div className="pane-actions">
          <div className="segmented">
            <button className={view === 'drive' ? 'active' : ''} onClick={() => onView('drive')}>
              Google
            </button>
            <button className={view === 'rendered' ? 'active' : ''} onClick={() => onView('rendered')}>
              Rendered
            </button>
            <button className={view === 'source' ? 'active' : ''} onClick={() => onView('source')}>
              Source
            </button>
          </div>
          <button className="btn ghost small" onClick={onAudit} title="Format audit">
            Audit
          </button>
          <button className="btn icon" onClick={onRefresh} title="Refresh">
            ↻
          </button>
          <a className="btn icon" href={googleDocUrl(doc.id)} target="_blank" rel="noreferrer" title="Open in Google Docs">
            ↗
          </a>
        </div>
      </div>

      <div className="doc-frame-wrap">
        {view === 'drive' ? (
          <iframe
            key={`drive-${doc.id}-${revision}`}
            className="doc-frame"
            src={drivePreviewUrl(doc.id)}
            title="Google Docs preview"
          />
        ) : view === 'source' ? (
          loading ? (
            <div className="frame-loading">Reading document…</div>
          ) : (
            <pre className="doc-source">{source || 'Nothing read yet.'}</pre>
          )
        ) : loading ? (
          <div className="frame-loading">Rendering document…</div>
        ) : (
          <iframe
            key={`rendered-${doc.id}-${revision}`}
            className="doc-frame"
            sandbox=""
            srcDoc={html || '<!doctype html><body style="font-family:sans-serif;padding:24px;color:#444">Nothing rendered yet.</body>'}
            title="Rendered document"
          />
        )}
      </div>
      {view === 'drive' && (
        <div className="frame-hint">
          Drive preview is read-only and can be blank if Google cookies are blocked. Switch to <b>Rendered</b> for a mirror built from the Docs API.
        </div>
      )}
    </section>
  )
}
