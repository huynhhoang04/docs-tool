import { useCallback, useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { api, terminalUrl } from './api'

export default function TerminalPane({ settings, doc, onSaved, onError }) {
  const hostRef = useRef(null)
  const termRef = useRef(null)
  const fitRef = useRef(null)
  const wsRef = useRef(null)
  const statusRef = useRef('idle')

  const [status, setStatus] = useState('idle')
  const [command, setCommand] = useState('claude')
  const [cwd, setCwd] = useState('')
  const [autoApprove, setAutoApprove] = useState(false)
  const [notice, setNotice] = useState('')

  const updateStatus = useCallback((next) => {
    statusRef.current = next
    setStatus(next)
  }, [])

  const send = useCallback((payload) => {
    const socket = wsRef.current
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(payload))
    }
  }, [])

  useEffect(() => {
    if (!settings) return
    setCommand(settings.ui?.terminal_command || 'claude')
    setCwd(settings.ui?.terminal_cwd || '')
    setAutoApprove(Boolean(settings.ui?.auto_approve_docs))
  }, [settings])

  useEffect(() => {
    if (!hostRef.current) return undefined
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 12.5,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace',
      scrollback: 8000,
      convertEol: true,
      theme: {
        background: '#0c0c0e',
        foreground: '#e4e4e7',
        cursor: '#38bdf8',
        selectionBackground: 'rgba(56,189,248,0.28)',
        black: '#18181b',
        brightBlack: '#52525b',
      },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(hostRef.current)
    termRef.current = term
    fitRef.current = fit
    try {
      fit.fit()
    } catch (error) {
      /* container not measurable yet */
    }

    const dataDisposable = term.onData((data) => send({ type: 'input', data }))
    const resizeDisposable = term.onResize(({ cols, rows }) => send({ type: 'resize', cols, rows }))

    const observer = new ResizeObserver(() => {
      try {
        fit.fit()
      } catch (error) {
        /* ignore */
      }
    })
    observer.observe(hostRef.current)

    return () => {
      observer.disconnect()
      dataDisposable.dispose()
      resizeDisposable.dispose()
      term.dispose()
      termRef.current = null
      if (wsRef.current) {
        try {
          wsRef.current.close()
        } catch (error) {
          /* ignore */
        }
        wsRef.current = null
      }
    }
  }, [send])

  const connect = useCallback(
    (restart = false) => {
      const socket = wsRef.current
      if (socket && socket.readyState === WebSocket.OPEN) {
        send({ type: 'restart', command, cwd, autoApprove })
        return
      }
      if (socket && socket.readyState === WebSocket.CONNECTING) return

      updateStatus('connecting')
      setNotice('')
      const term = termRef.current
      const next = new WebSocket(terminalUrl('main'))
      wsRef.current = next
      const cols = term ? term.cols : 120
      const rows = term ? term.rows : 32

      next.onopen = () => {
        next.send(JSON.stringify({ type: 'init', command, cwd, autoApprove, cols, rows, restart }))
      }
      next.onmessage = (event) => {
        let message
        try {
          message = JSON.parse(event.data)
        } catch (error) {
          return
        }
        if (message.type === 'output' && termRef.current) {
          termRef.current.write(message.data)
        } else if (message.type === 'started') {
          setNotice(message.message || '')
          updateStatus('running')
        } else if (message.type === 'status') {
          updateStatus(message.state === 'running' ? 'running' : 'stopped')
        } else if (message.type === 'error') {
          setNotice(message.message || 'Terminal error')
          updateStatus('error')
        } else if (message.type === 'exit') {
          updateStatus('stopped')
          termRef.current?.writeln(`\r\n\x1b[90m[process exited with code ${message.code}]\x1b[0m`)
        }
      }
      next.onclose = () => {
        if (statusRef.current !== 'stopped') updateStatus('stopped')
        wsRef.current = null
      }
      next.onerror = () => {
        setNotice('Could not reach the terminal WebSocket.')
        updateStatus('error')
      }
    },
    [command, cwd, autoApprove, send, updateStatus],
  )

  async function start() {
    setNotice('')
    try {
      const saved = await api('/api/settings', {
        method: 'PUT',
        body: { ui: { terminal_command: command, terminal_cwd: cwd, auto_approve_docs: autoApprove } },
      })
      onSaved?.(saved)
    } catch (error) {
      onError?.(error.message)
    }
    connect()
  }

  function stop() {
    send({ type: 'stop' })
    updateStatus('stopped')
  }

  return (
    <section className="terminal-pane">
      <div className="pane-bar">
        <div className="pane-title">
          <span className="pane-label">Claude Code</span>
          <span className={`chip status-${status}`}>{status}</span>
          {doc && <span className="pane-doc muted mono">{doc.title}</span>}
        </div>
        <div className="pane-actions terminal-actions">
          <select className="input compact" value={command} onChange={(event) => setCommand(event.target.value)}>
            <option value="claude">claude</option>
            <option value="bash">bash</option>
          </select>
          <input
            className="input compact cwd-input"
            value={cwd}
            placeholder="working dir (default: tool dir)"
            onChange={(event) => setCwd(event.target.value)}
          />
          <label className="check" title="Pass --allowedTools mcp__google-docs__*">
            <input
              type="checkbox"
              checked={autoApprove}
              onChange={(event) => setAutoApprove(event.target.checked)}
            />
            auto-approve
          </label>
          <button className="btn primary" onClick={start}>
            {status === 'running' ? 'Restart' : 'Start'}
          </button>
          <button className="btn ghost" onClick={stop} disabled={status !== 'running'}>
            Stop
          </button>
        </div>
      </div>
      {notice && <div className="terminal-notice">{notice}</div>}
      <div className="terminal-host" ref={hostRef} />
    </section>
  )
}
