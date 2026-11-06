import { useEffect, useRef, useState } from 'react'
import { api } from './api'

export default function DocPicker({ current, connected, onSelect, onCreated, onError }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [docs, setDocs] = useState([])
  const [loading, setLoading] = useState(false)
  const boxRef = useRef(null)

  useEffect(() => {
    const outside = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', outside)
    return () => document.removeEventListener('mousedown', outside)
  }, [])

  useEffect(() => {
    if (!open || !connected) return undefined
    let alive = true
    const timer = setTimeout(async () => {
      setLoading(true)
      try {
        const data = await api(`/api/docs?query=${encodeURIComponent(query)}&limit=30`)
        if (alive) setDocs(data.documents || [])
      } catch (error) {
        if (alive) onError?.(error.message)
      } finally {
        if (alive) setLoading(false)
      }
    }, 220)
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [open, query, connected, onError])

  async function createDocument() {
    const title = window.prompt('New Google Doc title')
    if (!title || !title.trim()) return
    try {
      const created = await api('/api/docs', { method: 'POST', body: { title: title.trim() } })
      setOpen(false)
      onCreated?.(created)
    } catch (error) {
      onError?.(error.message)
    }
  }

  return (
    <div className="doc-picker" ref={boxRef}>
      <button className="doc-current" onClick={() => setOpen((value) => !value)}>
        <span className="doc-current-label">
          <span className="doc-current-title">{current?.title || 'Select a document'}</span>
          {current?.id && <span className="doc-current-id mono">{current.id.slice(0, 10)}…</span>}
        </span>
        <span className="chev">▾</span>
      </button>

      {open && (
        <div className="doc-popover">
          <input
            className="doc-search"
            autoFocus
            placeholder="Search Google Docs…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {!connected ? (
            <div className="doc-empty">Connect Google in Settings to list your documents.</div>
          ) : loading ? (
            <div className="doc-empty">Searching…</div>
          ) : docs.length === 0 ? (
            <div className="doc-empty">No documents matched.</div>
          ) : (
            <div className="doc-list">
              {docs.map((item) => (
                <button
                  key={item.id}
                  className={`doc-row ${current?.id === item.id ? 'active' : ''}`}
                  onClick={() => {
                    onSelect?.(item)
                    setOpen(false)
                  }}
                >
                  <span className="doc-row-name">{item.name}</span>
                  <span className="doc-row-meta">{(item.modifiedTime || '').slice(0, 10)}</span>
                </button>
              ))}
            </div>
          )}
          <div className="doc-popover-foot">
            <button className="btn ghost small" onClick={createDocument}>
              + New document
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
