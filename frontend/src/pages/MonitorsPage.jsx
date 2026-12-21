import React, { useEffect, useState, useCallback } from 'react'
import { useApi } from '../auth'

/**
 * Link to the public status page, plus its full address so it can be pasted anywhere.
 * The address is whatever this browser used to reach BaumLab: http://server:3100/status on
 * the UI port, or the proxy's domain when it is reached through NPM.
 */
function PublicStatusLink() {
  const url = `${window.location.origin}/status`
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(url)   // needs https or localhost; the address is selectable otherwise
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch { /* not allowed here — the address is still shown to select and copy */ }
  }
  return (
    <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, minWidth: 0 }}>
      <a href="/status" target="_blank" rel="noreferrer"
        title="Public page, no sign-in needed. Lists the monitors marked “On status page”, without their hosts or errors.">
        Open public status page ↗
      </a>
      <code style={{ color: 'var(--text-muted)', fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{url}</code>
      <button className="secondary" style={{ fontSize: 11, padding: '1px 8px', flexShrink: 0 }} onClick={copy}>
        {copied ? 'Copied' : 'Copy link'}
      </button>
    </span>
  )
}

const API = '/api'
const PROTOCOLS = ['icmp', 'tcp', 'http', 'https']
const REFRESH_MS = 30_000

const blank = { name: '', host: '', port: null, protocol: 'icmp', interval_seconds: 60, enabled: true,
                public: true, external_port: null }

const OVERALL_CFG = {
  operational: { bg: 'rgba(35,134,54,0.15)',  border: '#238636', dot: '#3fb950', text: '#3fb950', label: 'All Systems Operational' },
  degraded:    { bg: 'rgba(210,153,34,0.15)', border: '#d29922', dot: '#e3b341', text: '#e3b341', label: 'Partial Outage'           },
  outage:      { bg: 'rgba(218,54,51,0.15)',  border: '#da3633', dot: '#f85149', text: '#f85149', label: 'Major Outage'             },
  unknown:     { bg: 'transparent',           border: '#30363d', dot: '#8b949e', text: '#8b949e', label: 'No Data'                  },
}

function ago(isoString) {
  if (!isoString) return '—'
  const secs = Math.floor((Date.now() - new Date(isoString + 'Z').getTime()) / 1000)
  if (secs < 60)  return `${secs}s ago`
  const mins = Math.floor(secs / 60)
  if (mins < 60)  return `${mins}m ago`
  return `${Math.floor(mins / 60)}h ago`
}

