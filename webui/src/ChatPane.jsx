import { useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, chatUrl, uploadImage, uploadUrl } from './api'
import ToolCard from './ToolCard'

let localKey = 0
const nextKey = () => `local-${++localKey}`

function applyEvent(messages, event) {
  switch (event.type) {
    case 'user':
      return [...messages, { key: event.seq || nextKey(), role: 'user', text: event.text, images: event.images || [] }]
    case 'assistant_delta': {
      const index = findStreaming(messages)
      if (index >= 0) {
        const copy = [...messages]
        copy[index] = { ...copy[index], text: (copy[index].text || '') + event.text }
        return copy
      }
      return [...messages, { key: event.seq || nextKey(), role: 'assistant', text: event.text, streaming: true }]
    }
    case 'assistant_text': {
      const index = findStreaming(messages)
      if (index >= 0) {
        const copy = [...messages]
        copy[index] = { ...copy[index], text: event.text, streaming: false }
        return copy
      }
      return [...messages, { key: event.seq || nextKey(), role: 'assistant', text: event.text }]
    }
    case 'tool_use':
      return [
        ...messages,
        {
          key: event.tool_use_id || nextKey(),
          role: 'tool',
          id: event.tool_use_id,
          name: event.name,
          input: event.input,
          status: 'running',
        },
      ]
    case 'tool_result': {
      const index = messages.findIndex((item) => item.role === 'tool' && item.id === event.tool_use_id)
      if (index >= 0) {
        const copy = [...messages]
        copy[index] = {
          ...copy[index],
          result: event.content,
          isError: Boolean(event.is_error),
          status: 'done',
        }
        return copy
      }
      return [
        ...messages,
        { key: nextKey(), role: 'tool', id: event.tool_use_id, name: 'tool', result: event.content, status: 'done' },
      ]
    }
    case 'permission_request':
      return [
        ...messages,
        {
          key: event.request_id || nextKey(),
          role: 'permission',
          requestId: event.request_id,
          tool: event.tool,
          input: event.input,
          title: event.title,
          status: 'pending',
        },
      ]
    case 'permission_resolved':
      return messages.map((item) =>
        item.role === 'permission' && item.requestId === event.request_id
          ? { ...item, status: 'resolved', allow: Boolean(event.allow) }
          : item,
      )
    case 'result':
      return [...messages, { key: event.seq || nextKey(), role: 'result', ...event }]
    case 'error':
      return [...messages, { key: event.seq || nextKey(), role: 'error', text: event.message }]
    default:
      return messages
  }
}

function findStreaming(messages) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === 'assistant' && messages[index].streaming) return index
  }
  return -1
}

function foldEvents(events) {
  let messages = []
  let lastSeq = 0
  for (const event of events || []) {
    lastSeq = Math.max(lastSeq, Number(event.seq) || 0)
    if (event.type === 'status' || event.type === 'subscribed' || event.type === 'done') continue
    messages = applyEvent(messages, event)
  }
  return { messages, lastSeq }
}

function formatDate(ms) {
  if (!ms) return ''
  try {
    return new Date(ms).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  } catch (error) {
    return ''
  }
}

const WRITE_TOOL = /(append|insert|replace|format|delete|batch|style|rules|create|clear)/i

function UserBubble({ message }) {
  return (
    <div className="msg user">
      <div className="bubble">
        {message.images && message.images.length > 0 && (
          <div className="msg-images">
            {message.images.map((name) => (
              <a key={name} href={uploadUrl(name)} target="_blank" rel="noreferrer">
                <img src={uploadUrl(name)} alt={name} />
              </a>
            ))}
          </div>
        )}
        {message.text && <div className="user-text">{message.text}</div>}
      </div>
    </div>
  )
}

function AssistantBubble({ message }) {
  return (
    <div className="msg assistant">
      <div className="assistant-mark">✦</div>
      <div className={`bubble markdown ${message.streaming ? 'streaming' : ''}`}>
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.text || ''}</ReactMarkdown>
        {message.streaming && <span className="cursor" />}
      </div>
    </div>
  )
}

