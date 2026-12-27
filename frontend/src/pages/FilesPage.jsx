import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useApi, useAuth } from '../auth'

const API = '/api/files'

function toError(status, data) {
  const detail = data?.detail
  const err = new Error(typeof detail === 'string' ? detail : detail?.message
    || (status === 413 ? 'The file is too large for a proxy in front of BaumLab' : `HTTP ${status}`))
  err.kind = detail?.kind
  return err
}

async function call(api, url, body, method = body ? 'POST' : 'GET') {
  const r = await api(url, body ? { method, body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } } : { method })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw toError(r.status, data)
  return data
}

/** PUT a file as the raw request body. XHR because fetch can't report upload progress. */
function putFile(url, token, file, onProgress, onXhr) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    onXhr(xhr)
    xhr.open('PUT', url)
    xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded) }
    xhr.onload = () => {
      let data = {}
      try { data = JSON.parse(xhr.responseText) } catch { /* a proxy's HTML error page */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data)
      else reject(toError(xhr.status, data))
    }
    xhr.onerror = () => reject(new Error('The connection to BaumLab was lost'))
    xhr.onabort = () => reject(new Error('Cancelled'))
    xhr.send(file)
  })
}

const join = (folder, name) => (folder === '/' ? '/' : folder + '/') + name
const parent = path => path.slice(0, path.lastIndexOf('/')) || '/'

