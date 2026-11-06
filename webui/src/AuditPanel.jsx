import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from './api'

function flagText(flags) {
  const parts = []
  if (flags.body_looks_like_heading) parts.push('looks like heading')
  if (flags.heading_looks_like_body) parts.push('heading looks like body')
  if (flags.mixed_fonts) parts.push('mixed fonts')
  if (flags.mixed_sizes) parts.push('mixed sizes')
  if (flags.manual_numbering) parts.push('manual numbering')
  if (flags.manual_bullet) parts.push('manual bullet')
  if (Array.isArray(flags.direct_formatting) && flags.direct_formatting.length) {
    parts.push(`direct: ${flags.direct_formatting.join(', ')}`)
  }
  return parts.join(' · ')
}

function hasIssues(row) {
  const flags = row.flags || {}
  return Boolean(
    flags.body_looks_like_heading ||
      flags.heading_looks_like_body ||
      flags.mixed_fonts ||
      flags.mixed_sizes ||
      flags.manual_numbering ||
      flags.manual_bullet ||
      (Array.isArray(flags.direct_formatting) && flags.direct_formatting.length),
  )
}

export default function AuditPanel({ doc, onChanged, onError }) {
  const [audit, setAudit] = useState(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')

  const load = useCallback(async () => {
    if (!doc?.id) return
    setLoading(true)
    setMessage('')
    try {
      setAudit(await api(`/api/docs/${encodeURIComponent(doc.id)}/audit`))
    } catch (error) {
      setMessage(error.message)
    } finally {
      setLoading(false)
    }
  }, [doc?.id])

  useEffect(() => {
    setAudit(null)
    if (doc?.id) load()
  }, [doc?.id, load])

  const flagged = useMemo(() => (audit?.paragraphs || []).filter((row) => hasIssues(row)), [audit])

  async function fix(row) {
    setBusy(`fix-${row.index}`)
    setMessage('')
    try {
      await api(`/api/docs/${encodeURIComponent(doc.id)}/paragraph-style`, {
        method: 'POST',
        body: {
          anchor: { type: 'index', index: row.index },
          named_style: row.named_style,
          clear_direct: true,
          verify: true,
        },
      })
      setMessage(`Re-applied ${row.named_style} at ${row.index}.`)
      await load()
      onChanged?.()
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  if (!doc) {
    return (
      <section className="audit-panel">
        <div className="empty-pane">
          <h2>No document selected</h2>
          <p>Pick a Google Doc to audit its formatting.</p>
        </div>
      </section>
    )
  }

  return (
    <section className="audit-panel">
      <div className="audit-scroll">
        <div className="section-title">
          <h3>Format audit</h3>
          <button className="btn ghost small" onClick={load} disabled={loading}>
            {loading ? 'Auditing…' : 'Refresh'}
          </button>
        </div>
        <p className="muted small">
          Flags paragraphs that only look like headings, headings that lost their style, direct formatting and manual
          numbering. Fix re-applies the paragraph's named style and clears direct formatting.
        </p>
        {message && <div className="drawer-message">{message}</div>}
        {audit && (
          <>
            <div className="audit-summary">
              {Object.entries(audit.summary || {})
                .filter(([, value]) => value)
                .map(([key, value]) => (
                  <span className="chip warn small" key={key}>
                    {key.replaceAll('_', ' ')}: {value}
                  </span>
                ))}
              {flagged.length === 0 && <span className="chip ok small">no problems found</span>}
            </div>
            {flagged.length > 0 && (
              <table className="audit-table">
                <thead>
                  <tr>
                    <th>idx</th>
                    <th>text</th>
                    <th>style</th>
                    <th>issues</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {flagged.slice(0, 80).map((row) => (
                    <tr key={row.index}>
                      <td className="mono">{row.index}</td>
                      <td>{row.text}</td>
                      <td className="mono">{row.named_style}</td>
                      <td className="small">{flagText(row.flags)}</td>
                      <td>
                        <button
                          className="btn ghost small"
                          onClick={() => fix(row)}
                          disabled={busy === `fix-${row.index}`}
                        >
                          Fix
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </section>
  )
}
