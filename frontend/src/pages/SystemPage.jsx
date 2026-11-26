import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useApi, useAuth } from '../auth'

const API = '/api/system'
const REFRESH_MS = 60_000
// Categorical slots 1–2 of the chart palette, stepped for the dark surface (validated: CVD ΔE 27.5)
const C1 = '#338ced'
const C2 = '#e76624'
const RANGES = [[1, '1 hour'], [24, '24 hours'], [168, '7 days']]

// ── Formatting ──────────────────────────────────────────────────────────────────

function bytes(n, digits = 1) {
  if (n == null || isNaN(n)) return '—'
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0, v = Math.abs(n)
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${n < 0 ? '-' : ''}${v.toFixed(i === 0 ? 0 : v >= 100 ? 0 : digits)} ${u[i]}`
}
const rate = n => (n == null ? '—' : `${bytes(n)}/s`)
const pct = (n, d = 1) => (n == null ? '—' : `${Number(n).toFixed(d)}%`)
function duration(s) {
  if (s == null) return '—'
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`
}
const when = iso => (iso ? new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).toLocaleString() : '—')

// ── Status (always icon + label, never colour alone) ────────────────────────────

const STATUS = {
  ok:       { color: 'var(--green)',  icon: '✓', label: 'OK' },
  warning:  { color: 'var(--yellow)', icon: '!', label: 'Watch' },
  critical: { color: 'var(--red)',    icon: '✕', label: 'Too tight' },
  unknown:  { color: 'var(--text-muted)', icon: '?', label: 'Not enough data' },
}

