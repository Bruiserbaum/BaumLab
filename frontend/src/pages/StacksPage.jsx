import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApi, useAuth } from '../auth'

const API = '/api/portainer/stacks'
// Backend times are naive UTC
const utc = v => (v ? new Date(/[zZ]|[+-]\d\d:\d\d$/.test(v) ? v : v + 'Z') : null)
const ago = v => {
  const d = utc(v)
  if (!d) return '—'
  const s = (Date.now() - d) / 1000
  if (s < 90) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return d.toLocaleDateString()
}
const SECRET_RE = /pass|secret|token|key|credential|private|auth|salt/i
const MASK = '••••••••'

async function errorText(r) {
  const body = await r.json().catch(() => ({}))
  return body.detail || `HTTP ${r.status}`
}

export default function StacksPage() {
  const api = useApi()
  const { canUse } = useAuth()
  const allowed = canUse('docker')
  const [stacks, setStacks] = useState([])
  const [errors, setErrors] = useState([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [connFilter, setConnFilter] = useState('All')
  const [open, setOpen] = useState(null)          // {connection, id}
  const [confirm, setConfirm] = useState(null)    // stack to redeploy
  const [jobs, setJobs] = useState({})            // "connection:id" → job
  const [notice, setNotice] = useState(null)
  const seenJobs = useRef({})

  const load = useCallback(async () => {
    try {
      const r = await api(API)
      if (!r.ok) { setErrors([await errorText(r)]); return }
      const d = await r.json()
      setStacks(d.stacks)
      setErrors(d.errors)
      setJobs(Object.fromEntries(d.stacks.filter(s => s.job).map(s => [`${s.connection}:${s.id}`, s.job])))
    } finally {
      setLoading(false)
    }
  }, [api])

  useEffect(() => { if (allowed) load() }, [allowed, load])

  // While something is redeploying, poll the jobs and refresh the list when one finishes
  const running = Object.values(jobs).some(j => j.state === 'running')
  useEffect(() => {
    if (!running) return
    const t = setInterval(async () => {
      const r = await api(`${API}/jobs`).catch(() => null)
      if (!r?.ok) return            // BaumLab's own stack restarting — keep trying
      const list = await r.json()
      const next = Object.fromEntries(list.map(j => [j.key, j]))
      for (const j of list) {
        if (j.state !== 'running' && seenJobs.current[j.key] === 'running') {
          setNotice(j.state === 'done'
            ? { ok: true, text: `Redeployed ${j.name}` }
            : { ok: false, text: `Redeploy of ${j.name} failed: ${j.error}` })
          load()
        }
        seenJobs.current[j.key] = j.state
      }
      setJobs(next)
    }, 3000)
    return () => clearInterval(t)
  }, [running, api, load])

  async function redeploy(stack, opts) {
    setConfirm(null)
    const r = await api(`${API}/redeploy`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ connection: stack.connection, stack_id: stack.id, ...opts }),
    })
    if (!r.ok) { setNotice({ ok: false, text: `Could not redeploy ${stack.name}: ${await errorText(r)}` }); return }
    const job = await r.json()
    const key = `${stack.connection}:${stack.id}`
    seenJobs.current[key] = 'running'
    setJobs(j => ({ ...j, [key]: job }))
    setNotice({ ok: true, text: stack.is_self
      ? 'Redeploying BaumLab itself — this page will lose the connection for a minute, then come back.'
      : `Redeploying ${stack.name}…` })
  }

  const connections = useMemo(() => ['All', ...new Set(stacks.map(s => s.connection))], [stacks])
  const shown = stacks.filter(s => (connFilter === 'All' || s.connection === connFilter) &&
    (!search.trim() || [s.name, s.endpoint_name, s.git_url, s.reference].some(v => v && v.toLowerCase().includes(search.trim().toLowerCase()))))

  if (!allowed) return <div className="card">Stacks need the Docker & Stacks permission — ask an admin.</div>

  return (
    <div>
      <div className="toolbar">
        <h1 style={{ margin: 0, marginRight: 8 }}>Stacks</h1>
        <input placeholder="Search stacks…" value={search} onChange={e => setSearch(e.target.value)} style={{ width: 220 }} />
        {connections.length > 2 && (
          <select value={connFilter} onChange={e => setConnFilter(e.target.value)}>
            {connections.map(c => <option key={c}>{c}</option>)}
          </select>
        )}
        <span style={{ flex: 1 }} />
        <button className="secondary" onClick={() => { setLoading(true); load() }} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
      </div>

      {notice && (
        <div className="card" style={{ borderColor: notice.ok ? 'var(--green)' : 'var(--red)', display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px' }}>
          <span style={{ flex: 1, fontSize: 13 }}>{notice.text}</span>
          <button className="secondary" style={{ padding: '2px 8px' }} onClick={() => setNotice(null)}>✕</button>
        </div>
      )}
      {errors.map(e => <div key={e} className="card" style={{ borderColor: 'var(--yellow)', fontSize: 13, padding: '10px 14px' }}>⚠ {e}</div>)}

      {!loading && stacks.length === 0 && !errors.length && (
        <div className="card" style={{ fontSize: 13, color: 'var(--text-muted)' }}>
          No stacks found. Stacks come from your Portainer connections — add one on the <Link to="/portainer">Docker</Link> page
          (the API key's user needs access to the environments whose stacks you want to see).
        </div>
      )}

      {shown.length > 0 && (
        <table>
          <thead>
            <tr><th>Stack</th><th>Environment</th><th>Source</th><th>Containers</th><th>Env vars</th><th>Updated</th><th style={{ textAlign: 'right' }}>Actions</th></tr>
          </thead>
          <tbody>
            {shown.map(s => {
              const job = jobs[`${s.connection}:${s.id}`]
              const busy = job?.state === 'running'
              const c = s.containers
              return (
                <tr key={`${s.connection}:${s.id}`}>
                  <td>
                    <a href="#" onClick={e => { e.preventDefault(); setOpen({ connection: s.connection, id: s.id }) }} style={{ color: 'var(--text)', fontWeight: 600, textDecoration: 'none' }}>{s.name}</a>
                    {s.is_self && <span className="badge badge-blue" style={{ marginLeft: 6 }} title="BaumLab runs in this stack">BaumLab</span>}
                    {s.status === 'inactive' && <span className="badge badge-gray" style={{ marginLeft: 6 }}>stopped</span>}
                    {s.type !== 'compose' && <span className="badge badge-gray" style={{ marginLeft: 6 }}>{s.type}</span>}
                  </td>
                  <td style={{ color: 'var(--text-muted)' }}>{s.endpoint_name}{connections.length > 2 && <div style={{ fontSize: 11 }}>{s.connection}</div>}</td>
                  <td>
                    {s.source === 'git'
                      ? <span title={s.git_url}>Git · <code style={{ fontSize: 12 }}>{(s.reference || '').replace(/^refs\/(heads|tags)\//, '')}</code>{s.auto_update && <span className="badge badge-gray" style={{ marginLeft: 6 }}>auto-update</span>}</span>
                      : <span style={{ color: 'var(--text-muted)' }}>Web editor</span>}
                  </td>
                  <td>
                    {c == null ? <span style={{ color: 'var(--text-muted)' }}>—</span>
                      : <span className={`badge badge-${c.total === 0 ? 'gray' : c.running === c.total ? 'green' : c.running ? 'yellow' : 'red'}`}>{c.running}/{c.total} running</span>}
                  </td>
                  <td>{s.env_count || <span style={{ color: 'var(--text-muted)' }}>none</span>}</td>
                  <td style={{ color: 'var(--text-muted)' }} title={s.updated_by ? `by ${s.updated_by}` : undefined}>{ago(s.updated_at || s.created_at)}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {job?.state === 'failed' && <span className="badge badge-red" title={job.error} style={{ marginRight: 6 }}>failed</span>}
                    {job?.state === 'done' && <span className="badge badge-green" style={{ marginRight: 6 }}>redeployed {ago(job.finished_at)}</span>}
                    <button className="secondary" style={{ padding: '3px 10px' }} onClick={() => setOpen({ connection: s.connection, id: s.id })}>View</button>{' '}
                    <button style={{ padding: '3px 10px' }} disabled={busy || s.status === 'inactive' || s.type === 'kubernetes'}
                      title={s.status === 'inactive' ? 'Stopped — start it in Portainer first' : undefined}
                      onClick={() => setConfirm(s)}>{busy ? 'Redeploying…' : 'Redeploy'}</button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}

      {open && <StackDetail api={api} target={open} onClose={() => setOpen(null)}
        onRedeploy={s => { setOpen(null); setConfirm(s) }} job={jobs[`${open.connection}:${open.id}`]} />}
      {confirm && <RedeployDialog stack={confirm} onCancel={() => setConfirm(null)} onConfirm={opts => redeploy(confirm, opts)} />}
    </div>
  )
}

function Overlay({ children, onClose, width }) {
  useEffect(() => {
    const k = e => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [onClose])
  return (
    <div onMouseDown={e => { if (e.target === e.currentTarget) onClose() }} style={{
      position: 'fixed', inset: 0, background: 'rgba(1,4,9,0.7)', zIndex: 900, display: 'flex',
      alignItems: 'flex-start', justifyContent: 'center', padding: '5vh 16px', overflowY: 'auto',
    }}>
      <div className="card" style={{ width, maxWidth: '100%', margin: 0 }}>{children}</div>
    </div>
  )
}

function RedeployDialog({ stack, onCancel, onConfirm }) {
  const [pull, setPull] = useState(true)
  const [prune, setPrune] = useState(false)
  return (
    <Overlay onClose={onCancel} width={480}>
      <h2 style={{ color: 'var(--text)', marginBottom: 8 }}>Redeploy {stack.name}?</h2>
      <p style={{ fontSize: 13, color: 'var(--text-muted)', marginBottom: 12 }}>
        {stack.source === 'git'
          ? <>Portainer pulls <code>{(stack.reference || '').replace(/^refs\/(heads|tags)\//, '')}</code> from the Git repository again and recreates the containers that changed.</>
          : <>Portainer re-applies the stack's current compose file and recreates the containers that changed.</>}
        {' '}Its {stack.env_count} environment variable{stack.env_count === 1 ? '' : 's'} are kept as they are.
      </p>
      {stack.is_self && (
        <div style={{ fontSize: 13, color: 'var(--yellow)', marginBottom: 12 }}>
          This is BaumLab's own stack. BaumLab will restart, and the page will lose its connection for about a minute.
        </div>
      )}
      <label style={{ display: 'flex', gap: 8, fontSize: 13, marginBottom: 8 }}>
        <input type="checkbox" checked={pull} onChange={e => setPull(e.target.checked)} />
        <span>Pull the latest images<div style={{ fontSize: 11, color: 'var(--text-muted)' }}>Picks up new versions of <code>:latest</code>-style tags. Leave off to only apply compose/env changes.</div></span>
      </label>
      <label style={{ display: 'flex', gap: 8, fontSize: 13, marginBottom: 16 }}>
        <input type="checkbox" checked={prune} onChange={e => setPrune(e.target.checked)} />
        <span>Remove services no longer in the compose file</span>
      </label>
      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
        <button className="secondary" onClick={onCancel}>Cancel</button>
        <button onClick={() => onConfirm({ pull_image: pull, prune })}>Redeploy</button>
      </div>
    </Overlay>
  )
}

function StackDetail({ api, target, onClose, onRedeploy, job }) {
  const [stack, setStack] = useState(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('env')
  const [reveal, setReveal] = useState(false)
  const [shown, setShown] = useState({})
  const [copied, setCopied] = useState('')

  useEffect(() => {
    (async () => {
      const r = await api(`${API}/detail?${new URLSearchParams({ connection: target.connection, stack_id: target.id })}`)
      if (!r.ok) { setError(await errorText(r)); return }
      setStack(await r.json())
    })()
  }, [api, target.connection, target.id])

  const copy = async (text, what) => {
    try { await navigator.clipboard.writeText(text); setCopied(what) } catch { setCopied('Copy failed — the browser blocks clipboard on plain http') }
    setTimeout(() => setCopied(''), 2000)
  }
  const dotenv = stack?.env?.map(e => `${e.name}=${/[\s#"'$]/.test(e.value) ? JSON.stringify(e.value) : e.value}`).join('\n') ?? ''

  return (
    <Overlay onClose={onClose} width={860}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        <strong style={{ fontSize: 15, flex: 1 }}>{stack?.name || 'Stack'}{stack && <span style={{ color: 'var(--text-muted)', fontWeight: 400, fontSize: 13 }}> · {stack.endpoint_name}</span>}</strong>
        {stack && <button disabled={job?.state === 'running' || stack.status === 'inactive' || stack.type === 'kubernetes'} onClick={() => onRedeploy(stack)}>
          {job?.state === 'running' ? 'Redeploying…' : 'Redeploy'}</button>}
        <button className="secondary" style={{ padding: '4px 10px' }} onClick={onClose}>✕</button>
      </div>
      {error && <div style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
      {!stack && !error && <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>Loading…</div>}
      {stack && (
        <>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12, color: 'var(--text-muted)', marginBottom: 12 }}>
            <span>Type: {stack.type}</span>
            <span>Status: {stack.status}</span>
            {stack.source === 'git'
              ? <span>Git: <code>{stack.git_url}</code> @ <code>{stack.reference}</code>{stack.compose_path && <> · <code>{stack.compose_path}</code></>}</span>
              : <span>Source: Portainer web editor</span>}
            <span>Updated {ago(stack.updated_at || stack.created_at)}{stack.updated_by && ` by ${stack.updated_by}`}</span>
          </div>
          <div style={{ display: 'flex', gap: 4, borderBottom: '1px solid var(--border)', marginBottom: 12 }}>
            {[['env', `Environment (${stack.env.length})`], ['compose', 'Compose file'], ['containers', `Containers (${stack.container_list?.length ?? '?'})`]].map(([k, l]) => (
              <button key={k} className="secondary" onClick={() => setTab(k)} style={{
                borderRadius: '6px 6px 0 0', borderBottom: 'none', background: tab === k ? 'var(--border)' : 'transparent', padding: '6px 12px',
              }}>{l}</button>
            ))}
          </div>

          {tab === 'env' && (
            stack.env.length === 0
              ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>This stack has no environment variables set in Portainer. (Values hard-coded in the compose file or in an env_file aren't listed here.)</div>
              : <>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
                  <label style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
                    <input type="checkbox" checked={reveal} onChange={e => { setReveal(e.target.checked); setShown({}) }} /> Show all values
                  </label>
                  <span style={{ flex: 1, fontSize: 12, color: 'var(--green)' }}>{copied}</span>
                  <button className="secondary" style={{ padding: '3px 10px' }} onClick={() => copy(dotenv, 'Copied as .env')}>Copy as .env</button>
                </div>
                <table>
                  <thead><tr><th style={{ width: '35%' }}>Name</th><th>Value</th><th style={{ width: 110 }} /></tr></thead>
                  <tbody>
                    {stack.env.map((e, i) => {
                      const visible = reveal || shown[i]
                      return (
                        <tr key={i}>
                          <td><code>{e.name}</code>{SECRET_RE.test(e.name) && <span title="Looks like a secret" style={{ marginLeft: 6 }}>🔒</span>}</td>
                          <td style={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>{visible ? (e.value || <span style={{ color: 'var(--text-muted)' }}>(empty)</span>) : MASK}</td>
                          <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                            {!reveal && <button className="secondary" style={{ padding: '1px 8px', fontSize: 11 }} onClick={() => setShown(x => ({ ...x, [i]: !x[i] }))}>{shown[i] ? 'Hide' : 'Show'}</button>}{' '}
                            <button className="secondary" style={{ padding: '1px 8px', fontSize: 11 }} onClick={() => copy(e.value, `Copied ${e.name}`)}>Copy</button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </>
          )}

          {tab === 'compose' && (
            stack.compose != null
              ? <>
                <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 6, gap: 8, alignItems: 'center' }}>
                  <span style={{ fontSize: 12, color: 'var(--green)' }}>{copied}</span>
                  <button className="secondary" style={{ padding: '3px 10px' }} onClick={() => copy(stack.compose, 'Copied compose file')}>Copy</button>
                </div>
                <pre style={{ background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, padding: 12, fontSize: 12, maxHeight: '55vh', overflow: 'auto', margin: 0 }}>{stack.compose}</pre>
              </>
              : <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>Couldn't read the compose file ({stack.compose_error}).</div>
          )}

          {tab === 'containers' && (
            stack.container_list == null
              ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>The environment didn't answer, so its containers are unknown.</div>
              : stack.container_list.length === 0
                ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>No containers belong to this stack right now.</div>
                : <table>
                  <thead><tr><th>Container</th><th>Service</th><th>Image</th><th>State</th></tr></thead>
                  <tbody>
                    {stack.container_list.map(c => (
                      <tr key={c.name}>
                        <td>{c.name}</td>
                        <td style={{ color: 'var(--text-muted)' }}>{c.service}</td>
                        <td style={{ fontFamily: 'monospace', fontSize: 12 }}>{c.image}</td>
                        <td><span className={`badge badge-${c.state === 'running' ? 'green' : c.state === 'exited' ? 'red' : 'yellow'}`}>{c.state}</span>
                          <span style={{ marginLeft: 6, fontSize: 11, color: 'var(--text-muted)' }}>{c.status}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
          )}
        </>
      )}
    </Overlay>
  )
}