export default function MonitorsPage() {
  const api = useApi()
  const [targets, setTargets]     = useState([])
  const [statusMap, setStatusMap] = useState({})   // id → latest result from /api/monitors/latest
  const [overall, setOverall]     = useState('unknown')
  const [upCount, setUpCount]     = useState(0)
  const [totalCount, setTotalCount] = useState(0)
  const [form, setForm]           = useState(blank)
  const [showForm, setShowForm]   = useState(false)
  const [editId, setEditId]       = useState(null)

  const loadStatus = useCallback(async () => {
    try {
      const lr = await api(`${API}/monitors/latest`)
      if (!lr.ok) return
      const rows = await lr.json()
      const map  = {}
      for (const m of rows) map[m.id] = m
      setStatusMap(map)
      // Counted here, not from the public status page, so monitors hidden from it still count
      const active = rows.filter(m => m.enabled)
      const up = active.filter(m => m.is_up === true).length
      const down = active.filter(m => m.is_up === false).length
      setOverall(!active.length || up + down === 0 ? 'unknown'
        : down === 0 ? 'operational' : down === active.length ? 'outage' : 'degraded')
      setUpCount(up)
      setTotalCount(active.length)
    } catch { /* ignore — status is cosmetic */ }
  }, [api])

  async function loadTargets() {
    const r = await api(`${API}/monitors/`)
    setTargets(await r.json())
  }

  async function load() {
    await Promise.all([loadTargets(), loadStatus()])
  }

  useEffect(() => {
    load()
    const interval = setInterval(loadStatus, REFRESH_MS)
    return () => clearInterval(interval)
  }, [])

  function openAdd() {
    setEditId(null)
    setForm(blank)
    setShowForm(true)
  }

  function openEdit(t) {
    setEditId(t.id)
    setForm({ name: t.name, host: t.host, port: t.port, protocol: t.protocol,
              interval_seconds: t.interval_seconds, enabled: t.enabled,
              public: t.public ?? true, external_port: t.external_port })
    setShowForm(true)
  }

  function cancelForm() {
    setShowForm(false)
    setEditId(null)
    setForm(blank)
  }

  async function submit(e) {
    e.preventDefault()
    const body = { ...form, port: form.port ? +form.port : null,
                   external_port: form.external_port ? +form.external_port : null }
    const r = await api(editId != null ? `${API}/monitors/${editId}` : `${API}/monitors/`, {
      method: editId != null ? 'PATCH' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    if (!r.ok) {
      // Keep the form open with what was typed, and say what the API rejected
      const d = await r.json().catch(() => ({}))
      const msg = Array.isArray(d.detail)
        ? d.detail.map(x => `${x.loc?.at(-1) ?? ''}: ${(x.msg || '').replace(/^Value error, /, '')}`).join('\n')
        : d.detail || `HTTP ${r.status}`
      alert(`Couldn't save the monitor:\n${msg}`)
      return
    }
    cancelForm()
    await load()
  }

  async function remove(id) {
    if (!confirm('Delete this monitor?')) return
    await api(`${API}/monitors/${id}`, { method: 'DELETE' })
    await load()
  }

  const cfg = OVERALL_CFG[overall]

  return (
    <div>
      <h1>Monitors</h1>

      {/* ── Overall status banner ──────────────────────────────── */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 12,
        padding: '12px 16px', marginBottom: 20,
        background: cfg.bg, border: `1px solid ${cfg.border}`, borderRadius: 8,
      }}>
        <div style={{
          width: 11, height: 11, borderRadius: '50%', flexShrink: 0,
          background: cfg.dot,
          boxShadow: overall !== 'unknown' ? `0 0 7px ${cfg.dot}` : 'none',
        }} />
        <span style={{ fontWeight: 600, color: cfg.text }}>{cfg.label}</span>
        {totalCount > 0 && (
          <span style={{ marginLeft: 'auto', fontSize: 13, color: 'var(--text-muted)' }}>
            {upCount} / {totalCount} up
          </span>
        )}
      </div>

      {/* ── Toolbar ────────────────────────────────────────────── */}
      <div className="toolbar">
        <button onClick={showForm && editId == null ? cancelForm : openAdd}>
          {showForm && editId == null ? 'Cancel' : '+ Add Monitor'}
        </button>
        <button className="secondary" onClick={load}>Refresh</button>
        <PublicStatusLink />
      </div>

      {/* ── Add / Edit form ────────────────────────────────────── */}
      {showForm && (
        <form className="card" onSubmit={submit}
          style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Name</div>
            <input required value={form.name} onChange={e => setForm(x => ({ ...x, name: e.target.value }))} />
          </label>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Host / IP</div>
            <input required value={form.host} onChange={e => setForm(x => ({ ...x, host: e.target.value }))} />
          </label>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Protocol</div>
            <select value={form.protocol} onChange={e => setForm(x => ({ ...x, protocol: e.target.value }))}>
              {PROTOCOLS.map(p => <option key={p}>{p}</option>)}
            </select>
          </label>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Port</div>
            <input type="number" value={form.port ?? ''} style={{ width: 70 }}
              onChange={e => setForm(x => ({ ...x, port: e.target.value || null }))} />
          </label>
          <label title="The port it is reached on from outside (router port forward / reverse proxy). Shown on the status page; never checked.">
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>External port</div>
            <input type="number" min={1} max={65535} value={form.external_port ?? ''} style={{ width: 80 }}
              onChange={e => setForm(x => ({ ...x, external_port: e.target.value || null }))} />
          </label>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Status page</div>
            <select value={form.public ? 'true' : 'false'}
              onChange={e => setForm(x => ({ ...x, public: e.target.value === 'true' }))}>
              <option value="true">Listed</option>
              <option value="false">Hidden</option>
            </select>
          </label>
          <label>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>Interval (s)</div>
            <input type="number" value={form.interval_seconds} style={{ width: 80 }}
              onChange={e => setForm(x => ({ ...x, interval_seconds: +e.target.value }))} />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>Enabled</div>
            <select value={form.enabled ? 'true' : 'false'}
              onChange={e => setForm(x => ({ ...x, enabled: e.target.value === 'true' }))}>
              <option value="true">Active</option>
              <option value="false">Paused</option>
            </select>
          </label>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="submit">{editId != null ? 'Save' : 'Add'}</button>
            <button type="button" className="secondary" onClick={cancelForm}>Cancel</button>
          </div>
        </form>
      )}

      {/* ── Monitor table ──────────────────────────────────────── */}
      <table>
        <thead>
          <tr>
            <th>Status</th>
            <th>Name</th>
            <th>Host</th>
            <th>Protocol</th>
            <th>Port</th>
            <th title="Port reached from outside, as shown on the status page">External</th>
            <th>Interval</th>
            <th>Latency</th>
            <th>Last Check</th>
            <th>Enabled</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {targets.map(t => {
            const s       = statusMap[t.id]
            const isUp    = s?.is_up === true
            const isDown  = s?.is_up === false
            const dot     = isUp ? '#3fb950' : isDown ? '#f85149' : '#8b949e'
            const latency = s?.latency_ms != null ? `${Math.round(s.latency_ms)} ms` : '—'

            return (
              <tr key={t.id} style={editId === t.id ? { background: 'var(--bg2)' } : {}}>
                <td>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                    <div style={{
                      width: 9, height: 9, borderRadius: '50%', flexShrink: 0,
                      background: dot,
                      boxShadow: isDown ? `0 0 5px ${dot}` : 'none',
                    }} />
                    <span style={{ fontSize: 12, color: dot }}>
                      {isUp ? 'Up' : isDown ? 'Down' : '—'}
                    </span>
                  </div>
                </td>
                <td>
                  {t.name}
                  {s?.error && (
                    <div style={{ fontSize: 11, color: isDown ? 'var(--red)' : 'var(--yellow)', marginTop: 2 }}>{s.error}</div>
                  )}
                </td>
                <td style={{ fontFamily: 'monospace' }}>{t.host}</td>
                <td><span className="badge badge-gray">{t.protocol}</span></td>
                <td>{t.port ?? '—'}</td>
                <td>{t.external_port ?? '—'}</td>
                <td>{t.interval_seconds}s</td>
                <td style={{ fontFamily: 'monospace', color: 'var(--text-muted)' }}>{latency}</td>
                <td style={{ color: 'var(--text-muted)', fontSize: 13 }}>{ago(s?.checked_at)}</td>
                <td>
                  <span className={`badge badge-${t.enabled ? 'green' : 'gray'}`}>
                    {t.enabled ? 'active' : 'paused'}
                  </span>
                  {t.public === false && (
                    <span className="badge badge-gray" style={{ marginLeft: 4 }} title="Not listed on the public status page">hidden</span>
                  )}
                </td>
                <td style={{ display: 'flex', gap: 6 }}>
                  <button className="secondary" onClick={() => openEdit(t)}>✎ Edit</button>
                  <button className="secondary" style={{ color: 'var(--red)' }} onClick={() => remove(t.id)}>✕</button>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
