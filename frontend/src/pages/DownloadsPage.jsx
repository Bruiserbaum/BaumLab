import React, { useCallback, useEffect, useState } from 'react'
import { useApi } from '../auth'

function size(bytes) {
  if (!bytes) return ''
  const mb = bytes / 1024 / 1024
  return mb >= 1 ? `${mb.toFixed(mb >= 10 ? 0 : 1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function date(iso) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : ''
}

function Notes({ text }) {
  const [open, setOpen] = useState(false)
  if (!text?.trim()) return null
  return (
    <div style={{ marginTop: 10 }}>
      <a href="#" style={{ fontSize: 12 }} onClick={e => { e.preventDefault(); setOpen(o => !o) }}>
        {open ? '▾ Hide release notes' : '▸ Release notes'}
      </a>
      {open && (
        <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, lineHeight: 1.5, maxHeight: 280, overflow: 'auto',
          background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, padding: 10, marginTop: 6,
          fontFamily: 'inherit', color: 'var(--text-muted)' }}>{text.trim()}</pre>
      )}
    </div>
  )
}

function OtherFiles({ app }) {
  const others = app.assets.filter(a => a.url !== app.installer?.url)
  if (!others.length) return null
  return (
    <div style={{ marginTop: 8, fontSize: 12, color: 'var(--text-muted)' }}>
      Other files:{' '}
      {others.map((a, i) => (
        <span key={a.url}>{i > 0 && ' · '}<a href={a.url}>{a.name}</a> {size(a.size) && `(${size(a.size)})`}</span>
      ))}
    </div>
  )
}

function DownloadButton({ app, big }) {
  if (!app.installer) {
    return (
      <span style={{ fontSize: 12, color: app.error ? 'var(--yellow)' : 'var(--text-muted)' }}>
        {app.error || 'No installer in the latest release'}
      </span>
    )
  }
  const sha = app.installer.sha256
  return (
    <a href={app.installer.url} title={`${app.installer.name}${sha ? `\nSHA-256 ${sha}` : ''}`}
      style={{ display: 'inline-block', textDecoration: 'none', background: 'var(--accent)', color: '#fff',
        borderRadius: 6, fontWeight: 600, whiteSpace: 'nowrap',
        fontSize: big ? 15 : 13, padding: big ? '10px 18px' : '6px 12px' }}>
      ⬇ Download{app.version ? ` v${app.version}` : ''}{size(app.installer.size) && ` · ${size(app.installer.size)}`}
    </a>
  )
}

function Meta({ app }) {
  return (
    <div style={{ fontSize: 12, color: 'var(--text-muted)', display: 'flex', gap: 10, flexWrap: 'wrap' }}>
      {app.version && <span className="badge badge-green">v{app.version}</span>}
      {app.published_at && <span>Released {date(app.published_at)}</span>}
      <a href={app.release_url || app.repo_url} target="_blank" rel="noreferrer">GitHub ↗</a>
    </div>
  )
}

export default function DownloadsPage() {
  const api = useApi()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async (refresh = false) => {
    setBusy(true)
    try {
      const r = await api(`/api/downloads${refresh ? '?refresh=true' : ''}`)
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      setData(await r.json())
      setError('')
    } catch (e) {
      setError(`Could not load downloads: ${e.message}`)
    }
    setBusy(false)
  }, [api])

  useEffect(() => { load() }, [load])

  const suite = data?.suite

  return (
    <div>
      <h1>Downloads</h1>
      <p style={{ color: 'var(--text-muted)', marginTop: -6 }}>
        Windows installers for the Baum apps, straight from their latest GitHub releases.
      </p>

      <div className="toolbar">
        <button className="secondary" disabled={busy} onClick={() => load(true)}>{busy ? 'Checking…' : 'Check GitHub again'}</button>
        {data?.checked_at && (
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            Checked {new Date(data.checked_at * 1000).toLocaleTimeString()}
          </span>
        )}
      </div>

      {error && <div style={{ color: 'var(--red)', marginBottom: 12 }}>{error}</div>}
      {!data && !error && <div style={{ color: 'var(--text-muted)' }}>Loading…</div>}

      {suite && (
        <div className="card" style={{ borderColor: '#1f6feb', marginBottom: 20, padding: 20 }}>
          <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start', flexWrap: 'wrap' }}>
            <div style={{ flex: '1 1 340px' }}>
              <div style={{ fontSize: 11, fontWeight: 600, letterSpacing: '0.5px', textTransform: 'uppercase', color: '#58a6ff' }}>
                Recommended
              </div>
              <h2 style={{ margin: '4px 0 6px' }}>{suite.name}</h2>
              <Meta app={suite} />
              <p style={{ margin: '10px 0 0', lineHeight: 1.5 }}>{suite.description}</p>
              <p style={{ margin: '6px 0 0', fontSize: 12, color: 'var(--text-muted)' }}>
                Windows 10 21H1 or later, x64. Installs or updates any of the {data.apps.length} apps below.
              </p>
            </div>
            <div style={{ alignSelf: 'center' }}><DownloadButton app={suite} big /></div>
          </div>
          <OtherFiles app={suite} />
          <Notes text={suite.notes} />
        </div>
      )}

      {data && (
        <>
          <h3 style={{ marginBottom: 10 }}>Individual apps</h3>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 12 }}>
            {data.apps.map(app => (
              <div key={app.repo} className="card" style={{ margin: 0, display: 'flex', flexDirection: 'column' }}>
                <div style={{ fontWeight: 600, fontSize: 15, marginBottom: 4 }}>{app.name}</div>
                <Meta app={app} />
                <div style={{ fontSize: 13, lineHeight: 1.45, margin: '8px 0 12px', flex: 1 }}>{app.description}</div>
                <div><DownloadButton app={app} /></div>
                <OtherFiles app={app} />
                <Notes text={app.notes} />
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
