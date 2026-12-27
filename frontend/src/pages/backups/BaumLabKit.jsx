import React, { useEffect, useState } from 'react'
import { API, Field, StatusBadge, ago, apiJson, fmtBytes, fullDate } from './common'

/** BaumLab's own recovery kit. There is no restore button: when it's needed, this page is gone too. */
export default function BaumLabKitCard({ api, destinations, passphraseSet, notify, openRun }) {
  const [status, setStatus] = useState(null)
  const [form, setForm] = useState(null)
  const [archives, setArchives] = useState(null)
  const set = patch => setForm(f => ({ ...f, ...patch }))

  async function load() {
    try {
      const s = await apiJson(api, `${API}/baumlab-kit`)
      setStatus(s)
      // Not set up yet: suggest a scheduled kit, saved only when the user presses Save
      setForm(f => f ?? { destination_id: s.destination_id ?? '', schedule_cron: s.schedule_cron || '',
                          retention_days: s.retention_days, enabled: s.enabled || s.destination_id == null })
    } catch (e) { notify({ ok: false, text: e.message }) }
  }
  useEffect(() => {
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [])

  async function save(e) {
    e.preventDefault()
    try {
      setStatus(await apiJson(api, `${API}/baumlab-kit`, { method: 'PUT', body: JSON.stringify({
        ...form, destination_id: form.destination_id === '' ? null : +form.destination_id,
        retention_days: +form.retention_days, schedule_cron: form.schedule_cron || null }) }))
      setArchives(null)
      notify({ ok: true, text: 'Saved the settings of BaumLab\'s own kit' })
    } catch (err) { notify({ ok: false, text: err.message }) }
  }

  async function start(action, text) {
    try {
      await apiJson(api, `${API}/baumlab-kit/${action}`, { method: 'POST' })
      notify({ ok: true, text: `${text} — result in History` })
      setTimeout(load, 2000)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  if (!status || !form) return null
  const ready = passphraseSet && !status.running && status.destination_id != null
  const picked = destinations.find(d => d.id === +form.destination_id)
  const newest = archives?.[0]?.name ?? 'baumlab_DATE.tar.gz.enc'

  return (
    <div className="card" style={{ borderColor: status.freshness === 'ok' ? 'var(--border)' : 'var(--yellow)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <b style={{ color: 'var(--text)', fontSize: 14 }}>BaumLab itself</b>
        <StatusBadge status={status.running ? 'running' : status.freshness} />
        {status.last_success_at && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>last good {ago(status.last_success_at)}</span>}
        {status.last_verified_at && (
          <span style={{ fontSize: 12, color: status.last_verify_status === 'failed' ? 'var(--red)' : 'var(--text-muted)' }}
            title={status.last_verify_message || ''}>
            {status.last_verify_status === 'failed' ? 'check failed' : 'checked'} {ago(status.last_verified_at)}
          </span>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button className="secondary" disabled={!ready} onClick={() => start('run', 'Backing up BaumLab')}>▶ Back up</button>
          <button className="secondary" disabled={!ready} onClick={() => start('verify', 'Checking the newest kit')}
            title="Download the newest kit and check that BaumLab could be brought back from it">✓ Verify</button>
          <button className="secondary" onClick={() => openRun({ kind: 'baumlab', id: 0 })}>History</button>
        </div>
      </div>
      <p style={{ margin: '8px 0 12px', fontSize: 12, color: 'var(--text-muted)' }}>
        BaumLab's database, vault, settings, icons and keys, encrypted with the recovery passphrase. It brings BaumLab back
        on a new machine without needing a running BaumLab.
      </p>
      <form onSubmit={save} style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <Field label="Destination" style={{ marginBottom: 0 }}>
          <select value={form.destination_id} onChange={e => set({ destination_id: e.target.value })}>
            <option value="">— choose —</option>
            {destinations.map(d => <option key={d.id} value={d.id}>{d.name} ({d.type})</option>)}
          </select>
        </Field>
        <Field label="Schedule (cron)" style={{ marginBottom: 0 }}>
          <input value={form.schedule_cron} style={{ width: 120, fontFamily: 'monospace' }} onChange={e => set({ schedule_cron: e.target.value })} />
        </Field>
        <Field label="Keep (days)" style={{ marginBottom: 0 }}>
          <input type="number" min={0} value={form.retention_days} style={{ width: 80 }} onChange={e => set({ retention_days: e.target.value })} />
        </Field>
        <label style={{ display: 'flex', gap: 6, fontSize: 13, paddingBottom: 8 }}>
          <input type="checkbox" checked={form.enabled} onChange={e => set({ enabled: e.target.checked })} /> Scheduled
        </label>
        <button type="submit">Save</button>
      </form>
      {picked?.type === 'local' && (
        <div style={{ fontSize: 12, color: 'var(--yellow)', marginTop: 8 }}>
          This destination is a folder on BaumLab's own machine. Unless it's a mounted network share, the kit is lost together with BaumLab.
        </div>
      )}
      <div style={{ fontSize: 12, color: 'var(--yellow)', marginTop: 8 }}>
        Keep two things outside BaumLab: the recovery passphrase, and the login for this destination. Without them the kits can't be reached or opened.
      </div>
      <details style={{ marginTop: 12 }} onToggle={e => {
        if (e.target.open && archives === null && status.destination_id != null)
          apiJson(api, `${API}/baumlab-kit/archives`).then(setArchives).catch(err => { setArchives([]); notify({ ok: false, text: err.message }) })
      }}>
        <summary style={{ cursor: 'pointer', fontSize: 13 }}>Kits and how to restore…</summary>
        <div style={{ marginTop: 8, fontSize: 12, color: 'var(--text-muted)' }}>
          <p style={{ margin: '0 0 6px' }}>
            On a Linux machine with Docker and Git, download the kit from the destination, then run:
          </p>
          <pre style={{ background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, padding: 10, margin: '0 0 6px', overflowX: 'auto' }}>
{`git clone ${status.repo_url} /opt/baumlab
sudo /opt/baumlab/restore.sh ${newest}`}
          </pre>
          <p style={{ margin: '0 0 10px' }}>
            To try a kit while this BaumLab keeps running, use another machine and add <code>--paused</code>: the copy then runs no
            backups, alerts or syncs of its own. For a Portainer stack, add <code>--files-only</code>. These steps are also stored next to the kits.
          </p>
          {archives?.length > 0 && (
            <table>
              <thead><tr><th>Kit</th><th>Size</th><th>Date</th></tr></thead>
              <tbody>
                {archives.slice(0, 20).map(a => (
                  <tr key={a.name}>
                    <td style={{ fontFamily: 'monospace' }}>{a.name}</td>
                    <td>{fmtBytes(a.size)}</td>
                    <td>{fullDate(a.modified)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {archives?.length === 0 && <div>No kits at the destination yet.</div>}
        </div>
      </details>
    </div>
  )
}