function size(n) {
  if (n == null) return ''
  if (n < 1024) return `${n} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let i = -1
  do { n /= 1024; i++ } while (n >= 1024 && i < units.length - 1)
  return `${n.toFixed(n < 10 ? 1 : 0)} ${units[i]}`
}

const ICON = { dir: '📁', file: '📄', link: '🔗', other: '⚙' }
const COLUMNS = [['name', 'Name'], ['size', 'Size'], ['modified', 'Modified']]
const linkButton = { background: 'none', color: '#58a6ff', padding: 0, textAlign: 'left', font: 'inherit', overflowWrap: 'anywhere' }

export default function FilesPage() {
  const api = useApi()
  const { token, isAdmin } = useAuth()
  const [hosts, setHosts] = useState(null)
  const [locked, setLocked] = useState('')
  const [host, setHost] = useState(null)
  const [folder, setFolder] = useState(null)          // { path, entries, truncated }
  const [pathInput, setPathInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState('')
  const [filter, setFilter] = useState('')
  const [showHidden, setShowHidden] = useState(true)
  const [sort, setSort] = useState({ by: 'name', down: false })
  const [uploads, setUploads] = useState([])
  const [dragging, setDragging] = useState(false)
  const [params, setParams] = useSearchParams()
  const sessionRef = useRef(null)      // { id, hostId, home, max_upload }
  const requestRef = useRef(0)         // only the latest click may change what's shown
  const pathRef = useRef(null)
  const visitRef = useRef(0)           // goes up each time a machine is opened, which ends running uploads
  const xhrs = useRef({})
  const pickRef = useRef(null)
  const apiRef = useRef(api)
  apiRef.current = api

  useEffect(() => {
    if (!isAdmin) return
    call(api, '/api/terminal/hosts').then(setHosts).catch(e => { setHosts([]); setLocked(e.message) })
  }, [isAdmin])

  useEffect(() => {
    const wanted = hosts?.find(h => h.id === Number(params.get('host')))
    if (wanted) openHost(wanted)
    if (hosts && params.get('host')) setParams({}, { replace: true })
  }, [hosts])

  function closeSession() {
    const s = sessionRef.current
    sessionRef.current = null
    if (s) apiRef.current(`${API}/sessions/${s.id}`, { method: 'DELETE' }).catch(() => {})
  }
  useEffect(() => () => {              // leaving the page: stop uploads and disconnect
    requestRef.current++
    visitRef.current++
    Object.values(xhrs.current).forEach(x => x.abort())
    closeSession()
  }, [])

  const uploading = uploads.some(u => u.status === 'waiting' || u.status === 'sending')
  useEffect(() => {
    if (!uploading) return
    const warn = e => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [uploading])

  async function connect(hostId) {
    const s = await call(api, `${API}/sessions`, { host_id: hostId })
    return { ...s, hostId }
  }

  /** Run a request on the open connection; reconnect once if it was closed for being idle. */
  async function onSession(fn) {
    const s = sessionRef.current
    try { return await fn(s) } catch (e) {
      if (e.kind !== 'session' || sessionRef.current !== s) throw e
      const fresh = await connect(s.hostId)
      if (sessionRef.current !== s) {  // another machine was picked meanwhile
        api(`${API}/sessions/${fresh.id}`, { method: 'DELETE' }).catch(() => {})
        throw e
      }
      sessionRef.current = fresh
      return fn(fresh)
    }
  }

  function show(data) {
    if (data.path !== pathRef.current) setFilter('')
    pathRef.current = data.path
    setFolder(data)
    setPathInput(data.path)
  }

  async function openHost(h) {
    if (uploading && !confirm('Uploads are still running. Stop them and open another machine?')) return
    Object.values(xhrs.current).forEach(x => x.abort())
    closeSession()
    visitRef.current++
    const req = ++requestRef.current
    setHost(h); setFolder(null); setPathInput(''); setUploads([]); setError(null); setNotice(''); setBusy(true)
    pathRef.current = null
    try {
      const s = await connect(h.id)
      if (req !== requestRef.current) {
        apiRef.current(`${API}/sessions/${s.id}`, { method: 'DELETE' }).catch(() => {})
        return
      }
      sessionRef.current = s
      const data = await call(api, `${API}/sessions/${s.id}/list?path=${encodeURIComponent(s.home)}`)
        .catch(e => { if (s.home === '/') throw e; return call(api, `${API}/sessions/${s.id}/list?path=/`) })
      if (req === requestRef.current) show(data)
    } catch (e) {
      if (req === requestRef.current) setError(e)
    } finally {
      if (req === requestRef.current) setBusy(false)
    }
  }

  async function go(path) {
    if (!sessionRef.current) return
    const req = ++requestRef.current
    setBusy(true); setError(null); setNotice('')
    try {
      const data = await onSession(s => call(api, `${API}/sessions/${s.id}/list?path=${encodeURIComponent(path)}`))
      if (req === requestRef.current) show(data)
    } catch (e) {
      if (req === requestRef.current) setError(e)
    } finally {
      if (req === requestRef.current) setBusy(false)
    }
  }

  async function download(name) {
    setError(null)
    const path = join(folder.path, name)
    try {
      const { ticket } = await onSession(s => call(api, `${API}/sessions/${s.id}/download`, { path }))
      const a = document.createElement('a')     // the browser streams it to disk itself
      a.href = `${API}/download/${ticket}`
      a.download = name
      document.body.appendChild(a)
      a.click()
      a.remove()
      setNotice(`Downloading ${name}. Your browser shows the progress.`)
    } catch (e) { setError(e) }
  }

  async function upload(fileList) {
    const files = [...fileList]
    if (!files.length || !folder) return
    const target = folder.path
    const openSession = sessionRef.current
    const visit = visitRef.current
    setError(null); setNotice('')
    const tooBig = files.filter(f => f.size > openSession.max_upload)
    if (tooBig.length) {
      setError(new Error(`Too large (the limit is ${size(openSession.max_upload)} per file): ${tooBig.map(f => f.name).join(', ')}`))
      return
    }
    let exists
    try {
      exists = (await onSession(s => call(api, `${API}/sessions/${s.id}/check-upload`,
        { folder: target, names: files.map(f => f.name) }))).exists
    } catch (e) { setError(e); return }
    let chosen = files
    if (exists.length) {
      const list = exists.slice(0, 10).join('\n') + (exists.length > 10 ? `\n…and ${exists.length - 10} more` : '')
      const ok = confirm(`Already in ${target} on ${host.name}:\n\n${list}\n\nReplace ${exists.length === 1 ? 'it' : 'them'}? The current content is lost.`)
      if (!ok) chosen = files.filter(f => !exists.includes(f.name))
    }
    if (!chosen.length || visit !== visitRef.current) return
    const jobs = chosen.map(file => ({ id: Math.random().toString(36).slice(2), file, name: file.name, folder: target,
                                       total: file.size, sent: 0, status: 'waiting', replace: exists.includes(file.name) }))
    setUploads(u => [...jobs, ...u])
    const patch = (id, p) => setUploads(u => u.map(x => x.id === id ? { ...x, ...p } : x))
    for (const job of jobs) {                    // one at a time, in order
      if (visit !== visitRef.current) return
      if (cancelled.current.has(job.id)) continue
      patch(job.id, { status: 'sending' })
      try {
        const res = await onSession(s => putFile(
          `${API}/upload/${s.id}?folder=${encodeURIComponent(target)}&name=${encodeURIComponent(job.name)}&replace=${job.replace}`,
          token, job.file, sent => patch(job.id, { sent }), x => { xhrs.current[job.id] = x }))
        patch(job.id, { status: 'done', sent: job.total, message: res.note || (res.replaced ? 'Replaced' : '') })
      } catch (e) {
        patch(job.id, { status: 'failed', message: e.message })
      } finally { delete xhrs.current[job.id] }
    }
    if (visit === visitRef.current && pathRef.current === target) go(target)
  }

  const cancelled = useRef(new Set())
  function cancel(job) {
    cancelled.current.add(job.id)
    if (xhrs.current[job.id]) xhrs.current[job.id].abort()
    else setUploads(u => u.map(x => x.id === job.id ? { ...x, status: 'failed', message: 'Cancelled' } : x))
  }

  const rows = useMemo(() => {
    const f = filter.toLowerCase()
    const dir = sort.down ? -1 : 1
    const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })
    return (folder?.entries || [])
      .filter(e => (showHidden || !e.name.startsWith('.')) && (!f || e.name.toLowerCase().includes(f)))
      .sort((a, b) => (b.kind === 'dir') - (a.kind === 'dir')
        || dir * (sort.by === 'name' ? byName(a, b)
          : sort.by === 'size' ? (a.size ?? -1) - (b.size ?? -1) : (a.modified || '').localeCompare(b.modified || ''))
        || byName(a, b))
  }, [folder, filter, showHidden, sort])

  if (!isAdmin) return <div><h1>Files</h1><p style={{ color: 'var(--text-muted)' }}>Admin access required.</p></div>
  if (!hosts) return <div><h1>Files</h1><p style={{ color: 'var(--text-muted)' }}>Loading…</p></div>

  const parts = folder ? folder.path.split('/').filter(Boolean) : []
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files')

  return (
    <div style={{ display: 'flex', gap: 16, height: 'calc(100vh - 48px)' }}>
      {/* ── Machines ── */}
      <aside style={{ width: 220, flexShrink: 0, display: 'flex', flexDirection: 'column', gap: 8, minHeight: 0 }}>
        <h1 style={{ margin: 0 }}>Files</h1>
        {locked && <div className="card" style={{ borderColor: 'var(--red)', fontSize: 12 }}>🔒 {locked}</div>}
        {!locked && hosts.length === 0 && (
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No SSH hosts yet. Add one on the <Link to="/terminal" style={{ color: '#58a6ff' }}>Terminal</Link> page.</div>
        )}
        <div style={{ overflowY: 'auto', flex: 1, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {hosts.map(h => (
            <button key={h.id} className="secondary" onClick={() => openHost(h)} aria-pressed={host?.id === h.id}
              style={{ textAlign: 'left', padding: 10, borderColor: host?.id === h.id ? 'var(--accent)' : 'var(--border)' }}>
              <div style={{ fontWeight: 500 }}>{h.name}</div>
              <div style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {h.username}@{h.address}{h.port !== 22 ? `:${h.port}` : ''}
              </div>
            </button>
          ))}
        </div>
      </aside>

      {/* ── Folder ── */}
      <section style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 8, position: 'relative' }}
        onDragOver={e => { if (folder && hasFiles(e)) { e.preventDefault(); setDragging(true) } }}
        onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget)) setDragging(false) }}
        onDrop={e => {
          if (!hasFiles(e)) return
          e.preventDefault(); setDragging(false)
          // Dropped folders show up as unreadable "files": leave them out and say so
          const items = [...e.dataTransfer.items].filter(i => i.kind === 'file')
          const files = items.filter(i => !i.webkitGetAsEntry?.()?.isDirectory).map(i => i.getAsFile()).filter(Boolean)
          if (files.length < items.length) alert('Folders can\'t be uploaded, only files. Pack the folder into one file first.')
          upload(files)
        }}>
        {host && (
          <form style={{ display: 'flex', gap: 8 }} onSubmit={e => { e.preventDefault(); go(pathInput.trim()) }}>
            <button type="button" className="secondary" title="Up one folder" aria-label="Up one folder"
              disabled={!folder || folder.path === '/'} onClick={() => go(parent(folder.path))}>↑</button>
            <button type="button" className="secondary" title="Home folder" aria-label="Home folder"
              disabled={!folder} onClick={() => go(sessionRef.current.home)}>⌂</button>
            <button type="button" className="secondary" title="Refresh" aria-label="Refresh"
              disabled={!folder} onClick={() => go(folder.path)}>⟳</button>
            <input aria-label="Folder path" value={pathInput} disabled={!folder} spellCheck={false}
              onChange={e => setPathInput(e.target.value)} style={{ flex: 1, minWidth: 0, fontFamily: 'monospace' }} />
            <button type="submit" className="secondary" disabled={!folder}>Go</button>
            <button type="button" disabled={!folder} onClick={() => pickRef.current.click()}>Upload here</button>
            <input ref={pickRef} type="file" multiple hidden onChange={e => { upload(e.target.files); e.target.value = '' }} />
          </form>
        )}
        {folder && (
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', fontSize: 13, flexWrap: 'wrap' }}>
            <nav aria-label="Folders above" style={{ flex: 1, minWidth: 0, fontFamily: 'monospace', overflowWrap: 'anywhere' }}>
              <button style={linkButton} onClick={() => go('/')}>{host.name}:/</button>
              {parts.map((p, i) => (
                <React.Fragment key={i}>
                  <button style={linkButton} onClick={() => go('/' + parts.slice(0, i + 1).join('/'))}>{p}</button>
                  {i < parts.length - 1 && ' / '}
                </React.Fragment>
              ))}
            </nav>
            <input placeholder="Filter…" value={filter} onChange={e => setFilter(e.target.value)} style={{ width: 160 }} />
            <label style={{ display: 'flex', gap: 6, color: 'var(--text-muted)' }}>
              <input type="checkbox" checked={showHidden} onChange={e => setShowHidden(e.target.checked)} /> Hidden files
            </label>
          </div>
        )}
        {error && (
          <div className="card" role="alert" style={{ borderColor: 'var(--red)', fontSize: 13, marginBottom: 0, padding: 10 }}>
            {error.message}
            {error.kind === 'hostkey' && <> You can do that on the <Link to="/terminal" style={{ color: '#58a6ff' }}>Terminal</Link> page, under Edit.</>}
          </div>
        )}
        {notice && !error && <div role="status" style={{ fontSize: 13, color: 'var(--text-muted)' }}>{notice}</div>}
        {folder?.truncated && (
          <div style={{ fontSize: 13, color: 'var(--yellow)' }}>This folder has more than {folder.entries.length} items. Only the first {folder.entries.length} are listed.</div>
        )}

        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 8, opacity: busy && folder ? 0.6 : 1 }}>
          {!folder && (
            <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
              {busy ? `Connecting to ${host.name}…` : host ? 'Not connected.' : 'Pick a machine to see its files.'}
            </div>
          )}
          {folder && (
            <table>
              <thead>
                <tr>
                  {COLUMNS.map(([key, label]) => (
                    <th key={key} aria-sort={sort.by === key ? (sort.down ? 'descending' : 'ascending') : 'none'}>
                      <button style={{ background: 'none', padding: 0, font: 'inherit', color: 'inherit' }}
                        onClick={() => setSort(s => ({ by: key, down: s.by === key ? !s.down : key !== 'name' }))}>
                        {label}{sort.by === key ? (sort.down ? ' ▾' : ' ▴') : ''}
                      </button>
                    </th>
                  ))}
                  <th>Permissions</th><th />
                </tr>
              </thead>
              <tbody>
                {rows.map((e, i) => (
                  <tr key={`${e.name}/${i}`}>
                    <td>
                      <span aria-hidden="true" style={{ marginRight: 8 }}>{ICON[e.kind]}</span>
                      {e.kind === 'dir' && e.usable
                        ? <button style={linkButton} onClick={() => go(join(folder.path, e.name))}>{e.name}</button>
                        : <span style={{ overflowWrap: 'anywhere' }}>{e.name}</span>}
                      {e.link && <span style={{ color: 'var(--text-muted)', fontSize: 11, marginLeft: 6 }}>{e.kind === 'link' ? 'broken link' : 'link'}</span>}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>{size(e.size)}</td>
                    <td style={{ whiteSpace: 'nowrap', color: 'var(--text-muted)' }}>{e.modified && new Date(e.modified).toLocaleString()}</td>
                    <td style={{ fontFamily: 'monospace', fontSize: 12, color: 'var(--text-muted)' }}>{e.mode}</td>
                    <td style={{ textAlign: 'right' }}>
                      {e.kind === 'file' && e.usable && (
                        <button className="secondary" style={{ fontSize: 12, padding: '2px 10px' }}
                          aria-label={`Download ${e.name}`} onClick={() => download(e.name)}>Download</button>
                      )}
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && (
                  <tr><td colSpan={5} style={{ color: 'var(--text-muted)' }}>{folder.entries.length ? 'Nothing matches.' : 'This folder is empty.'}</td></tr>
                )}
              </tbody>
            </table>
          )}
        </div>

        {uploads.length > 0 && (
          <div className="card" style={{ marginBottom: 0, padding: 10, maxHeight: 180, overflowY: 'auto', flexShrink: 0 }}>
            <div style={{ display: 'flex', fontSize: 13, marginBottom: 6 }}>
              <b style={{ flex: 1 }}>Uploads to {host.name}</b>
              {!uploading && <button className="secondary" style={{ fontSize: 11, padding: '1px 8px' }} onClick={() => setUploads([])}>Clear</button>}
            </div>
            {uploads.map(u => (
              <div key={u.id} style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 12, padding: '3px 0' }}>
                <span style={{ flex: 1, minWidth: 0, fontFamily: 'monospace', overflowWrap: 'anywhere' }}>{join(u.folder, u.name)}</span>
                {u.status === 'sending' && <progress value={u.sent} max={u.total || 1} style={{ width: 120 }} />}
                <span style={{ color: u.status === 'failed' ? 'var(--red)' : u.status === 'done' ? 'var(--green)' : 'var(--text-muted)' }}>
                  {u.status === 'waiting' ? 'Waiting'
                    : u.status === 'sending' ? (u.sent >= u.total ? 'Finishing…' : `${size(u.sent)} of ${size(u.total)}`)
                    : u.status === 'done' ? `✓ ${size(u.total)}${u.message ? ` · ${u.message}` : ''}` : u.message}
                </span>
                {(u.status === 'waiting' || u.status === 'sending') && (
                  <button className="secondary" style={{ fontSize: 11, padding: '1px 8px' }} onClick={() => cancel(u)}>Cancel</button>
                )}
              </div>
            ))}
          </div>
        )}
        {dragging && (
          <div style={{ position: 'absolute', inset: 0, border: '2px dashed var(--accent)', borderRadius: 8, background: 'rgba(13,17,23,0.85)',
            display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none' }}>
            Drop to upload into {folder?.path}
          </div>
        )}
      </section>
    </div>
  )
}
