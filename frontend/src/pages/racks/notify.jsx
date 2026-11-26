/** Tiny toast channel for the rack view: notify('text') anywhere, <Toasts/> shows them. */
import React, { useEffect, useState } from 'react'

const listeners = new Set()
let seq = 0

export function notify(text, kind = 'error') {
  const msg = { id: ++seq, text, kind }
  listeners.forEach(fn => fn(msg))
}

export function Toasts() {
  const [items, setItems] = useState([])
  useEffect(() => {
    const fn = msg => {
      setItems(xs => [...xs, msg])
      setTimeout(() => setItems(xs => xs.filter(x => x.id !== msg.id)), 4000)
    }
    listeners.add(fn)
    return () => listeners.delete(fn)
  }, [])
  return (
    <div style={{ position: 'fixed', bottom: 20, right: 20, zIndex: 1000, display: 'flex', flexDirection: 'column', gap: 8 }}>
      {items.map(m => (
        <div key={m.id} className="card" style={{
          margin: 0, padding: '10px 14px', fontSize: 13, maxWidth: 360,
          borderColor: m.kind === 'error' ? 'var(--red)' : m.kind === 'ok' ? 'var(--green)' : 'var(--border)',
        }}>{m.text}</div>
      ))}
    </div>
  )
}
