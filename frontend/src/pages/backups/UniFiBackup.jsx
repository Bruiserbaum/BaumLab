import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { API, Field, StatusBadge, ago, apiJson, fmtBytes, fullDate } from './common'

const UNIFI_API = `${API}/unifi-backup`

/** The UniFi Network application's settings, fetched through the connection in Settings → UniFi. */
export default function UniFiBackupCard({ api, destinations, passphraseSet, notify, openRun }) {
  const [status, setStatus] = useState(null)
  const [form, setForm] = useState(null)
  const [archives, setArchives] = useState(null)
  const [passphrase, setPassphrase] = useState('')
  const [downloading, setDownloading] = useState(null)
  const set = patch => setForm(f => ({ ...f, ...patch }))

  async function load() {
    try {
      const s = await apiJson(api, UNIFI_API)
      setStatus(s)
      // Not set up yet: suggest a scheduled backup, saved only when the user presses Save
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
      setStatus(await apiJson(api, UNIFI_API, { method: 'PUT', body: JSON.stringify({
        ...form, destination_id: form.destination_id === '' ? null : +form.destination_id,
        retention_days: +form.retention_days, schedule_cron: form.schedule_cron || null }) }))
      setArchives(null)
      notify({ ok: true, text: 'Saved the UniFi backup settings' })
    } catch (err) { notify({ ok: false, text: err.message }) }
  }

  async function runNow() {
    try {
      await apiJson(api, `${UNIFI_API}/run`, { method: 'POST' })
      notify({ ok: true, text: 'Backing up UniFi — result in History' })
      setTimeout(load, 2000)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  async function loadArchives() {
    try { setArchives(await apiJson(api, `${UNIFI_API}/archives`)) }
    catch (e) { setArchives([]); notify({ ok: false, text: e.message }) }
  }

  async function download(filename) {
    setDownloading(filename)
    try {
      const r = await api(`${UNIFI_API}/download`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename, passphrase: passphrase || null }) })
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`)
      const url = URL.createObjectURL(await r.blob())
      Object.assign(document.createElement('a'), { href: url, download: filename.replace('.tar.gz.enc', '.unf') }).click()
      URL.revokeObjectURL(url)
    } catch (e) { notify({ ok: false, text: e.message }) }
    setDownloading(null)
  }

  if (!status || !form) return null
  const ready = passphraseSet && status.configured && !status.running && status.destination_id != null

  return (
    <div className="card">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <b style={{ color: 'var(--text)', fontSize: 14 }}>UniFi console</b>
        <StatusBadge status={status.running ? 'running' : status.freshness} />
        {status.last_success_at && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>last good {ago(status.last_success_at)}</span>}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button className="secondary" disabled={!ready} onClick={runNow}>▶ Back up</button>
          <button className="secondary" onClick={() => openRun({ kind: 'unifi', id: 0 })}>History</button>
        </div>
      </div>
      <p style={{ margin: '8px 0 12px', fontSize: 12, color: 'var(--text-muted)' }}>
        The Network settings of your Dream Machine or controller (VLANs, Wi-Fi, firewall, VPN, adopted devices), encrypted with the
        recovery passphrase. Not included: console accounts, Protect and other apps.
      </p>
      {!status.configured ? (
        <div style={{ fontSize: 13 }}>Connect it first under <Link to="/settings">Settings → UniFi</Link>, with an API key or local account of a full admin.</div>
      ) : (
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
          <Field label="Keep (days)" hint="0 = forever" style={{ marginBottom: 0 }}>
            <input type="number" min={0} value={form.retention_days} style={{ width: 80 }} onChange={e => set({ retention_days: e.target.value })} />
          </Field>
          <label style={{ display: 'flex', gap: 6, fontSize: 13, alignItems: 'center', paddingBottom: 8 }}>
            <input type="checkbox" checked={form.enabled} onChange={e => set({ enabled: e.target.checked })} /> Scheduled
          </label>
          <button type="submit">Save</button>
        </form>
      )}
      {status.destination_id != null && (
        <details style={{ marginTop: 12 }} onToggle={e => { if (e.target.open) loadArchives() }}>
          <summary style={{ cursor: 'pointer', fontSize: 13 }}>Backups and how to restore…</summary>
          <div style={{ marginTop: 8, fontSize: 12, color: 'var(--text-muted)' }}>
            <p style={{ margin: '0 0 10px' }}>
              Download the <code>.unf</code>, then on the new console open <b>Settings → Control Plane → Backups</b>, choose Restore and
              upload it. The new console's Network application must be at least as new as the old one's. The file holds your network's
              passwords, so delete it afterwards. The steps are also stored next to the backups, for when BaumLab is gone.
            </p>
            {archives === null && <div>Listing backups…</div>}
            {archives?.length === 0 && <div>No backups at the destination yet.</div>}
            {archives?.length > 0 && <>
              <Field label="Passphrase" hint="only if the backup was made with an older one">
                <input type="password" value={passphrase} autoComplete="off" style={{ maxWidth: 260 }} onChange={e => setPassphrase(e.target.value)} />
              </Field>
              <table>
                <thead><tr><th>Backup</th><th>Size</th><th>Date</th><th></th></tr></thead>
                <tbody>
                  {archives.slice(0, 20).map(a => (
                    <tr key={a.name}>
                      <td style={{ fontFamily: 'monospace' }}>{a.name}</td>
                      <td>{fmtBytes(a.size)}</td>
                      <td>{fullDate(a.modified)}</td>
                      <td><button className="secondary" disabled={!!downloading} onClick={() => download(a.name)}>
                        {downloading === a.name ? 'Decrypting…' : '⬇ Download .unf'}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>}
          </div>
        </details>
      )}
    </div>
  )
}
