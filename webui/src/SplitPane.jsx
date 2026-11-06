import { useEffect, useRef, useState } from 'react'

export default function SplitPane({ left, right, ratio, min = 0.2, max = 0.85, onRatio, onCommit }) {
  const containerRef = useRef(null)
  const dragging = useRef(false)
  const liveRef = useRef(ratio)
  const [live, setLive] = useState(ratio)

  useEffect(() => {
    liveRef.current = ratio
    setLive(ratio)
  }, [ratio])

  useEffect(() => {
    const move = (event) => {
      if (!dragging.current || !containerRef.current) return
      const rect = containerRef.current.getBoundingClientRect()
      const next = Math.min(max, Math.max(min, (event.clientX - rect.left) / rect.width))
      liveRef.current = next
      setLive(next)
    }
    const up = () => {
      if (!dragging.current) return
      dragging.current = false
      document.body.classList.remove('dragging')
      onRatio?.(liveRef.current)
      onCommit?.(liveRef.current)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    return () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
    }
  }, [min, max, onRatio, onCommit])

  const start = (event) => {
    dragging.current = true
    document.body.classList.add('dragging')
    event.preventDefault()
  }

  return (
    <div className="split" ref={containerRef}>
      <div className="split-pane split-left" style={{ flexBasis: `${live * 100}%` }}>
        {left}
      </div>
      <div className="split-divider" onPointerDown={start} role="separator" aria-orientation="vertical">
        <span />
      </div>
      <div className="split-pane split-right">{right}</div>
    </div>
  )
}
