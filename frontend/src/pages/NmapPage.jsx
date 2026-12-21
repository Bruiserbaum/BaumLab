import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useApi, useAuth } from '../auth'

const API = '/api/nmap'
const utc = v => (v ? new Date(/[zZ]|[+-]\d\d:\d\d$/.test(v) ? v : v + 'Z') : null)
const when = v => utc(v)?.toLocaleString() ?? '—'
function duration(a, b) {
  const s = Math.max(0, Math.round(((utc(b) || new Date()) - utc(a)) / 1000))
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
}
const STATUS = { running: 'blue', done: 'green', failed: 'red', cancelled: 'gray' }
const GROUP_ORDER = ['Discovery', 'Ports', 'Deep', 'Security', 'Custom']

async function json(r) {
  const body = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(typeof body.detail === 'string' ? body.detail : Array.isArray(body.detail) ? body.detail.map(d => d.msg).join('; ') : `HTTP ${r.status}`)
  return body
}

export default function NmapPage() {
  const api = useApi()
  const { canUse } = useAuth()
  const allowed = canUse('nmap')
  const [meta, setMeta] = useState(null)
  const [form, setForm] = useState({ profile: 'quick', targets: '', ports: '', timing: 'aggressive', skip_ping: false, extra: '' })
  const [history, setHistory] = useState([])
  const [openId, setOpenId] = useState(null)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const set = patch => setForm(f => ({ ...f, ...patch }))

  const loadHistory = useCallback(async () => {
    try { setHistory(await json(await api(`${API}/scans`))) } catch { /* shown elsewhere */ }
  }, [api])

  useEffect(() => {
    if (!allowed) return
    api(`${API}/profiles`).then(json).then(m => { setMeta(m); setForm(f => ({ ...f, targets: f.targets || m.default_target || '' })) }).catch(e => setError(e.message))
    loadHistory()
  }, [allowed, api, loadHistory])

  const anyRunning = history.some(s => s.status === 'running')
  useEffect(() => {
    if (!anyRunning) return
    const t = setInterval(loadHistory, 4000)
    return () => clearInterval(t)
  }, [anyRunning, loadHistory])

  const profile = meta?.profiles.find(p => p.key === form.profile)
  const preview = useMemo(() => {
    if (!profile) return ''
    let args = profile.args
    const ports = form.ports.trim() || profile.default_ports || ''
    if (ports) args = args.replace(/(^|\s)(-F|-p-)(?=\s|$)/g, ' ').replace(/--top-ports \d+/, '') + ` -p ${ports}`
    const t = { polite: '-T2', normal: '-T3', aggressive: '-T4', insane: '-T5' }[form.timing]
    return ['nmap', args, t, form.skip_ping && !args.includes('-sn') ? '-Pn' : '', form.extra, form.targets].filter(Boolean).join(' ').replace(/\s+/g, ' ')
  }, [profile, form])

  async function start(e) {
    e?.preventDefault()
    setStarting(true); setError('')
    try {
      const scan = await json(await api(`${API}/scans`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(form) }))
      setOpenId(scan.id)
      loadHistory()
    } catch (err) { setError(err.message) }
    setStarting(false)
  }

  function rerun(scan) {
    const args = scan.args.join(' ')
    setForm(f => ({ ...f, profile: scan.profile, targets: scan.targets }))
    if (scan.profile === 'custom') set({ extra: args })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  if (!allowed) return <div className="card">The Nmap page needs the Nmap permission — ask an admin.</div>

  const groups = GROUP_ORDER.map(g => [g, (meta?.profiles || []).filter(p => p.group === g)]).filter(([, l]) => l.length)

  return (
    <div>
      <h1>Nmap</h1>
      <form className="card" onSubmit={start}>
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap', marginBottom: 12 }}>
          <label style={{ flex: 1, minWidth: 280, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--text-muted)' }}>
            Targets — IPs, hostnames, CIDRs (192.168.1.0/24) or ranges (192.168.1.10-50), separated by spaces
            <input value={form.targets} onChange={e => set({ targets: e.target.value })} placeholder="192.168.1.0/24" style={{ fontFamily: 'monospace' }} required />
          </label>
          <button type="submit" disabled={starting || !profile}>{starting ? 'Starting…' : '▶ Scan'}</button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: 8, marginBottom: 12 }}>
          {groups.map(([g, list]) => list.map(p => (
            <button type="button" key={p.key} onClick={() => set({ profile: p.key, ports: '' })} title={p.args || 'your options'} style={{
              textAlign: 'left', padding: '8px 10px', borderRadius: 6, color: 'var(--text)',
              background: form.profile === p.key ? 'rgba(31,111,235,0.15)' : 'var(--bg)',
              border: `1px solid ${form.profile === p.key ? 'var(--accent)' : 'var(--border)'}`,
            }}>
              <div style={{ fontSize: 10, textTransform: 'uppercase', letterSpacing: '0.5px', color: 'var(--text-muted)' }}>{g}</div>
              <div style={{ fontWeight: 600, fontSize: 13, margin: '2px 0' }}>
                {p.label}
                {p.slow && <span className="badge badge-yellow" style={{ marginLeft: 6, fontSize: 9 }}>slow</span>}
                {p.intrusive && <span className="badge badge-red" style={{ marginLeft: 6, fontSize: 9 }}>noisy</span>}
              </div>
              <div style={{ fontSize: 11, color: 'var(--text-muted)', lineHeight: 1.4 }}>{p.description}</div>
            </button>
          )))}
        </div>

        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--text-muted)' }}>
            Ports
            <input value={form.ports} onChange={e => set({ ports: e.target.value })} disabled={profile?.ports === false}
              placeholder={profile?.ports === false ? 'not used' : profile?.default_ports || 'scan type default'} style={{ width: 200, fontFamily: 'monospace' }} />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--text-muted)' }}>
            Speed
            <select value={form.timing} onChange={e => set({ timing: e.target.value })}>
              <option value="polite">Polite (T2)</option><option value="normal">Normal (T3)</option>
              <option value="aggressive">Fast (T4)</option><option value="insane">Fastest (T5)</option>
            </select>
          </label>
          <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 12, paddingBottom: 6 }} title="Scan even if the host doesn't answer ping — for hosts with ICMP blocked">
            <input type="checkbox" checked={form.skip_ping} onChange={e => set({ skip_ping: e.target.checked })} /> Assume hosts are up (-Pn)
          </label>
          <label style={{ flex: 1, minWidth: 220, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--text-muted)' }}>
            Advanced options (optional)
            <input value={form.extra} onChange={e => set({ extra: e.target.value })} placeholder="--script ssh-auth-methods --max-retries 2" style={{ fontFamily: 'monospace' }} />
          </label>
        </div>
        <div style={{ marginTop: 10, fontFamily: 'monospace', fontSize: 12, color: 'var(--text-muted)', wordBreak: 'break-all' }}>{preview}</div>
        {error && <div style={{ color: 'var(--red)', fontSize: 13, marginTop: 8 }}>{error}</div>}
      </form>

      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
        <div className="card" style={{ width: 300, flexShrink: 0, padding: 0, maxHeight: '70vh', overflowY: 'auto' }}>
          <div style={{ padding: '10px 12px', fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.5px', color: 'var(--text-muted)', borderBottom: '1px solid var(--border)' }}>History</div>
          {history.length === 0 && <div style={{ padding: 12, fontSize: 12, color: 'var(--text-muted)' }}>No scans yet.</div>}
          {history.map(s => (
            <div key={s.id} onClick={() => setOpenId(s.id)} style={{
              padding: '8px 12px', borderBottom: '1px solid var(--border)', cursor: 'pointer',
              background: openId === s.id ? 'rgba(31,111,235,0.12)' : undefined,
            }}>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <span className={`badge badge-${STATUS[s.status] || 'gray'}`}>{s.status}</span>
                <strong style={{ fontSize: 12, flex: 1 }}>{s.profile_label}</strong>
              </div>
              <div style={{ fontFamily: 'monospace', fontSize: 11, margin: '3px 0', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.targets}</div>
              <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                {when(s.started_at)}{s.hosts_up != null && ` · ${s.hosts_up} up`}{s.open_ports != null && s.profile !== 'discover' && ` · ${s.open_ports} open`}
              </div>
            </div>
          ))}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          {openId ? <ScanView key={openId} api={api} id={openId} onChanged={loadHistory} onRerun={rerun} onDeleted={() => { setOpenId(null); loadHistory() }} />
            : <div className="card" style={{ color: 'var(--text-muted)', fontSize: 13 }}>Pick a scan type and start a scan, or open one from the history.</div>}
        </div>
      </div>
    </div>
  )
}

function ScanView({ api, id, onChanged, onRerun, onDeleted }) {
  const [scan, setScan] = useState(null)
  const [tab, setTab] = useState('results')
  const [changes, setChanges] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [openHosts, setOpenHosts] = useState({})
  const [picked, setPicked] = useState({})
  const [onlyOpen, setOnlyOpen] = useState(false)
  const logRef = useRef(null)
  const wasRunning = useRef(false)

  const load = useCallback(async () => {
    try {
      const s = await json(await api(`${API}/scans/${id}`))
      setScan(s)
      if (wasRunning.current && s.status !== 'running') onChanged()
      wasRunning.current = s.status === 'running'
      if (s.status === 'running') setTab(t => (t === 'results' ? 'output' : t))
    } catch (e) { setError(e.message) }
  }, [api, id, onChanged])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (scan?.status !== 'running') return
    const t = setTimeout(load, 2000)
    return () => clearTimeout(t)
  }, [scan, load])
  useEffect(() => { if (scan && scan.status !== 'running' && scan.hosts.length) setTab(t => (t === 'output' ? 'results' : t)) }, [scan?.status])
  useEffect(() => { if (tab === 'output' && logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight }, [scan?.log, tab])
  useEffect(() => {
    if (tab === 'changes' && !changes) api(`${API}/scans/${id}/compare`).then(json).then(setChanges).catch(e => setError(e.message))
  }, [tab, changes, api, id])

  if (error) return <div className="card" style={{ color: 'var(--red)' }}>{error}</div>
  if (!scan) return <div className="card" style={{ color: 'var(--text-muted)' }}>Loading…</div>

  const hostsUp = scan.hosts.filter(h => h.status === 'up')
  const shown = onlyOpen ? hostsUp.filter(h => h.ports.some(p => p.state === 'open')) : hostsUp
  const pickedIps = Object.keys(picked).filter(k => picked[k])

  async function act(path, method = 'POST', body) {
    setNotice('')
    try {
      const r = await json(await api(`${API}/scans/${id}${path}`, { method, headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined }))
      return r
    } catch (e) { setNotice(e.message); return null }
  }

  async function downloadXml() {
    const r = await api(`${API}/scans/${id}/xml`)
    if (!r.ok) { setNotice('No XML saved for this scan'); return }
    const a = document.createElement('a')
    a.href = URL.createObjectURL(await r.blob())
    a.download = `nmap-${id}-${scan.profile}.xml`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }

  return (
    <div className="card" style={{ margin: 0 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <span className={`badge badge-${STATUS[scan.status] || 'gray'}`}>{scan.status}</span>
        <strong style={{ fontSize: 14 }}>{scan.profile_label}</strong>
        <code style={{ fontSize: 12 }}>{scan.targets}</code>
        <span style={{ flex: 1 }} />
        {scan.status === 'running' && <button className="secondary" style={{ color: 'var(--red)' }} onClick={async () => { await act('/stop'); load() }}>■ Stop</button>}
        {scan.status !== 'running' && <button className="secondary" onClick={() => onRerun(scan)}>↻ Run again</button>}
        {scan.has_xml && <button className="secondary" onClick={downloadXml}>XML</button>}
        {scan.status !== 'running' && <button className="secondary" style={{ color: 'var(--red)' }} onClick={async () => { if (confirm('Delete this scan from the history?') && await act('', 'DELETE')) onDeleted() }}>✕</button>}
      </div>
      <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 10 }}>
        Started {when(scan.started_at)} by {scan.requested_by} · {duration(scan.started_at, scan.finished_at)}
        {scan.summary && ` · ${scan.summary.replace(/^Nmap done at [^;]*; /, '')}`}
        <div style={{ fontFamily: 'monospace', marginTop: 2 }}>nmap {scan.args.join(' ')}</div>
      </div>
      {scan.error && <div style={{ color: scan.status === 'cancelled' ? 'var(--text-muted)' : 'var(--red)', fontSize: 13, marginBottom: 8 }}>{scan.error}</div>}
      {notice && <div style={{ color: notice.startsWith('Added') ? 'var(--green)' : 'var(--red)', fontSize: 13, marginBottom: 8 }}>{notice}</div>}

      <div style={{ display: 'flex', gap: 4, borderBottom: '1px solid var(--border)', marginBottom: 10 }}>
        {[['results', `Hosts (${hostsUp.length})`], ['output', 'Output'], ...(scan.previous_id ? [['changes', 'Changes since last run']] : [])].map(([k, l]) => (
          <button key={k} onClick={() => setTab(k)} style={{ background: 'none', border: 'none', borderRadius: 0, padding: '6px 12px',
            borderBottom: `2px solid ${tab === k ? 'var(--accent)' : 'transparent'}`, color: tab === k ? 'var(--text)' : 'var(--text-muted)' }}>{l}</button>
        ))}
      </div>

      {tab === 'output' && (
        <pre ref={logRef} style={{ background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, padding: 10, fontSize: 12, maxHeight: '55vh', overflow: 'auto', margin: 0, whiteSpace: 'pre-wrap' }}>
          {scan.log || (scan.status === 'running' ? 'Starting…' : '(no output)')}
        </pre>
      )}

      {tab === 'results' && (
        hostsUp.length === 0
          ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>{scan.status === 'running' ? 'Results appear when the scan finishes — see Output for progress.' : 'No hosts answered.'}</div>
          : <>
            <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 8, fontSize: 12 }}>
              <label style={{ display: 'flex', gap: 5, alignItems: 'center' }}>
                <input type="checkbox" checked={onlyOpen} onChange={e => setOnlyOpen(e.target.checked)} /> Only hosts with open ports
              </label>
              <span style={{ flex: 1 }} />
              <button className="secondary" style={{ padding: '3px 10px' }} onClick={() => setPicked(Object.fromEntries(shown.map(h => [h.ip, true])))}>Select all</button>
              <button disabled={!pickedIps.length} style={{ padding: '3px 10px' }} onClick={async () => {
                const r = await act('/devices', 'POST', { ips: pickedIps })
                if (r) { setNotice(`Added ${r.added} and refreshed ${r.updated} device(s) on the Devices page`); setPicked({}) }
              }}>Add {pickedIps.length || ''} to Devices</button>
            </div>
            <table>
              <thead><tr><th style={{ width: 24 }} /><th>Host</th><th>MAC / vendor</th><th>OS</th><th>Open ports</th></tr></thead>
              <tbody>
                {shown.map(h => {
                  const open = h.ports.filter(p => p.state === 'open')
                  const expanded = openHosts[h.ip]
                  const hasDetail = h.ports.length || h.scripts.length || h.trace.length || h.os.length
                  return (
                    <React.Fragment key={h.ip}>
                      <tr style={{ cursor: hasDetail ? 'pointer' : undefined }} onClick={() => hasDetail && setOpenHosts(o => ({ ...o, [h.ip]: !o[h.ip] }))}>
                        <td onClick={e => e.stopPropagation()}><input type="checkbox" checked={!!picked[h.ip]} onChange={e => setPicked(p => ({ ...p, [h.ip]: e.target.checked }))} /></td>
                        <td>
                          {hasDetail ? <span style={{ color: 'var(--text-muted)', marginRight: 4 }}>{expanded ? '▾' : '▸'}</span> : null}
                          <code>{h.ip}</code>
                          {h.hostnames[0] && <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{h.hostnames.join(', ')}</div>}
                        </td>
                        <td style={{ fontSize: 12 }}>{h.mac ? <><code>{h.mac}</code><div style={{ color: 'var(--text-muted)' }}>{h.vendor}</div></> : <span style={{ color: 'var(--text-muted)' }}>—</span>}</td>
                        <td style={{ fontSize: 12 }}>{h.os[0] ? `${h.os[0].name} (${h.os[0].accuracy}%)` : '—'}</td>
                        <td style={{ fontSize: 12 }}>
                          {open.length ? open.slice(0, 12).map(p => (
                            <span key={`${p.port}/${p.proto}`} className="badge badge-gray" style={{ marginRight: 4, marginBottom: 2 }} title={p.product}>{p.port}{p.proto === 'udp' ? '/udp' : ''} {p.service}</span>
                          )) : <span style={{ color: 'var(--text-muted)' }}>{scan.profile === 'discover' || scan.profile === 'traceroute' ? 'not scanned' : 'none'}</span>}
                          {open.length > 12 && <span style={{ color: 'var(--text-muted)' }}>+{open.length - 12}</span>}
                        </td>
                      </tr>
                      {expanded && (
                        <tr><td colSpan={5} style={{ background: 'var(--bg)' }}>
                          <HostDetail h={h} />
                        </td></tr>
                      )}
                    </React.Fragment>
                  )
                })}
              </tbody>
            </table>
          </>
      )}

      {tab === 'changes' && (
        !changes ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>Comparing…</div>
          : !changes.previous_id ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>No earlier run of this scan to compare with.</div>
            : <Changes c={changes} />
      )}
    </div>
  )
}