function Verdict({ title, level, value, detail }) {
  const s = STATUS[level] || STATUS.unknown
  return (
    <div className="card" style={{ margin: 0, borderLeft: `3px solid ${s.color}` }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
        <span style={{ fontSize: 12, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: 0.5 }}>{title}</span>
        <span style={{ fontSize: 12, fontWeight: 600, color: s.color, whiteSpace: 'nowrap' }}>
          <span aria-hidden="true">{s.icon}</span> {s.label}
        </span>
      </div>
      <div style={{ fontSize: 22, fontWeight: 600, margin: '6px 0 4px' }}>{value}</div>
      <div style={{ fontSize: 12, color: 'var(--text-muted)', lineHeight: 1.45 }}>{detail}</div>
    </div>
  )
}

function Bar({ value, max, warn = 0.75, crit = 0.9 }) {
  const f = max ? Math.min(1, value / max) : 0
  const color = f >= crit ? 'var(--red)' : f >= warn ? 'var(--yellow)' : 'var(--accent)'
  return (
    <div style={{ height: 6, background: 'var(--border)', borderRadius: 3, overflow: 'hidden', minWidth: 80 }}>
      <div style={{ width: `${f * 100}%`, height: '100%', background: color, borderRadius: 3 }} />
    </div>
  )
}

// ── Line chart: crosshair + one tooltip listing every series ────────────────────

function LineChart({ points, series, format, yMax, height = 170 }) {
  const wrap = useRef(null)
  const [width, setWidth] = useState(600)
  const [hover, setHover] = useState(null)
  useEffect(() => {
    if (!wrap.current) return
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(240, e.contentRect.width)))
    ro.observe(wrap.current)
    return () => ro.disconnect()
  }, [])

  const pad = { l: 64, r: 12, t: 10, b: 24 }
  const w = width - pad.l - pad.r, h = height - pad.t - pad.b
  const times = points.map(p => new Date(p.at + 'Z').getTime())
  const t0 = times[0], t1 = times[times.length - 1]
  const vals = points.flatMap(p => series.map(s => p[s.key])).filter(v => v != null)
  const top = yMax ?? niceMax(Math.max(0, ...vals))
  const x = t => pad.l + (t1 > t0 ? ((t - t0) / (t1 - t0)) * w : w / 2)
  const y = v => pad.t + h - (top ? (v / top) * h : 0)

  if (points.length < 2 || !vals.length) {
    return <div ref={wrap} style={{ height, display: 'grid', placeItems: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
      Not enough readings yet — one is taken every minute.
    </div>
  }

  const paths = series.map(s => {
    let d = '', pen = false
    points.forEach((p, i) => {
      if (p[s.key] == null) { pen = false; return }
      d += `${pen ? 'L' : 'M'}${x(times[i]).toFixed(1)},${y(p[s.key]).toFixed(1)}`
      pen = true
    })
    return d
  })
  const ticks = [0, 0.5, 1].map(f => top * f)
  const span = t1 - t0
  const fmtT = t => new Date(t).toLocaleString(undefined, span > 36 * 3600e3
    ? { weekday: 'short', hour: '2-digit' } : { hour: '2-digit', minute: '2-digit' })

  function onMove(e) {
    const r = e.currentTarget.getBoundingClientRect()
    const t = t0 + ((e.clientX - r.left - pad.l) / w) * (t1 - t0)
    let best = 0
    times.forEach((tt, i) => { if (Math.abs(tt - t) < Math.abs(times[best] - t)) best = i })
    setHover(best)
  }

  const hp = hover != null ? points[hover] : null
  const last = points[points.length - 1]
  return (
    <div ref={wrap} style={{ position: 'relative' }}>
      <svg width={width} height={height} onPointerMove={onMove} onPointerLeave={() => setHover(null)}
        role="img" aria-label={series.map(s => s.label).join(' and ')} style={{ display: 'block', touchAction: 'none' }}>
        {ticks.map(v => (
          <g key={v}>
            <line x1={pad.l} x2={pad.l + w} y1={y(v)} y2={y(v)} stroke="var(--border)" strokeWidth={1} />
            <text x={pad.l - 8} y={y(v)} textAnchor="end" dominantBaseline="central" fontSize={11} fill="var(--text-muted)">{format(v)}</text>
          </g>
        ))}
        {[t0, t0 + span / 2, t1].map((t, i) => (
          <text key={i} x={x(t)} y={height - 6} fontSize={11} fill="var(--text-muted)"
            textAnchor={i === 0 ? 'start' : i === 2 ? 'end' : 'middle'}>{fmtT(t)}</text>
        ))}
        {paths.map((d, i) => (
          <path key={series[i].key} d={d} fill="none" stroke={series[i].color} strokeWidth={2}
            strokeLinejoin="round" strokeLinecap="round" />
        ))}
        {hp && (
          <g>
            <line x1={x(times[hover])} x2={x(times[hover])} y1={pad.t} y2={pad.t + h} stroke="var(--text-muted)" strokeWidth={1} />
            {series.map(s => hp[s.key] != null && (
              <circle key={s.key} cx={x(times[hover])} cy={y(hp[s.key])} r={4} fill={s.color} stroke="var(--bg2)" strokeWidth={2} />
            ))}
          </g>
        )}
        {/* Hit area over the whole plot: the crosshair finds the time, not the line */}
        <rect x={pad.l} y={pad.t} width={w} height={h} fill="transparent" />
      </svg>
      {series.length > 1 && (
        <div style={{ display: 'flex', gap: 14, fontSize: 12, marginTop: 2, paddingLeft: pad.l }}>
          {series.map(s => (
            <span key={s.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <span style={{ width: 14, height: 2, background: s.color, display: 'inline-block' }} />
              {s.label} <span style={{ color: 'var(--text-muted)' }}>{format(last[s.key])} now</span>
            </span>
          ))}
        </div>
      )}
      {hp && (
        <div style={{ position: 'absolute', top: 4, left: Math.min(x(times[hover]) + 10, width - 190), pointerEvents: 'none',
          background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, padding: '6px 8px', fontSize: 12, minWidth: 160 }}>
          <div style={{ color: 'var(--text-muted)', marginBottom: 4 }}>{new Date(times[hover]).toLocaleString()}</div>
          {series.map(s => (
            <div key={s.key} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
              <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 4, background: s.color, marginRight: 6 }} />{s.label}</span>
              <b>{format(hp[s.key])}</b>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function niceMax(v) {
  if (!v) return 1
  const p = Math.pow(10, Math.floor(Math.log10(v)))
  return [1, 2, 2.5, 5, 10].map(m => m * p).find(m => m >= v * 1.05) || 10 * p
}

function ChartCard({ title, note, children }) {
  return (
    <div className="card" style={{ margin: 0 }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>{title}</div>
      {note && <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 6 }}>{note}</div>}
      {children}
    </div>
  )
}

// ── Headroom: can this machine carry it? ────────────────────────────────────────

function headroom(u, hist) {
  const out = []
  const mem = u?.host?.memory
  const cpus = u?.host?.cpus || u?.docker?.engine?.cpus
  const pk = hist?.peaks || {}
  const pts = hist?.points || []

  // Memory: worst moment in the window
  if (mem?.total) {
    const peak = pk.mem_used?.value ?? mem.used
    const f = peak / mem.total
    out.push({ title: 'Memory', level: f >= 0.9 ? 'critical' : f >= 0.75 ? 'warning' : 'ok', value: pct(100 * f, 0) + ' at peak',
      detail: `Peak ${bytes(peak)} of ${bytes(mem.total)} (${pk.mem_used ? when(pk.mem_used.at) : 'now'}). BaumLab itself: ${bytes(u.stack?.mem)} now` +
        (pk.stack_mem ? `, ${bytes(pk.stack_mem.value)} at most.` : '.') +
        (mem.swap_used > 256 * 2 ** 20 ? ` ${bytes(mem.swap_used)} in swap — the machine has been short of memory.` : '') })
  }
  // CPU: the average matters more than short bursts (scans and backups spike on purpose)
  const cpuVals = pts.map(p => p.cpu_pct).filter(v => v != null)
  if (cpuVals.length >= 5) {
    const avg = cpuVals.reduce((a, b) => a + b, 0) / cpuVals.length
    out.push({ title: 'CPU', level: avg >= 75 ? 'critical' : avg >= 50 ? 'warning' : 'ok', value: pct(avg, 0) + ' average',
      detail: `${cpus || '?'} cores. Busiest minute ${pct(pk.cpu_pct?.value, 0)}; BaumLab's busiest ${pct(pk.stack_cpu_pct?.value, 0)} of the machine. Short spikes during scans and backups are normal.` })
  } else out.push({ title: 'CPU', level: 'unknown', value: pct(u?.host?.cpu_pct, 0) + ' now', detail: 'An average needs a few minutes of readings.' })

  // Disk: free space, and how fast it is going
  const fs = u?.filesystems?.find(f => f.used_by.includes('BaumLab data'))
  if (fs?.total) {
    const free = fs.free / fs.total
    let days = null
    const d = pts.filter(p => p.disk_used != null)
    if (d.length >= 2) {
      const span = (new Date(d[d.length - 1].at) - new Date(d[0].at)) / 86400e3
      const grow = (d[d.length - 1].disk_used - d[0].disk_used) / span
      if (span >= 0.5 && grow > 0) days = fs.free / grow
    }
    const level = free < 0.1 || (days != null && days < 14) ? 'critical' : free < 0.2 || (days != null && days < 60) ? 'warning' : 'ok'
    out.push({ title: 'Disk (data folder)', level, value: `${bytes(fs.free)} free`,
      detail: `${pct(100 - 100 * free, 0)} of ${bytes(fs.total)} used.` +
        (days != null ? ` At this window's growth it fills in about ${days > 999 ? '1000+' : Math.round(days)} days.` : ' Not growing measurably in this window.') })
  }
  // Load: runnable work vs cores
  const load = u?.host?.load
  if (load?.length && cpus) {
    const f = load[2] / cpus
    out.push({ title: 'Load (15 min)', level: f >= 1.5 ? 'critical' : f >= 1 ? 'warning' : 'ok', value: `${load[2].toFixed(2)} / ${cpus} cores`,
      detail: 'Above the core count means work is queueing for the CPU (or for a slow disk).' })
  }
  return out
}

// ── Page ────────────────────────────────────────────────────────────────────────

export default function SystemPage() {
  const api = useApi()
  const { isAdmin } = useAuth()
  const [u, setU] = useState(null)
  const [hist, setHist] = useState(null)
  const [hours, setHours] = useState(24)
  const [store, setStore] = useState(null)
  const [ret, setRet] = useState(null)
  const [showAll, setShowAll] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  const get = useCallback(async (path, opts) => {
    const r = await api(`${API}${path}`, opts)
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`)
    return d
  }, [api])

  const loadUsage = useCallback(async (refresh = false) => {
    try { setU(await get(`/usage${refresh ? '?refresh=true' : ''}`)); setError('') } catch (e) { setError(e.message) }
  }, [get])
  const loadHist = useCallback(async () => {
    try { setHist(await get(`/usage/history?hours=${hours}`)) } catch (e) { setError(e.message) }
  }, [get, hours])
  const loadStorage = useCallback(async (refresh = false) => {
    setBusy('storage')
    try { setStore(await get(`/storage${refresh ? '?refresh=true' : ''}`)) } catch (e) { setError(e.message) }
    setBusy('')
  }, [get])

  useEffect(() => {
    if (!isAdmin) return
    loadUsage(); loadStorage()
    get('/retention').then(setRet).catch(() => {})
    const t = setInterval(() => loadUsage(), REFRESH_MS)
    return () => clearInterval(t)
  }, [isAdmin])
  useEffect(() => {
    if (!isAdmin) return
    loadHist()
    const t = setInterval(loadHist, REFRESH_MS)
    return () => clearInterval(t)
  }, [isAdmin, loadHist])

  const verdicts = useMemo(() => headroom(u, hist), [u, hist])

  async function compact() {
    if (!confirm('Compact the database now?\n\nBaumLab pauses saving (logs, monitor results) while it runs — from seconds to a few minutes on a large database. It needs free disk about the size of the database.')) return
    setBusy('compact')
    try {
      const r = await get('/storage/compact', { method: 'POST' })
      alert(`Done — freed ${bytes(r.freed)} (${bytes(r.before)} → ${bytes(r.after)}).`)
      loadStorage(true)
    } catch (e) { alert(`Couldn't compact: ${e.message}`) }
    setBusy('')
  }

  async function saveRetention(e) {
    e.preventDefault()
    setBusy('retention')
    try {
      const body = Object.fromEntries(Object.entries(ret).filter(([k]) => k.endsWith('_days')).map(([k, v]) => [k, +v]))
      setRet(await get('/retention', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }))
    } catch (err) { setError(err.message) }
    setBusy('')
  }

  async function runRetention() {
    setBusy('retention')
    try {
      const last = await get('/retention/run', { method: 'POST' })
      setRet(r => ({ ...r, last }))
      loadStorage(true)
    } catch (err) { setError(err.message) }
    setBusy('')
  }

  if (!isAdmin) return <div><h1>System</h1><p style={{ color: 'var(--text-muted)' }}>Admin access required.</p></div>

  const eng = u?.docker?.engine
  const mem = u?.host?.memory
  const containers = (u?.docker?.containers || []).filter(c => showAll || c.ours)
  const pts = hist?.points || []
  const memTotal = mem?.total

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <h1 style={{ margin: 0 }}>System</h1>
        <button className="secondary" onClick={() => { loadUsage(true); loadHist() }}>Refresh</button>
        {u?.sampled_at && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Reading from {when(u.sampled_at)}</span>}
      </div>
      <p style={{ color: 'var(--text-muted)', marginTop: 6 }}>
        {eng ? <>
          <b style={{ color: 'var(--text)' }}>{eng.name}</b> · {eng.os} · kernel {eng.kernel} · Docker {eng.version} ·{' '}
          {u.host.cpu_model ? `${u.host.cpu_model} · ` : ''}{u.host.cpus} cores · {bytes(memTotal || eng.mem_total)} RAM · up {duration(u.host.uptime)}
        </> : 'How much of the machine BaumLab runs on is in use, and by what.'}
      </p>
      {error && <div style={{ color: 'var(--red)', marginBottom: 12 }}>{error}</div>}
      {u?.docker?.error && <div style={{ color: 'var(--yellow)', marginBottom: 12 }}>{u.docker.error} — container figures unavailable.</div>}

      <h3 style={{ marginBottom: 8 }}>Can this machine handle it?</h3>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))', gap: 12, marginBottom: 8 }}>
        {verdicts.map(v => <Verdict key={v.title} {...v} />)}
      </div>
      <p style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 0 }}>
        Judged over the chart window below ({RANGES.find(r => r[0] === hours)?.[1]}). OpenVAS is usually the heaviest part
        of the stack: Greenbone suggest at least 4 GB of RAM for it alone, more while scanning.
      </p>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '18px 0 8px' }}>
        <h3 style={{ margin: 0 }}>History</h3>
        {RANGES.map(([h, label]) => (
          <button key={h} className={hours === h ? '' : 'secondary'} onClick={() => setHours(h)} style={{ padding: '3px 10px', fontSize: 12 }}>{label}</button>
        ))}
        {hist?.first_at && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{hist.samples.toLocaleString()} readings since {when(hist.first_at)}</span>}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))', gap: 12 }}>
        <ChartCard title="CPU" note="Share of the whole machine (100% = every core busy)">
          <LineChart points={pts} yMax={100} format={v => pct(v, 0)}
            series={[{ key: 'cpu_pct', label: 'Machine', color: C1 }, { key: 'stack_cpu_pct', label: 'BaumLab', color: C2 }]} />
        </ChartCard>
        <ChartCard title="Memory" note={memTotal ? `Of ${bytes(memTotal)} — page cache that can be freed isn't counted` : null}>
          <LineChart points={pts} yMax={memTotal || undefined} format={v => bytes(v, 0)}
            series={[{ key: 'mem_used', label: 'Machine', color: C1 }, { key: 'stack_mem', label: 'BaumLab', color: C2 }]} />
        </ChartCard>
        <ChartCard title="BaumLab network" note="Traffic of BaumLab's containers (the host's other traffic isn't visible from a container)">
          <LineChart points={pts} format={rate}
            series={[{ key: 'stack_net_rx', label: 'Received', color: C1 }, { key: 'stack_net_tx', label: 'Sent', color: C2 }]} />
        </ChartCard>
        <ChartCard title="BaumLab disk activity">
          <LineChart points={pts} format={rate}
            series={[{ key: 'stack_disk_read', label: 'Read', color: C1 }, { key: 'stack_disk_write', label: 'Written', color: C2 }]} />
        </ChartCard>
        <ChartCard title="Data disk used" note={pts.length ? `Of ${bytes(pts[pts.length - 1].disk_total)}` : null}>
          <LineChart points={pts} yMax={pts.length ? pts[pts.length - 1].disk_total : undefined} format={v => bytes(v, 0)}
            series={[{ key: 'disk_used', label: 'Used', color: C1 }]} />
        </ChartCard>
        <ChartCard title="Database size">
          <LineChart points={pts} format={v => bytes(v, 0)} series={[{ key: 'db_size', label: 'Database', color: C1 }]} />
        </ChartCard>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, margin: '22px 0 8px' }}>
        <h3 style={{ margin: 0 }}>Containers</h3>
        <label style={{ fontSize: 13, display: 'flex', gap: 6, alignItems: 'center' }}>
          <input type="checkbox" checked={showAll} onChange={e => setShowAll(e.target.checked)} />
          Everything on this Docker host ({u?.docker?.containers?.length ?? 0})
        </label>
      </div>
      <div style={{ overflowX: 'auto' }}>
        <table>
          <thead>
            <tr>
              <th>Container</th><th style={{ textAlign: 'right' }}>CPU</th><th style={{ textAlign: 'right' }}>Memory</th>
              <th style={{ textAlign: 'right' }}>Net in / out</th><th style={{ textAlign: 'right' }}>Disk read / write</th>
              <th style={{ textAlign: 'right' }}>Processes</th>
            </tr>
          </thead>
          <tbody>
            {containers.map(c => (
              <tr key={c.id}>
                <td>
                  {c.name} {c.ours && <span className="badge badge-green" style={{ marginLeft: 4 }}>BaumLab</span>}
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{c.error || c.image}</div>
                </td>
                <td style={{ textAlign: 'right' }}>{pct(c.cpu_pct)}</td>
                <td style={{ textAlign: 'right' }}>
                  {bytes(c.mem)}
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                    {c.mem_limit && memTotal && c.mem_limit < memTotal * 0.98 ? `limit ${bytes(c.mem_limit)}` : 'no limit'}
                  </div>
                </td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{rate(c.net_rx_rate)} / {rate(c.net_tx_rate)}</td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{rate(c.disk_read_rate)} / {rate(c.disk_write_rate)}</td>
                <td style={{ textAlign: 'right' }}>{c.pids ?? '—'}</td>
              </tr>
            ))}
            {u?.stack && (
              <tr style={{ fontWeight: 600 }}>
                <td>BaumLab total ({u.stack.containers})</td>
                <td style={{ textAlign: 'right' }}>{pct(u.stack.cpu_pct)}</td>
                <td style={{ textAlign: 'right' }}>{bytes(u.stack.mem)}</td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{rate(u.stack.net_rx_rate)} / {rate(u.stack.net_tx_rate)}</td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{rate(u.stack.disk_read_rate)} / {rate(u.stack.disk_write_rate)}</td>
                <td />
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <p style={{ fontSize: 12, color: 'var(--text-muted)' }}>CPU is a share of the whole machine. Rates are averaged over the last minute.</p>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))', gap: 12, marginTop: 18 }}>
        <div className="card" style={{ margin: 0 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>Disks</div>
          {(u?.filesystems || []).map(f => (
            <div key={f.path} style={{ marginBottom: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13, marginBottom: 4 }}>
                <span>{f.used_by.join(', ')}</span>
                <span style={{ color: 'var(--text-muted)' }}>{bytes(f.used)} of {bytes(f.total)} · {bytes(f.free)} free</span>
              </div>
              <Bar value={f.used} max={f.total} warn={0.8} crit={0.9} />
            </div>
          ))}
        </div>

        <div className="card" style={{ margin: 0 }}>
          <div style={{ fontWeight: 600, marginBottom: 2 }}>Network interfaces</div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 8 }}>
            {u?.host_network_visible ? "The host's interfaces (the API uses host networking)."
              : "The API container's own interface — with bridge networking the host's interfaces aren't visible. BaumLab's traffic is in the Containers table."}
          </div>
          <table>
            <thead><tr><th>Interface</th><th style={{ textAlign: 'right' }}>In</th><th style={{ textAlign: 'right' }}>Out</th><th style={{ textAlign: 'right' }}>Total in / out</th></tr></thead>
            <tbody>
              {(u?.interfaces || []).filter(i => i.name !== 'lo').map(i => (
                <tr key={i.name}>
                  <td>{i.name}</td><td style={{ textAlign: 'right' }}>{rate(i.rx_rate)}</td><td style={{ textAlign: 'right' }}>{rate(i.tx_rate)}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{bytes(i.rx)} / {bytes(i.tx)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, margin: '22px 0 8px' }}>
        <h3 style={{ margin: 0 }}>Storage</h3>
        <button className="secondary" disabled={busy === 'storage'} onClick={() => loadStorage(true)} style={{ padding: '3px 10px', fontSize: 12 }}>
          {busy === 'storage' ? 'Measuring…' : 'Measure again'}
        </button>
        {store?.checked_at && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Measured {when(store.checked_at)}</span>}
      </div>
      {!store && busy === 'storage' && <div style={{ color: 'var(--text-muted)' }}>Measuring the database and Docker storage…</div>}
      {store && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(420px, 1fr))', gap: 12 }}>
          <div className="card" style={{ margin: 0 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
              <div style={{ fontWeight: 600 }}>Database {bytes(store.database.size)}</div>
              <button className="secondary" disabled={busy === 'compact' || !store.database.reclaimable}
                onClick={compact} style={{ padding: '3px 10px', fontSize: 12 }}
                title="Give the database's free space back to the disk (VACUUM)">
                {busy === 'compact' ? 'Compacting…' : `Compact (frees ≈${bytes(store.database.reclaimable)})`}
              </button>
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '2px 0 8px' }}>
              Deleted rows leave free space inside the file that new rows reuse; compacting returns it to the disk.
            </div>
            <table>
              <thead><tr><th>What</th><th style={{ textAlign: 'right' }}>Rows</th><th style={{ textAlign: 'right' }}>Size</th></tr></thead>
              <tbody>
                {store.database.tables.slice(0, 12).map(t => (
                  <tr key={t.table}>
                    <td>{t.label}</td>
                    <td style={{ textAlign: 'right' }}>{t.rows.toLocaleString()}</td>
                    <td style={{ textAlign: 'right' }}>{t.bytes == null ? '—' : bytes(t.bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card" style={{ margin: 0 }}>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>Folders and Docker</div>
            <table>
              <tbody>
                {store.folders.map(f => (
                  <tr key={f.path}><td>{f.label}<div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{f.path}</div></td>
                    <td style={{ textAlign: 'right' }}>{bytes(f.size)}</td></tr>
                ))}
                {store.docker?.error ? (
                  <tr><td colSpan={2} style={{ color: 'var(--yellow)' }}>Docker: {store.docker.error}</td></tr>
                ) : store.docker && <>
                  <tr><td>Docker images ({store.docker.images.count})</td><td style={{ textAlign: 'right' }}>{bytes(store.docker.images.size)}</td></tr>
                  <tr><td>Docker volumes ({store.docker.volumes.count})</td><td style={{ textAlign: 'right' }}>{bytes(store.docker.volumes.size)}</td></tr>
                  <tr><td>Container layers ({store.docker.containers.count})</td><td style={{ textAlign: 'right' }}>{bytes(store.docker.containers.size)}</td></tr>
                  <tr><td>Build cache<div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{bytes(store.docker.build_cache.reclaimable)} unused (redeploys rebuild BaumLab's images)</div></td>
                    <td style={{ textAlign: 'right' }}>{bytes(store.docker.build_cache.size)}</td></tr>
                </>}
              </tbody>
            </table>
            {store.docker?.volumes?.top?.length > 0 && (
              <>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '10px 0 4px' }}>Largest volumes</div>
                <table>
                  <tbody>
                    {store.docker.volumes.top.slice(0, 8).map(v => (
                      <tr key={v.name}><td style={{ fontSize: 12, wordBreak: 'break-all' }}>{v.name}</td>
                        <td style={{ textAlign: 'right' }}>{v.size < 0 ? '—' : bytes(v.size)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </div>
        </div>
      )}

      {ret && (
        <form className="card" onSubmit={saveRetention} style={{ marginTop: 18 }}>
          <div style={{ fontWeight: 600, marginBottom: 2 }}>History kept (days)</div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 10 }}>
            Older rows are removed hourly. Syslog has its own limits under Health → Container logs.
            {ret.last?.ran_at && <> Last run {when(ret.last.ran_at)}: removed {Object.entries(ret.last.deleted || {})
              .map(([t, n]) => `${n.toLocaleString()} ${t}`).join(', ') || 'nothing'}.</>}
            {ret.last?.error && <span style={{ color: 'var(--red)' }}> {ret.last.error}</span>}
          </div>
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
            {[['monitor_results_days', 'Monitor results'], ['alert_log_days', 'Alerts'], ['terminal_sessions_days', 'Terminal sessions'],
              ['backup_runs_days', 'Backup runs'], ['system_samples_days', 'Utilization']].map(([k, label]) => (
              <label key={k} style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                <div style={{ marginBottom: 4 }}>{label}</div>
                <input type="number" min={1} max={3650} value={ret[k]} style={{ width: 90 }}
                  onChange={e => setRet(r => ({ ...r, [k]: e.target.value }))} />
              </label>
            ))}
            <button type="submit" disabled={busy === 'retention'}>Save</button>
            <button type="button" className="secondary" disabled={busy === 'retention'} onClick={runRetention}>Clean up now</button>
          </div>
        </form>
      )}
    </div>
  )
}
