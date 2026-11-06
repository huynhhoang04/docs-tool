import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from './api'

const TABS = [
  ['rules', 'Rules'],
  ['dirs', 'Directories'],
  ['files', 'Files'],
  ['audit', 'Audit'],
  ['setup', 'Setup'],
]

function rgbToHex(rgb) {
  if (typeof rgb === 'string' && /^#[0-9a-fA-F]{3,6}$/.test(rgb)) return rgb
  if (!Array.isArray(rgb) || rgb.length !== 3) return '#000000'
  return (
    '#' +
    rgb
      .map((value) => Math.max(0, Math.min(255, Math.round(Number(value) * 255))).toString(16).padStart(2, '0'))
      .join('')
  )
}

function heading(rules, name) {
  return (rules.headings && rules.headings[name]) || { size: '', bold: true, color: '#000000' }
}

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

export default function WorkspaceDrawer({ open, doc, initialTab = 'rules', onClose, onChanged, onError }) {
  const [tab, setTab] = useState(initialTab)
  const [payload, setPayload] = useState(null)
  const [rules, setRules] = useState(null)
  const [templateId, setTemplateId] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [dirInput, setDirInput] = useState('')
  const [filePath, setFilePath] = useState('')
  const [fileContent, setFileContent] = useState('')
  const [audit, setAudit] = useState(null)
  const [auditLoading, setAuditLoading] = useState(false)
  const [preview, setPreview] = useState(null)

  const load = useCallback(async () => {
    if (!doc?.id) return
    setLoading(true)
    try {
      const data = await api(`/api/workspace/${encodeURIComponent(doc.id)}`)
      setPayload(data)
      setRules(data.rules)
      setTemplateId(data.rules.template_document_id || '')
      setAudit(null)
      setPreview(null)
    } catch (error) {
      onError?.(error.message)
    } finally {
      setLoading(false)
    }
  }, [doc?.id, onError])

  useEffect(() => {
    if (!open || !doc?.id) return
    setTab(initialTab)
    setMessage('')
    setPreview(null)
    load()
  }, [open, doc?.id, initialTab, load])

  const loadAudit = useCallback(async () => {
    if (!doc?.id) return
    setAuditLoading(true)
    try {
      const data = await api(`/api/docs/${encodeURIComponent(doc.id)}/audit`)
      setAudit(data)
    } catch (error) {
      onError?.(error.message)
    } finally {
      setAuditLoading(false)
    }
  }, [doc?.id, onError])

  useEffect(() => {
    if (open && tab === 'audit' && doc?.id && !audit) loadAudit()
  }, [open, tab, doc?.id, audit, loadAudit])

  const flagged = useMemo(() => (audit?.paragraphs || []).filter((row) => hasIssues(row)), [audit])

  if (!open) return null
  if (!doc?.id) {
    return (
      <div className="drawer-overlay" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
        <aside className="drawer">
          <header className="drawer-head">
            <h2>Workspace</h2>
            <button className="btn icon" onClick={onClose}>×</button>
          </header>
          <p className="muted">Select a document first.</p>
        </aside>
      </div>
    )
  }

  function setBody(key, value) {
    setRules((prev) => ({ ...(prev || {}), body: { ...((prev || {}).body || {}), [key]: value } }))
  }

  function setHeading(name, key, value) {
    setRules((prev) => {
      const current = prev || {}
      const headings = current.headings || {}
      return {
        ...current,
        headings: { ...headings, [name]: { ...(headings[name] || {}), [key]: value } },
      }
    })
  }

  function setTop(key, patch) {
    setRules((prev) => {
      const current = prev || {}
      return { ...current, [key]: { ...(current[key] || {}), ...patch } }
    })
  }

  async function initWorkspace() {
    setBusy('init')
    try {
      const data = await api(`/api/workspace/${encodeURIComponent(doc.id)}/init`, {
        method: 'POST',
        body: { title: doc.title || '' },
      })
      setPayload(data)
      setRules(data.rules)
      setMessage('Workspace initialized.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function saveRules() {
    setBusy('save')
    setMessage('')
    try {
      const body = { ...rules, configured: true, template_document_id: templateId }
      const data = await api(`/api/workspace/${encodeURIComponent(doc.id)}/rules`, {
        method: 'PUT',
        body: { rules: body },
      })
      setPayload(data)
      setRules(data.rules)
      setMessage('Rules saved. CLAUDE.md and the skill now point at them.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function useCurrentAsTemplate() {
    setBusy('template')
    try {
      const data = await api(`/api/docs/${encodeURIComponent(doc.id)}/audit`)
      const styles = data.named_styles || {}
      const normalText = styles.NORMAL_TEXT?.text_style || {}
      const normalParagraph = styles.NORMAL_TEXT?.paragraph_style || {}
      const headingSpec = (name) => {
        const text = styles[name]?.text_style || {}
        return {
          font: text.font || normalText.font || 'Times New Roman',
          size: text.size ?? 14,
          bold: text.bold !== false,
          color: rgbToHex(text.foreground || [0, 0, 0]),
        }
      }
      setRules((prev) => ({
        ...prev,
        configured: true,
        mode: 'template',
        template_document_id: doc.id,
        body: {
          font: normalText.font || 'Times New Roman',
          size: normalText.size ?? 13,
          color: rgbToHex(normalText.foreground || [0, 0, 0]),
          alignment: normalParagraph.alignment || 'JUSTIFIED',
          line_spacing: normalParagraph.lineSpacing ? normalParagraph.lineSpacing / 100 : 1.5,
          space_after: normalParagraph.spaceBelow?.magnitude ?? 6,
          first_line_indent: normalParagraph.indentFirstLine?.magnitude ?? 0,
        },
        headings: {
          HEADING_1: headingSpec('HEADING_1'),
          HEADING_2: headingSpec('HEADING_2'),
          HEADING_3: headingSpec('HEADING_3'),
        },
        title: {
          size: styles.TITLE?.text_style?.size ?? 20,
          bold: true,
          color: rgbToHex(styles.TITLE?.text_style?.foreground || [0, 0, 0]),
        },
        subtitle: {
          size: styles.SUBTITLE?.text_style?.size ?? 14,
          italic: true,
          color: '#404040',
        },
      }))
      setTemplateId(doc.id)
      setMessage('Template values copied from this document. Adjust and save.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function previewApply() {
    setBusy('preview')
    setPreview(null)
    setMessage('')
    try {
      const body = { ...rules, configured: true, template_document_id: templateId }
      const result = await api(`/api/docs/${encodeURIComponent(doc.id)}/rules`, {
        method: 'POST',
        body: { rules: body, dry_run: true },
      })
      setPreview(result)
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function applyRules() {
    setBusy('apply')
    try {
      const body = { ...rules, configured: true, template_document_id: templateId }
      await api(`/api/workspace/${encodeURIComponent(doc.id)}/rules`, { method: 'PUT', body: { rules: body } })
      const result = await api(`/api/docs/${encodeURIComponent(doc.id)}/rules`, {
        method: 'POST',
        body: { rules: body, dry_run: false, verify: true },
      })
      setPreview(null)
      const warnings = result.warnings || []
      setMessage(
        result.needs_review
          ? `Applied to ${result.paragraph_count} paragraphs, ${warnings.length} warning(s). Open Audit to fix.`
          : `Applied and verified ${result.paragraph_count} paragraphs.`,
      )
      onChanged?.()
      loadAudit()
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function addDir() {
    if (!dirInput.trim()) return
    setBusy('dir')
    try {
      const data = await api(`/api/workspace/${encodeURIComponent(doc.id)}/dirs`, {
        method: 'POST',
        body: { path: dirInput.trim() },
      })
      setPayload(data)
      setDirInput('')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function removeDir(path) {
    setBusy('dir')
    try {
      const data = await api(
        `/api/workspace/${encodeURIComponent(doc.id)}/dirs?path=${encodeURIComponent(path)}`,
        { method: 'DELETE' },
      )
      setPayload(data)
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function openFile(path) {
    setBusy('file')
    try {
      const data = await api(
        `/api/workspace/${encodeURIComponent(doc.id)}/file?path=${encodeURIComponent(path)}`,
      )
      setFilePath(data.path)
      setFileContent(data.content)
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function saveFile() {
    setBusy('file')
    try {
      const data = await api(`/api/workspace/${encodeURIComponent(doc.id)}/file`, {
        method: 'PUT',
        body: { path: filePath, content: fileContent },
      })
      setFileContent(data.content)
      setMessage(`${filePath} saved.`)
      load()
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function fixParagraph(row) {
    setBusy(`fix-${row.index}`)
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
      setMessage(`Fixed paragraph at ${row.index}.`)
      onChanged?.()
      await loadAudit()
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  const currentRules = rules || payload?.rules || {}
  const body = currentRules.body || {}
  const templateMode = currentRules.mode === 'template'

  return (
    <div className="drawer-overlay" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <aside className="drawer workspace-drawer">
        <header className="drawer-head">
          <div>
            <h2>Workspace</h2>
            <p className="muted small">{doc.title}</p>
          </div>
          <button className="btn icon" onClick={onClose} title="Close">
            ×
          </button>
        </header>

        <div className="drawer-tabs">
          {TABS.map(([key, label]) => (
            <button key={key} className={`drawer-tab ${tab === key ? 'active' : ''}`} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
        </div>

        {message && <div className="drawer-message">{message}</div>}
        {loading && <p className="muted small">Loading…</p>}
        {payload && !payload.initialized && (
          <div className="banner info">
            Workspace is not initialized yet.
            <button className="btn ghost small" onClick={initWorkspace} disabled={busy === 'init'}>
              Initialize
            </button>
          </div>
        )}

        {tab === 'rules' && (
          <section className="drawer-section">
            <h3>Document rules</h3>
            <p className="muted small">
              These rules drive <code>gdocs_apply_rules</code> and the <code>google-docs</code> skill. Blank = use the
              values below; template = copy named styles and page setup from another document.
            </p>

            <div className="segmented">
              <button
                className={!templateMode ? 'active' : ''}
                onClick={() => setRules((prev) => ({ ...prev, mode: 'blank' }))}
              >
                Blank + rules
              </button>
              <button
                className={templateMode ? 'active' : ''}
                onClick={() => setRules((prev) => ({ ...prev, mode: 'template' }))}
              >
                Template
              </button>
            </div>

            {templateMode && (
              <div className="field">
                <label>Template document ID</label>
                <div className="row">
                  <input value={templateId} onChange={(event) => setTemplateId(event.target.value)} placeholder="Google Doc ID" />
                  <button className="btn ghost small" onClick={useCurrentAsTemplate} disabled={busy === 'template'}>
                    Use current doc
                  </button>
                </div>
              </div>
            )}

            <div className="rule-grid">
              <div className="field">
                <label>Language</label>
                <input value={currentRules.language || ''} onChange={(event) => setRules((prev) => ({ ...prev, language: event.target.value }))} />
              </div>
              <div className="field">
                <label>Numbering</label>
                <input value={currentRules.numbering || ''} onChange={(event) => setRules((prev) => ({ ...prev, numbering: event.target.value }))} placeholder="decimal, 1.1, none" />
              </div>
            </div>

            <h4>Body text</h4>
            <div className="rule-grid">
              <div className="field">
                <label>Font</label>
                <input value={body.font || ''} onChange={(event) => setBody('font', event.target.value)} />
              </div>
              <div className="field">
                <label>Size (pt)</label>
                <input type="number" step="0.5" value={body.size ?? ''} onChange={(event) => setBody('size', event.target.value)} />
              </div>
              <div className="field">
                <label>Color</label>
                <input type="color" value={rgbToHex(body.color || [0, 0, 0])} onChange={(event) => setBody('color', event.target.value)} />
              </div>
              <div className="field">
                <label>Alignment</label>
                <select value={body.alignment || 'JUSTIFIED'} onChange={(event) => setBody('alignment', event.target.value)}>
                  <option value="START">Left</option>
                  <option value="CENTER">Center</option>
                  <option value="END">Right</option>
                  <option value="JUSTIFIED">Justified</option>
                </select>
              </div>
              <div className="field">
                <label>Line spacing</label>
                <input type="number" step="0.05" value={body.line_spacing ?? 1.5} onChange={(event) => setBody('line_spacing', event.target.value)} />
              </div>
              <div className="field">
                <label>Space after (pt)</label>
                <input type="number" step="1" value={body.space_after ?? 6} onChange={(event) => setBody('space_after', event.target.value)} />
              </div>
              <div className="field">
                <label>First line indent (pt)</label>
                <input type="number" step="1" value={body.first_line_indent ?? 0} onChange={(event) => setBody('first_line_indent', event.target.value)} />
              </div>
            </div>

            <h4>Headings</h4>
            {['HEADING_1', 'HEADING_2', 'HEADING_3'].map((name) => {
              const spec = heading(currentRules, name)
              return (
                <div className="rule-row" key={name}>
                  <span className="rule-name">{name.replace('HEADING_', 'H')}</span>
                  <input value={spec.font || ''} placeholder="font" onChange={(event) => setHeading(name, 'font', event.target.value)} />
                  <input type="number" step="0.5" value={spec.size ?? ''} placeholder="size" onChange={(event) => setHeading(name, 'size', event.target.value)} />
                  <label className="check">
                    <input type="checkbox" checked={Boolean(spec.bold)} onChange={(event) => setHeading(name, 'bold', event.target.checked)} />
                    bold
                  </label>
                  <input type="color" value={rgbToHex(spec.color || [0, 0, 0])} onChange={(event) => setHeading(name, 'color', event.target.value)} />
                </div>
              )
            })}

            <h4>Title / subtitle</h4>
            <div className="rule-grid">
              <div className="field">
                <label>Title size</label>
                <input type="number" step="0.5" value={currentRules.title?.size ?? 20} onChange={(event) => setTop('title', { size: event.target.value })} />
              </div>
              <div className="field">
                <label>Title color</label>
                <input type="color" value={rgbToHex(currentRules.title?.color || [0, 0, 0])} onChange={(event) => setTop('title', { color: event.target.value })} />
              </div>
              <div className="field">
                <label>Subtitle size</label>
                <input type="number" step="0.5" value={currentRules.subtitle?.size ?? 14} onChange={(event) => setTop('subtitle', { size: event.target.value })} />
              </div>
            </div>

            <div className="field">
              <label>Notes for Claude</label>
              <textarea rows={3} value={currentRules.notes || ''} onChange={(event) => setRules((prev) => ({ ...prev, notes: event.target.value }))} />
            </div>

            <div className="row">
              <button className="btn" onClick={saveRules} disabled={busy === 'save'}>
                {busy === 'save' ? 'Saving…' : 'Save rules'}
              </button>
              <button className="btn primary" onClick={previewApply} disabled={busy === 'preview'}>
                {busy === 'preview' ? 'Checking…' : 'Preview apply'}
              </button>
            </div>

            {preview && (
              <div className="apply-preview">
                <p>
                  <b>{preview.paragraph_count}</b> paragraphs, <b>{preview.request_count}</b> requests.
                </p>
                <ul>
                  {(preview.preview || []).slice(0, 12).map((item) => (
                    <li key={item.index}>
                      <span className="mono">{item.index}</span> [{item.named_style}] {item.text}
                    </li>
                  ))}
                </ul>
                <button className="btn primary" onClick={applyRules} disabled={busy === 'apply'}>
                  {busy === 'apply' ? 'Applying…' : 'Apply to document'}
                </button>
              </div>
            )}
          </section>
        )}

        {tab === 'dirs' && (
          <section className="drawer-section">
            <h3>Attached directories</h3>
            <p className="muted small">
              Extra folders Claude can read while working (knowledge, templates, references). They are passed as
              <code>--add-dir</code>.
            </p>
            <div className="row">
              <input value={dirInput} onChange={(event) => setDirInput(event.target.value)} placeholder="/absolute/path/to/notes" />
              <button className="btn" onClick={addDir} disabled={busy === 'dir'}>
                Add
              </button>
            </div>
            <ul className="path-list">
              {(payload?.attached_dirs || []).map((path) => (
                <li key={path}>
                  <span className="mono">{path}</span>
                  <button className="btn ghost small" onClick={() => removeDir(path)}>
                    Remove
                  </button>
                </li>
              ))}
              {(payload?.attached_dirs || []).length === 0 && <li className="muted">No directories attached.</li>}
            </ul>
            <p className="muted small">
              Files in <code>{payload?.path}/knowledge</code> are always available. Add them from the Files tab.
            </p>
          </section>
        )}

        {tab === 'files' && (
          <section className="drawer-section">
            <h3>Workspace files</h3>
            <ul className="file-list">
              {(payload?.files || []).map((file) => (
                <li key={file.path}>
                  <button className="link" onClick={() => openFile(file.path)}>
                    {file.path}
                  </button>
                  <span className="muted small">{file.size} B</span>
                </li>
              ))}
            </ul>
            {filePath && (
              <div className="file-editor">
                <div className="row">
                  <b className="mono">{filePath}</b>
                  <button className="btn small" onClick={saveFile} disabled={busy === 'file'}>
                    Save
                  </button>
                </div>
                <textarea rows={16} value={fileContent} onChange={(event) => setFileContent(event.target.value)} />
              </div>
            )}
          </section>
        )}

        {tab === 'audit' && (
          <section className="drawer-section">
            <div className="section-title">
              <h3>Format audit</h3>
              <button className="btn ghost small" onClick={loadAudit} disabled={auditLoading}>
                {auditLoading ? 'Auditing…' : 'Refresh'}
              </button>
            </div>
            {!audit && <p className="muted small">Run the audit to see formatting problems.</p>}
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
                      {flagged.slice(0, 60).map((row) => (
                        <tr key={row.index}>
                          <td className="mono">{row.index}</td>
                          <td>{row.text}</td>
                          <td className="mono">{row.named_style}</td>
                          <td className="small">{flagText(row.flags)}</td>
                          <td>
                            <button
                              className="btn ghost small"
                              onClick={() => fixParagraph(row)}
                              disabled={busy === `fix-${row.index}`}
                              title="Re-apply this paragraph's named style and clear direct formatting"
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
          </section>
        )}

        {tab === 'setup' && (
          <section className="drawer-section">
            <h3>Setup</h3>
            <dl className="paths">
              <dt>Path</dt>
              <dd className="mono">{payload?.path}</dd>
              <dt>Rules</dt>
              <dd>{currentRules.configured ? 'configured' : 'not configured'}</dd>
              <dt>Skill</dt>
              <dd className="mono">.claude/skills/google-docs/SKILL.md</dd>
            </dl>
            <div className="row">
              <button className="btn" onClick={initWorkspace} disabled={busy === 'init'}>
                Initialize / regenerate
              </button>
              <button
                className="btn ghost"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(JSON.stringify(payload?.mcp_config || {}, null, 2))
                    setMessage('MCP config copied.')
                  } catch (error) {
                    setMessage('Could not access the clipboard.')
                  }
                }}
              >
                Copy MCP config
              </button>
            </div>
            <pre className="snippet">{JSON.stringify(payload?.mcp_config || {}, null, 2)}</pre>
          </section>
        )}
      </aside>
    </div>
  )
}
