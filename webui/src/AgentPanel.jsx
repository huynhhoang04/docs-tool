import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, googleDocUrl } from './api'

const FILE_LABELS = {
  claude_md: 'CLAUDE.md',
  skill: '.claude/skills/google-docs/SKILL.md',
  mcp: '.mcp.json',
  settings: '.claude/settings.local.json',
}

function StatusItem({ label, value, ok }) {
  return (
    <div className="status-item">
      <span className="status-label">{label}</span>
      <span className={`status-value ${ok ? 'ok-text' : 'warn-text'}`}>{value || 'not found'}</span>
    </div>
  )
}

function StepLog({ steps }) {
  if (!steps || steps.length === 0) return null
  return (
    <div className="step-log">
      {steps.map((step, index) => (
        <div key={`${step.step}-${index}`} className="step-row">
          <span className={`step-dot ${step.ok ? 'ok' : 'bad'}`} />
          <span className="step-name">{step.step}</span>
          <span className="step-detail">
            {step.error || step.message || step.path || step.uri || 'done'}
          </span>
        </div>
      ))}
    </div>
  )
}

export default function AgentPanel({ doc, settings, onSaved, onError, onAudit }) {
  const [list, setList] = useState([])
  const [selected, setSelected] = useState('')
  const [status, setStatus] = useState(null)
  const [mcpUser, setMcpUser] = useState(null)
  const [mcpConfig, setMcpConfig] = useState(null)
  const [dirInput, setDirInput] = useState('')
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [testOutput, setTestOutput] = useState('')
  const [steps, setSteps] = useState([])

  const refresh = useCallback(async () => {
    try {
      const [dirsData, launch, user, config] = await Promise.all([
        api('/api/dirs'),
        api('/api/launch/status'),
        api('/api/mcp/user'),
        api('/api/mcp/config'),
      ])
      setList(dirsData.directories || [])
      setStatus(launch)
      setMcpUser(user)
      setMcpConfig(config)
    } catch (error) {
      onError?.(error.message)
    }
  }, [onError])

  useEffect(() => {
    refresh()
  }, [refresh])

  useEffect(() => {
    if (list.length === 0) {
      setSelected('')
      return
    }
    if (selected && list.some((item) => item.path === selected)) return
    const preferred = settings?.ui?.last_dir
    const next = preferred && list.some((item) => item.path === preferred) ? preferred : list[0].path
    setSelected(next)
  }, [list, selected, settings])

  const current = useMemo(() => list.find((item) => item.path === selected) || null, [list, selected])
  const docUrl = doc?.id ? googleDocUrl(doc.id) : ''

  function saveLastDir(path) {
    api('/api/settings', { method: 'PUT', body: { ui: { last_dir: path } } })
      .then(onSaved)
      .catch(() => {})
  }

  function selectDir(path) {
    setSelected(path)
    setMessage('')
    setSteps([])
    saveLastDir(path)
  }

  async function addDir() {
    if (!dirInput.trim()) return
    setBusy('dir')
    setMessage('')
    try {
      const data = await api('/api/dirs', { method: 'POST', body: { path: dirInput.trim() } })
      setList(data.directories || [])
      setSelected(data.directory?.path || '')
      setDirInput('')
      saveLastDir(data.directory?.path || '')
      setMessage('Directory added.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function removeDir() {
    if (!selected) return
    setBusy('dir')
    try {
      const data = await api(`/api/dirs?path=${encodeURIComponent(selected)}`, { method: 'DELETE' })
      setList(data.directories || [])
      setMessage('Directory removed from the list (files untouched).')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function initDir() {
    if (!selected) return
    setBusy('init')
    setMessage('')
    try {
      const data = await api('/api/dirs/init', { method: 'POST', body: { path: selected } })
      setList(data.directories || [])
      setMessage('Workspace initialized: CLAUDE.md, skill, .mcp.json and settings.local.json.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function installHelper() {
    setBusy('helper')
    setMessage('')
    try {
      const data = await api('/api/launch/helper', { method: 'POST' })
      setMessage(data.output || 'VS Code helper installed.')
      await refresh()
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function installUserMcp() {
    setBusy('mcp')
    setMessage('')
    try {
      setMcpUser(await api('/api/mcp/user', { method: 'POST' }))
      setMessage('gdocs-bridge installed in the user Claude config (~/.claude.json).')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function removeUserMcp() {
    setBusy('mcp')
    try {
      setMcpUser(await api('/api/mcp/user', { method: 'DELETE' }))
      setMessage('gdocs-bridge removed from the user config.')
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function testMcp() {
    setBusy('test')
    setTestOutput('')
    try {
      const data = await api(`/api/mcp/test${selected ? `?path=${encodeURIComponent(selected)}` : ''}`)
      setTestOutput(data.output || (data.ok ? 'ok' : 'failed'))
    } catch (error) {
      setTestOutput(error.message)
    } finally {
      setBusy('')
    }
  }

  async function launch(kind) {
    if (!selected) {
      setMessage('Pick or add a directory first.')
      return
    }
    setBusy(kind)
    setMessage('')
    setSteps([])
    try {
      let data
      if (kind === 'vscode') {
        data = await api('/api/launch/vscode', { method: 'POST', body: { path: selected } })
        setMessage(`VS Code opened at ${data.path}.`)
      } else if (kind === 'browser') {
        if (!docUrl) throw new Error('Pick a Google Doc first.')
        data = await api('/api/launch/browser', { method: 'POST', body: { url: docUrl } })
        setMessage(data.external ? data.message : 'Document opened in the VS Code Simple Browser.')
      } else if (kind === 'claude') {
        data = await api('/api/launch/claude', {
          method: 'POST',
          body: { path: selected, url: docUrl, document_id: doc?.id || '' },
        })
        setMessage('Claude Code opened with the document prompt.')
      } else if (kind === 'all') {
        if (!docUrl) throw new Error('Pick a Google Doc first.')
        data = await api('/api/launch/all', {
          method: 'POST',
          body: { path: selected, url: docUrl, document_id: doc?.id || '' },
        })
        setSteps(data.steps || [])
        setMessage(data.ok ? 'VS Code, browser and Claude launched.' : 'Some launch steps failed; see the log.')
      }
      saveLastDir(selected)
    } catch (error) {
      setMessage(error.message)
    } finally {
      setBusy('')
    }
  }

  async function copyMcp() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(mcpConfig?.project || {}, null, 2))
      setMessage('MCP JSON copied.')
    } catch (error) {
      setMessage('Could not access the clipboard.')
    }
  }

  return (
    <section className="agent-panel">
      <div className="agent-scroll">
        <section className="agent-section">
          <div className="section-title">
            <h3>VS Code & SDK</h3>
            <button className="btn ghost small" onClick={refresh}>
              Refresh
            </button>
          </div>
          <div className="status-grid">
            <StatusItem label="Claude CLI" value={status?.claude?.version} ok={Boolean(status?.claude?.version)} />
            <StatusItem label="VS Code" value={status?.code?.version} ok={Boolean(status?.code?.version)} />
            <StatusItem
              label="Claude extension"
              value={status?.extension?.version}
              ok={Boolean(status?.extension?.installed)}
            />
            <StatusItem
              label="Simple Browser helper"
              value={status?.helper?.installed ? status?.helper?.version : 'not installed'}
              ok={Boolean(status?.helper?.installed)}
            />
          </div>
          {status && !status.helper?.installed && (
            <div className="row">
              <button className="btn small" onClick={installHelper} disabled={busy === 'helper'}>
                {busy === 'helper' ? 'Installing…' : 'Install helper'}
              </button>
              <span className="muted small">
                Tiny extension used to open the Simple Browser from this page.
              </span>
            </div>
          )}
          {status && !status.extension?.installed && (
            <p className="muted small">
              Claude Code VS Code extension is not installed. Install <code>anthropic.claude-code</code> in VS Code.
            </p>
          )}
        </section>

        <section className="agent-section">
          <h3>Directories</h3>
          <p className="muted small">
            Global list, not tied to a document. Init writes CLAUDE.md, the google-docs skill, .mcp.json and
            settings.local.json into the directory.
          </p>
          <div className="row">
            <select className="input" value={selected} onChange={(event) => selectDir(event.target.value)}>
              {list.length === 0 && <option value="">No directories</option>}
              {list.map((item) => (
                <option key={item.path} value={item.path}>
                  {item.path}
                </option>
              ))}
            </select>
            <span className={`chip ${current?.initialized ? 'ok' : 'warn'}`}>
              {current?.initialized ? 'initialized' : 'not initialized'}
            </span>
          </div>
          <div className="row">
            <input
              className="input grow"
              value={dirInput}
              onChange={(event) => setDirInput(event.target.value)}
              placeholder="/absolute/path/to/project"
            />
            <button className="btn" onClick={addDir} disabled={busy === 'dir'}>
              Add
            </button>
            <button className="btn ghost" onClick={removeDir} disabled={!selected || busy === 'dir'}>
              Remove
            </button>
            <button className="btn primary" onClick={initDir} disabled={!selected || busy === 'init'}>
              {busy === 'init' ? 'Initializing…' : 'Initialize'}
            </button>
          </div>
          {current && (
            <div className="file-badges">
              {Object.entries(FILE_LABELS).map(([key, label]) => (
                <span key={key} className={`chip small ${current.files?.[key] ? 'ok' : 'warn'}`}>
                  {current.files?.[key] ? '✓' : '○'} {label}
                </span>
              ))}
            </div>
          )}
        </section>

        <section className="agent-section">
          <h3>Launch</h3>
          <p className="muted small">
            {doc ? `Document: ${doc.title} — ${docUrl}` : 'Pick a Google Doc in the header first.'}
          </p>
          <div className="launch-grid">
            <button className="btn" onClick={() => launch('vscode')} disabled={!selected || Boolean(busy)}>
              Open VS Code
            </button>
            <button className="btn" onClick={() => launch('browser')} disabled={!selected || !doc || Boolean(busy)}>
              Open doc in VS Code browser
            </button>
            <button className="btn" onClick={() => launch('claude')} disabled={!selected || Boolean(busy)}>
              Open Claude Code
            </button>
            <button className="btn primary" onClick={() => launch('all')} disabled={!selected || !doc || Boolean(busy)}>
              Launch all
            </button>
          </div>
          <p className="muted small">
            Claude opens with a prompt containing the document URL/ID and the instruction to read <code>rule.md</code>{' '}
            if present. Sessions and images live in the Claude extension.
          </p>
          <StepLog steps={steps} />
        </section>

        <section className="agent-section">
          <h3>MCP server</h3>
          <p className="muted small">
            User scope is the one-time setup for Claude Code/VS Code. The project <code>.mcp.json</code> is a copy per
            directory and may still ask for approval; with user scope installed it is not needed.
          </p>
          <div className="mcp-status">
            <span className={`chip ${current?.files?.mcp ? 'ok' : 'warn'}`}>
              project .mcp.json: {current?.files?.mcp ? 'ready' : 'not initialized'}
            </span>
            <span className={`chip ${mcpUser?.installed ? 'ok' : 'warn'}`}>
              user scope: {mcpUser?.installed ? 'installed' : 'not installed'}
            </span>
          </div>
          <div className="row">
            <button className="btn small" onClick={installUserMcp} disabled={busy === 'mcp'}>
              Install user-scope MCP
            </button>
            <button className="btn ghost small" onClick={removeUserMcp} disabled={busy === 'mcp'}>
              Remove
            </button>
            <button className="btn ghost small" onClick={testMcp} disabled={busy === 'test'}>
              {busy === 'test' ? 'Testing…' : 'Test (claude mcp list)'}
            </button>
            <button className="btn ghost small" onClick={copyMcp}>
              Copy JSON
            </button>
          </div>
          {mcpUser?.path && <p className="muted small mono">{mcpUser.path}</p>}
          {testOutput && <pre className="snippet">{testOutput}</pre>}
          <pre className="snippet mcp-preview">{JSON.stringify(mcpConfig?.project || {}, null, 2)}</pre>
        </section>

        {message && <div className="drawer-message">{message}</div>}
        <div className="row">
          <button className="btn ghost small" onClick={onAudit} disabled={!doc}>
            Open format audit
          </button>
        </div>
      </div>
    </section>
  )
}