function HostDetail({ h }) {
  return (
    <div style={{ padding: '4px 4px 8px' }}>
      {h.ports.length > 0 && (
        <table style={{ marginBottom: 8 }}>
          <thead><tr><th>Port</th><th>State</th><th>Service</th><th>Version</th></tr></thead>
          <tbody>
            {h.ports.map(p => (
              <React.Fragment key={`${p.port}/${p.proto}`}>
                <tr>
                  <td><code>{p.port}/{p.proto}</code></td>
                  <td><span className={`badge badge-${p.state === 'open' ? 'green' : p.state.includes('filtered') ? 'yellow' : 'gray'}`}>{p.state}</span></td>
                  <td>{p.tunnel ? `${p.tunnel}/` : ''}{p.service}</td>
                  <td style={{ fontSize: 12 }}>{p.product}</td>
                </tr>
                {p.scripts.map(s => (
                  <tr key={s.id}><td colSpan={4} style={{ paddingTop: 0 }}>
                    <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{s.id}</div>
                    <pre style={{ fontSize: 11, whiteSpace: 'pre-wrap', margin: 0, maxHeight: 240, overflow: 'auto' }}>{s.output}</pre>
                  </td></tr>
                ))}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      )}
      {h.closed_summary.length > 0 && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>Not shown: {h.closed_summary.map(c => `${c.count} ${c.state}`).join(', ')}</div>}
      {h.os.length > 1 && <div style={{ fontSize: 12, marginBottom: 6 }}>OS guesses: {h.os.map(o => `${o.name} (${o.accuracy}%)`).join(' · ')}</div>}
      {h.scripts.map(s => (
        <div key={s.id} style={{ marginBottom: 6 }}>
          <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{s.id}</div>
          <pre style={{ fontSize: 11, whiteSpace: 'pre-wrap', margin: 0, maxHeight: 240, overflow: 'auto' }}>{s.output}</pre>
        </div>
      ))}
      {h.trace.length > 0 && (
        <div style={{ fontSize: 12 }}>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 2 }}>Route ({h.trace.length} hop{h.trace.length > 1 ? 's' : ''})</div>
          {h.trace.map(t => <div key={t.ttl}><code>{String(t.ttl).padStart(2)}</code> {t.ip}{t.host ? ` (${t.host})` : ''} <span style={{ color: 'var(--text-muted)' }}>{t.rtt ? `${t.rtt} ms` : ''}</span></div>)}
        </div>
      )}
    </div>
  )
}

function Changes({ c }) {
  const none = !c.new_hosts.length && !c.gone_hosts.length && !c.ports.length
  return (
    <div style={{ fontSize: 13 }}>
      <div style={{ color: 'var(--text-muted)', fontSize: 12, marginBottom: 8 }}>Compared with the run on {when(c.previous_at)}</div>
      {none && <div style={{ color: 'var(--green)' }}>✓ Nothing changed: same hosts, same open ports.</div>}
      {c.new_hosts.length > 0 && <div style={{ marginBottom: 6 }}><span style={{ color: 'var(--yellow)' }}>New hosts:</span> {c.new_hosts.map(ip => <code key={ip} style={{ marginRight: 6 }}>{ip}</code>)}</div>}
      {c.gone_hosts.length > 0 && <div style={{ marginBottom: 6 }}><span style={{ color: 'var(--text-muted)' }}>No longer answering:</span> {c.gone_hosts.map(ip => <code key={ip} style={{ marginRight: 6 }}>{ip}</code>)}</div>}
      {c.ports.map(p => (
        <div key={p.ip} style={{ marginBottom: 6 }}>
          <code>{p.ip}</code>
          {p.opened.map(x => <span key={`o${x.port}${x.proto}`} className="badge badge-red" style={{ marginLeft: 6 }}>+ {x.port}/{x.proto} {x.service}</span>)}
          {p.closed.map(x => <span key={`c${x.port}${x.proto}`} className="badge badge-gray" style={{ marginLeft: 6 }}>− {x.port}/{x.proto} {x.service}</span>)}
          {p.changed.map(x => <div key={`v${x.port}`} style={{ fontSize: 12, color: 'var(--text-muted)', marginLeft: 12 }}>{x.port}/{x.proto}: {x.before || '?'} → {x.after}</div>)}
        </div>
      ))}
    </div>
  )
}