function PermissionCard({ message, onDecision }) {
  return (
    <div className="permission-card">
      <div className="permission-head">
        <b>{message.title || `Claude wants to use ${message.tool}`}</b>
        <span className="chip mono">{message.tool}</span>
      </div>
      {message.input && <pre className="tool-pre">{JSON.stringify(message.input, null, 2)}</pre>}
      {message.status === 'pending' || message.status === 'resolving' ? (
        <div className="row">
          <button
            className="btn primary small"
            onClick={() => onDecision(message.requestId, true, false)}
            disabled={message.status === 'resolving'}
          >
            Allow
          </button>
          <button
            className="btn ghost small"
            onClick={() => onDecision(message.requestId, true, true)}
            disabled={message.status === 'resolving'}
          >
            Always allow
          </button>
          <button
            className="btn danger small"
            onClick={() => onDecision(message.requestId, false, false)}
            disabled={message.status === 'resolving'}
          >
            Deny
          </button>
          {message.status === 'resolving' && <span className="muted small">Waiting…</span>}
        </div>
      ) : (
        <div className={`small ${message.allow ? 'ok-text' : 'danger-text'}`}>
          {message.allow ? 'Allowed' : 'Denied'}
        </div>
      )}
    </div>
  )
}

function ResultLine({ message }) {
  const bits = ['done']
  if (message.cost_usd !== null && message.cost_usd !== undefined) bits.push(`$${Number(message.cost_usd).toFixed(4)}`)
  if (message.terminal_reason) bits.push(message.terminal_reason)
  if (message.is_error) bits.push('error')
  if (Array.isArray(message.errors) && message.errors.length) bits.push(message.errors.join('; '))
  return <div className={`result-line ${message.is_error ? 'danger-text' : ''}`}>{bits.join(' · ')}</div>
}

function MessageView({ message, onDecision }) {
  if (message.role === 'user') return <UserBubble message={message} />
  if (message.role === 'assistant') return <AssistantBubble message={message} />
  if (message.role === 'tool') return <ToolCard message={message} />
  if (message.role === 'permission') return <PermissionCard message={message} onDecision={onDecision} />
  if (message.role === 'result') return <ResultLine message={message} />
  if (message.role === 'error') return <div className="msg error">{message.text}</div>
  return null
}

