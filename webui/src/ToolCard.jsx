import { useState } from 'react'

function parseJson(value) {
  if (!value) return null
  try {
    return JSON.parse(value)
  } catch (error) {
    return null
  }
}

function shortName(name = '') {
  if (name.startsWith('mcp__')) {
    const parts = name.split('__')
    return parts.slice(2).join('__') || name
  }
  return name
}

function summarize(message) {
  const input = message.input || {}
  const bits = []
  if (input.document_id) bits.push(String(input.document_id).slice(0, 12))
  if (typeof input.scope === 'string') bits.push(input.scope)
  if (input.named_style) bits.push(input.named_style)
  if (input.anchor && typeof input.anchor === 'object') {
    if (input.anchor.text) bits.push(`@${input.anchor.text}`)
    else if (input.anchor.index !== undefined) bits.push(`#${input.anchor.index}`)
    else if (input.anchor.type) bits.push(input.anchor.type)
  }
  if (input.find) bits.push(`“${String(input.find).slice(0, 24)}”`)
  if (input.path) bits.push(String(input.path))
  if (input.command) bits.push(String(input.command).slice(0, 40))
  return bits.join(' · ')
}

function preview(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') {
    try {
      return JSON.stringify(JSON.parse(value), null, 2)
    } catch (error) {
      return value
    }
  }
  return JSON.stringify(value, null, 2)
}

export default function ToolCard({ message }) {
  const [open, setOpen] = useState(false)
  const result = parseJson(message.result)
  const warnings = Array.isArray(result?.warnings) ? result.warnings : []
  const needsReview = Boolean(result?.needs_review) || warnings.length > 0
  const applied = Array.isArray(result?.applied) ? result.applied : []

  return (
    <div className={`tool-card ${message.isError ? 'error' : ''} ${needsReview ? 'review' : ''}`}>
      <button className="tool-head" onClick={() => setOpen((value) => !value)}>
        <span className="tool-dot" data-status={message.status || 'done'} />
        <span className="tool-name">{shortName(message.name)}</span>
        <span className="tool-summary">{summarize(message)}</span>
        {needsReview && <span className="chip warn small">review</span>}
        {!needsReview && message.status === 'running' && <span className="chip small">running</span>}
        <span className="tool-chev">{open ? '▴' : '▾'}</span>
      </button>
      {open && (
        <div className="tool-body">
          {message.input && (
            <>
              <div className="tool-label">input</div>
              <pre className="tool-pre">{preview(message.input)}</pre>
            </>
          )}
          {message.result && (
            <>
              <div className="tool-label">result</div>
              <pre className={`tool-pre ${message.isError ? 'danger' : ''}`}>{preview(message.result)}</pre>
            </>
          )}
          {applied.length > 0 && (
            <div className="tool-applied">
              {applied.length} paragraph{applied.length === 1 ? '' : 's'} touched
            </div>
          )}
          {warnings.length > 0 && (
            <ul className="tool-warnings">
              {warnings.slice(0, 8).map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