export default function ChatPane({ doc, settings, onSaved, onDocChanged, onOpenWorkspace, onError }) {
  const [config, setConfig] = useState(null)
  const [sessions, setSessions] = useState([])
  const [sessionId, setSessionId] = useState('')
  const [messages, setMessages] = useState([])
  const [status, setStatus] = useState('idle')
  const [connected, setConnected] = useState(false)
  const [input, setInput] = useState('')
  const [attachments, setAttachments] = useState([])
  const [uploading, setUploading] = useState(false)
  const [model, setModel] = useState(settings?.ui?.chat_model || '')
  const [mode, setMode] = useState(settings?.ui?.permission_mode || 'acceptEdits')
  const [notice, setNotice] = useState('')
  const [booting, setBooting] = useState(false)

  const wsRef = useRef(null)
  const listRef = useRef(null)
  const fileInputRef = useRef(null)
  const lastSeqRef = useRef(0)
  const messagesRef = useRef([])
  const nearBottom = useRef(true)
  const settingsRef = useRef(settings)
  const onDocChangedRef = useRef(onDocChanged)
  const onErrorRef = useRef(onError)

  settingsRef.current = settings
  onDocChangedRef.current = onDocChanged
  onErrorRef.current = onError

  useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  useEffect(() => {
    setModel(settings?.ui?.chat_model || '')
    setMode(settings?.ui?.permission_mode || 'acceptEdits')
  }, [settings])

  const saveSettings = useCallback(
    (ui) => {
      api('/api/settings', { method: 'PUT', body: { ui } })
        .then((updated) => onSaved?.(updated))
        .catch(() => {})
    },
    [onSaved],
  )

  const refreshSessions = useCallback(
    async (selectId = '') => {
      if (!doc?.id) return
      try {
        const data = await api(`/api/chat/sessions?doc_id=${encodeURIComponent(doc.id)}`)
        setSessions(data.sessions || [])
        if (selectId) setSessionId(selectId)
      } catch (error) {
        /* keep the current list */
      }
    },
    [doc?.id],
  )

  // Boot chat for the selected document.
  useEffect(() => {
    if (!doc?.id) {
      setSessions([])
      setSessionId('')
      setMessages([])
      return undefined
    }
    let alive = true
    setBooting(true)
    setSessionId('')
    setMessages([])
    lastSeqRef.current = 0
    ;(async () => {
      try {
        const cfg = await api('/api/chat/config')
        if (!alive) return
        setConfig(cfg)
        const data = await api(`/api/chat/sessions?doc_id=${encodeURIComponent(doc.id)}`)
        let items = data.sessions || []
        let chosen = ''
        const preferred = settingsRef.current?.ui?.last_session_id
        if (preferred && items.some((item) => item.session_id === preferred)) chosen = preferred
        else if (items.length) chosen = items[0].session_id
        if (!chosen) {
          const created = await api('/api/chat/sessions', {
            method: 'POST',
            body: { doc_id: doc.id, title: '' },
          })
          items = [{ ...created.session, title: 'New session' }, ...items]
          chosen = created.session.session_id
        }
        if (!alive) return
        setSessions(items)
        setSessionId(chosen)
      } catch (error) {
        if (alive) onErrorRef.current?.(error.message)
      } finally {
        if (alive) setBooting(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [doc?.id])

  const handleEvent = useCallback((event) => {
    if (event.seq && event.seq <= lastSeqRef.current) return
    if (event.seq) lastSeqRef.current = event.seq
    if (event.type === 'subscribed') {
      setConnected(true)
      return
    }
    if (event.type === 'status') {
      setStatus(event.status || 'idle')
      return
    }
    if (event.type === 'tool_result') {
      const tool = messagesRef.current.find((item) => item.role === 'tool' && item.id === event.tool_use_id)
      if (tool && String(tool.name || '').includes('gdocs_') && WRITE_TOOL.test(String(tool.name))) {
        onDocChangedRef.current?.()
      }
    }
    if (event.type === 'result' || event.type === 'done') {
      setStatus('idle')
      if (event.type === 'result') refreshSessions()
    }
    if (event.type === 'done') {
      setMessages((prev) => prev.map((item) => (item.streaming ? { ...item, streaming: false } : item)))
      return
    }
    setMessages((prev) => applyEvent(prev, event))
  }, [refreshSessions])

  // Connect the WebSocket and load the transcript.
  useEffect(() => {
    if (!doc?.id || !sessionId) return undefined
    let alive = true
    let retry = null
    let socket = null

    const connect = () => {
      if (!alive) return
      socket = new WebSocket(chatUrl({ docId: doc.id, sessionId, lastSeq: lastSeqRef.current }))
      wsRef.current = socket
      socket.onopen = () => {
        setConnected(true)
        setNotice('')
      }
      socket.onmessage = (event) => {
        try {
          handleEvent(JSON.parse(event.data))
        } catch (error) {
          /* ignore malformed frame */
        }
      }
      socket.onclose = () => {
        setConnected(false)
        if (alive) retry = setTimeout(connect, 2000)
      }
      socket.onerror = () => setNotice('Chat connection failed; retrying…')
    }

    ;(async () => {
      try {
        const history = await api(
          `/api/chat/sessions/${encodeURIComponent(sessionId)}/messages?doc_id=${encodeURIComponent(doc.id)}`,
        )
        if (!alive) return
        const folded = foldEvents(history.messages || [])
        setMessages(folded.messages)
        messagesRef.current = folded.messages
        lastSeqRef.current = folded.lastSeq
      } catch (error) {
        /* start with an empty transcript */
      }
      connect()
    })()

    return () => {
      alive = false
      clearTimeout(retry)
      const active = wsRef.current
      wsRef.current = null
      if (active) active.close()
    }
  }, [doc?.id, sessionId, handleEvent])

  useEffect(() => {
    if (!sessionId) return
    saveSettings({ last_session_id: sessionId })
  }, [sessionId, saveSettings])

  useEffect(() => {
    const element = listRef.current
    if (!element || !nearBottom.current) return
    element.scrollTop = element.scrollHeight
  }, [messages, status])

  function onScroll() {
    const element = listRef.current
    if (!element) return
    nearBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 90
  }

  const attachFiles = useCallback(
    async (files) => {
      const images = Array.from(files || []).filter((file) => String(file.type || '').startsWith('image/'))
      if (!images.length) return
      if (attachments.length + images.length > 5) {
        setNotice('Up to 5 images per message.')
        return
      }
      setUploading(true)
      try {
        const uploaded = await Promise.all(images.map((file) => uploadImage(file)))
        setAttachments((prev) => [...prev, ...uploaded])
        setNotice('')
      } catch (error) {
        onErrorRef.current?.(error.message)
      } finally {
        setUploading(false)
      }
    },
    [attachments.length],
  )

  function send() {
    const text = input.trim()
    if (!text && attachments.length === 0) return
    const socket = wsRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setNotice('Chat is reconnecting; try again in a moment.')
      return
    }
    socket.send(
      JSON.stringify({
        type: 'send',
        text,
        images: attachments.map((item) => item.id),
      }),
    )
    setInput('')
    setAttachments([])
    setStatus('running')
    nearBottom.current = true
  }

  function interrupt() {
    const socket = wsRef.current
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'interrupt' }))
  }

  function decide(requestId, allow, always = false) {
    const socket = wsRef.current
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'permission', request_id: requestId, allow, always }))
    }
    setMessages((prev) =>
      prev.map((item) => (item.requestId === requestId ? { ...item, status: 'resolving' } : item)),
    )
  }

  async function newSession() {
    if (!doc?.id) return
    try {
      const created = await api('/api/chat/sessions', { method: 'POST', body: { doc_id: doc.id, title: '' } })
      setSessions((prev) => [{ ...created.session, title: 'New session' }, ...prev])
      setSessionId(created.session.session_id)
      setMessages([])
      lastSeqRef.current = 0
    } catch (error) {
      onErrorRef.current?.(error.message)
    }
  }

  async function renameSession() {
    if (!doc?.id || !sessionId) return
    const current = sessions.find((item) => item.session_id === sessionId)
    const title = window.prompt('Session name', current?.title || '')
    if (!title) return
    try {
      await api(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, {
        method: 'PATCH',
        body: { doc_id: doc.id, title },
      })
      await refreshSessions()
    } catch (error) {
      onErrorRef.current?.(error.message)
    }
  }

  function changeMode(next) {
    setMode(next)
    const socket = wsRef.current
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'set_mode', mode: next }))
    saveSettings({ permission_mode: next })
  }

  function commitModel() {
    const socket = wsRef.current
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'set_model', model }))
    saveSettings({ chat_model: model })
  }

  const currentSession = sessions.find((item) => item.session_id === sessionId)
  const sdkMissing = config && config.sdk_available === false

  if (!doc) {
    return (
      <section className="chat-pane">
        <div className="empty-pane">
          <div className="empty-logo">✦</div>
          <h2>No document selected</h2>
          <p>Pick a Google Doc to start a Claude Code session with the docs tools and the document rules.</p>
        </div>
      </section>
    )
  }

  return (
    <section className="chat-pane">
      <div className="pane-bar chat-bar">
        <div className="pane-title">
          <span className="pane-label">Claude Code</span>
          <span className={`chip status-${status}`}>{status}</span>
          <span className={`chip ${connected ? 'ok' : 'warn'}`}>{connected ? 'live' : 'reconnecting'}</span>
          {currentSession?.title && <span className="pane-doc muted">{currentSession.title}</span>}
        </div>
        <div className="pane-actions chat-actions">
          <select
            className="input compact session-select"
            value={sessionId}
            onChange={(event) => setSessionId(event.target.value)}
            title="Session"
          >
            {sessions.map((item) => (
              <option key={item.session_id} value={item.session_id}>
                {(item.title || 'Session').slice(0, 48)}
                {item.last_modified ? ` · ${formatDate(item.last_modified)}` : ''}
              </option>
            ))}
          </select>
          <button className="btn ghost small" onClick={newSession} title="New session">
            + New
          </button>
          <button className="btn ghost small" onClick={renameSession} title="Rename session">
            Rename
          </button>
          <select className="input compact" value={mode} onChange={(event) => changeMode(event.target.value)} title="Permission mode">
            <option value="acceptEdits">accept edits</option>
            <option value="default">ask</option>
            <option value="plan">plan</option>
            <option value="dontAsk">deny unknown</option>
            <option value="bypassPermissions">bypass</option>
          </select>
          <input
            className="input compact model-input"
            value={model}
            placeholder="model"
            onChange={(event) => setModel(event.target.value)}
            onBlur={commitModel}
            onKeyDown={(event) => event.key === 'Enter' && commitModel()}
            title="Model alias (sonnet, opus, haiku) or full id"
          />
          <button className="btn ghost small" onClick={() => onOpenWorkspace?.('rules')}>
            Rules
          </button>
          <button className="btn ghost small" onClick={() => onOpenWorkspace?.('audit')}>
            Audit
          </button>
        </div>
      </div>

      {notice && <div className="terminal-notice">{notice}</div>}
      {sdkMissing && (
        <div className="banner warn">
          Claude chat needs <code>claude-agent-sdk</code>. Run <code>pip install -r requirements.txt</code> and restart
          the tool. The terminal tab still works.
        </div>
      )}

      <div className="chat-messages" ref={listRef} onScroll={onScroll}>
        {booting && <div className="chat-empty">Opening workspace…</div>}
        {!booting && messages.length === 0 && (
          <div className="chat-empty">
            <div className="empty-logo">✦</div>
            <h3>Start with the document rules</h3>
            <p>
              Ask Claude to set up the format, or press <b>Rules</b> to fill the font/size/template form. Then ask it to
              edit the document while you watch the Rendered pane.
            </p>
          </div>
        )}
        {messages.map((message) => (
          <MessageView key={message.key || message.seq} message={message} onDecision={decide} />
        ))}
        {status === 'running' && <div className="chat-typing">Claude is working…</div>}
      </div>

      <div
        className="composer"
        onDrop={(event) => {
          event.preventDefault()
          attachFiles(event.dataTransfer?.files)
        }}
        onDragOver={(event) => event.preventDefault()}
      >
        {attachments.length > 0 && (
          <div className="attachments">
            {attachments.map((item) => (
              <div className="attach-chip" key={item.id}>
                <img src={item.url} alt={item.name} />
                <button
                  onClick={() => setAttachments((prev) => prev.filter((entry) => entry.id !== item.id))}
                  title="Remove"
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        )}
        <textarea
          className="composer-input"
          rows={3}
          value={input}
          placeholder="Ask Claude to edit this document… paste or drop images too"
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              send()
            }
          }}
          onPaste={(event) => {
            const files = event.clipboardData?.files
            if (files && Array.from(files).some((file) => String(file.type || '').startsWith('image/'))) {
              event.preventDefault()
              attachFiles(files)
            }
          }}
        />
        <div className="composer-bar">
          <button className="btn ghost small" onClick={() => fileInputRef.current?.click()} disabled={uploading}>
            {uploading ? 'Uploading…' : 'Attach'}
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            hidden
            onChange={(event) => {
              attachFiles(event.target.files)
              event.target.value = ''
            }}
          />
          <span className="muted small">Enter to send · Shift+Enter for a new line</span>
          {status === 'running' ? (
            <button className="btn danger" onClick={interrupt}>
              Stop
            </button>
          ) : (
            <button className="btn primary" onClick={send} disabled={!connected || sdkMissing || uploading}>
              Send
            </button>
          )}
        </div>
      </div>
    </section>
  )
}
