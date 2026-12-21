import React, { useEffect, useRef, useState } from 'react'
import { useAuth } from '../../auth'
import { API, Field, Modal, apiJson } from './common'

export const PROFILES_API = `${API}/ssh/profiles`
const VAR_RE = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g

/** Fill {{variables}} in for a preview (paths aren't shell-quoted, like the backend does for paths). */
export function renderTpl(text, values) {
  return (text || '').replace(VAR_RE, (_, n) => values[n] ?? `{{${n}}}`)
}

const area = { fontFamily: 'monospace', fontSize: 12, background: 'var(--bg2)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, padding: 8, width: '100%', boxSizing: 'border-box' }
const lines = t => (t || '').split('\n').map(s => s.trim()).filter(Boolean)
const blank = { name: '', description: '', variables: [], paths: [], excludes: [], dumps: [], pre_command: '', post_command: '', after_restore: '' }

function ProfileForm({ api, initial, onSaved, onClose, notify }) {
  const readOnly = !!initial?.builtin
  const editing = initial?.id != null && !readOnly
  const [p, setP] = useState({ ...blank, ...initial })
  const [pathsText, setPathsText] = useState((initial?.paths || []).join('\n'))
  const [excludesText, setExcludesText] = useState((initial?.excludes || []).join('\n'))
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const set = patch => setP(x => ({ ...x, ...patch }))
  const setVar = (i, patch) => set({ variables: p.variables.map((v, j) => (j === i ? { ...v, ...patch } : v)) })
  const setDump = (i, patch) => set({ dumps: p.dumps.map((d, j) => (j === i ? { ...d, ...patch } : d)) })

  async function save() {
    setSaving(true); setError('')
    try {
      const body = { ...p, paths: lines(pathsText), excludes: lines(excludesText) }
      const saved = await apiJson(api, editing ? `${PROFILES_API}/${initial.id}` : PROFILES_API, { method: editing ? 'PUT' : 'POST', body: JSON.stringify(body) })
      if (saved.needs_values?.length) notify({ ok: false, text: `Saved ${saved.name}. These backups need values for its new variables: ${saved.needs_values.join(', ')}` })
      else notify({ ok: true, text: `Saved profile ${saved.name}` })
      onSaved(saved)
    } catch (e) { setError(e.message) }
    setSaving(false)
  }

  async function duplicate() {
    try {
      const copy = await apiJson(api, `${PROFILES_API}/${initial.id}/duplicate`, { method: 'POST' })
      notify({ ok: true, text: `Created ${copy.name} — edit it to make it yours` })
      onSaved(copy, true)
    } catch (e) { setError(e.message) }
  }

  const dis = readOnly
  return (
    <Modal title={readOnly ? `${p.name} (built-in)` : editing ? `Edit ${initial.name}` : 'New profile'} onClose={onClose} width={860}>
      {readOnly && (
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 12, display: 'flex', gap: 10, alignItems: 'center' }}>
          <span style={{ flex: 1 }}>Built-in profiles are kept up to date by BaumLab. Duplicate this one to change it.</span>
          <button onClick={duplicate}>Duplicate</button>
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
        <div>
          <Field label="Name"><input disabled={dis} maxLength={80} value={p.name} onChange={e => set({ name: e.target.value })} placeholder="WordPress (multisite)" /></Field>
          <Field label="Description"><input disabled={dis} maxLength={500} value={p.description} onChange={e => set({ description: e.target.value })} placeholder="What this backs up, and anything to know" /></Field>
          <Field label="Variables" hint="each backup fills these in; use them as {{name}}">
            <div>
              {p.variables.map((v, i) => (
                <div key={i} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 6, marginBottom: 6, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 4 }}>
                  <input disabled={dis} value={v.name} placeholder="name (site_root)" onChange={e => setVar(i, { name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') })} style={{ fontFamily: 'monospace', fontSize: 12 }} />
                  <input disabled={dis} value={v.label} placeholder="Label shown on the backup" onChange={e => setVar(i, { label: e.target.value })} />
                  <input disabled={dis || v.secret} value={v.secret ? '' : v.default} placeholder={v.secret ? 'no default for secrets' : 'default value'} onChange={e => setVar(i, { default: e.target.value })} />
                  <input disabled={dis} value={v.hint || ''} placeholder="hint (optional)" onChange={e => setVar(i, { hint: e.target.value })} />
                  <label style={{ fontSize: 12, display: 'flex', gap: 4, alignItems: 'center' }}>
                    <input type="checkbox" disabled={dis} checked={!!v.secret} onChange={e => setVar(i, { secret: e.target.checked, default: '' })} /> Secret (stored encrypted, hidden in logs)
                  </label>
                  {!dis && <button type="button" className="secondary" style={{ padding: '2px 8px', justifySelf: 'end' }} onClick={() => set({ variables: p.variables.filter((_, j) => j !== i) })}>Remove</button>}
                </div>
              ))}
              {!dis && <button type="button" className="secondary" style={{ padding: '3px 10px', fontSize: 12 }}
                onClick={() => set({ variables: [...p.variables, { name: '', label: '', default: '', secret: false, hint: '' }] })}>+ Variable</button>}
            </div>
          </Field>
          <Field label="Paths" hint="one per line, absolute or starting with a {{variable}}">
            <textarea disabled={dis} rows={4} value={pathsText} onChange={e => setPathsText(e.target.value)} placeholder={'{{site_root}}\n/etc/nginx'} style={area} />
          </Field>
          <Field label="Leave out" hint="tar patterns, one per line">
            <textarea disabled={dis} rows={2} value={excludesText} onChange={e => setExcludesText(e.target.value)} placeholder="wp-content/cache" style={area} />
          </Field>
        </div>
        <div>
          <Field label="Database dumps" hint="the command's output is saved as the file; runs first, as root">
            <div>
              {p.dumps.map((d, i) => (
                <div key={i} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 6, marginBottom: 6 }}>
                  <div style={{ display: 'flex', gap: 4, marginBottom: 4 }}>
                    <input disabled={dis} value={d.name} placeholder="file name (app.sql)" onChange={e => setDump(i, { name: e.target.value })} style={{ flex: 1, fontFamily: 'monospace', fontSize: 12 }} />
                    {!dis && <button type="button" className="secondary" style={{ padding: '2px 8px' }} onClick={() => set({ dumps: p.dumps.filter((_, j) => j !== i) })}>✕</button>}
                  </div>
                  <textarea disabled={dis} rows={Math.min(8, Math.max(2, (d.command || '').split('\n').length))} value={d.command} placeholder="mysqldump --single-transaction mydb" onChange={e => setDump(i, { command: e.target.value })} style={area} />
                  <input disabled={dis} value={d.restore_hint || ''} placeholder="how to load it (shown after a restore)" onChange={e => setDump(i, { restore_hint: e.target.value })} style={{ width: '100%', boxSizing: 'border-box', marginTop: 4, fontSize: 12 }} />
                </div>
              ))}
              {!dis && <button type="button" className="secondary" style={{ padding: '3px 10px', fontSize: 12 }}
                onClick={() => set({ dumps: [...p.dumps, { name: '', command: '', restore_hint: '' }] })}>+ Dump</button>}
            </div>
          </Field>
          <Field label="Before backing up" hint="e.g. stop the app; a failure stops the backup">
            <textarea disabled={dis} rows={2} value={p.pre_command || ''} onChange={e => set({ pre_command: e.target.value })} placeholder="cd {{app_dir}} && docker compose stop" style={area} />
          </Field>
          <Field label="Afterwards" hint="always runs if the before-command ran">
            <textarea disabled={dis} rows={2} value={p.post_command || ''} onChange={e => set({ post_command: e.target.value })} placeholder="cd {{app_dir}} && docker compose start" style={area} />
          </Field>
          <Field label="After a restore" hint="when files go back to their original place">
            <textarea disabled={dis} rows={2} value={p.after_restore || ''} onChange={e => set({ after_restore: e.target.value })} placeholder="nginx -t && systemctl reload nginx" style={area} />
          </Field>
          <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
            Commands run as root when the backup uses sudo. In commands, {'{{variables}}'} are inserted already shell-quoted, so write <code>cd {'{{app_dir}}'}</code>, not <code>cd "{'{{app_dir}}'}"</code>.
          </div>
        </div>
      </div>
      {error && <div style={{ color: 'var(--red)', fontSize: 12, margin: '8px 0' }}>{error}</div>}
      {!readOnly && (
        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          <button onClick={save} disabled={saving}>{saving ? 'Saving…' : editing ? 'Save' : 'Create profile'}</button>
          <button className="secondary" onClick={onClose}>Cancel</button>
        </div>
      )}
    </Modal>
  )
}

export default function Profiles({ api, notify, onChanged }) {
  const { isAdmin } = useAuth()
  const [profiles, setProfiles] = useState([])
  const [open, setOpen] = useState(null)       // profile | {} (new)
  const fileRef = useRef(null)

  async function load() {
    try {
      const list = await apiJson(api, PROFILES_API)
      setProfiles(list)
      onChanged?.(list)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }
  useEffect(() => { load() }, [])

  async function exportProfile(p) {
    try {
      const data = await apiJson(api, `${PROFILES_API}/${p.id}/export`)
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      a.download = `${p.name.replace(/[^\w.-]+/g, '_')}.baumlab-profile.json`
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 1000)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  async function importFile(file) {
    try {
      const data = JSON.parse(await file.text())
      if (!data.baumlab_ssh_profile) throw new Error("That file isn't an exported BaumLab backup profile")
      const saved = await apiJson(api, PROFILES_API, { method: 'POST', body: JSON.stringify(data) })
      notify({ ok: true, text: `Imported ${saved.name}` })
      load()
    } catch (e) { notify({ ok: false, text: `Import failed: ${e.message}` }) }
  }

  async function remove(p) {
    if (!confirm(`Delete profile ${p.name}?`)) return
    try { await apiJson(api, `${PROFILES_API}/${p.id}`, { method: 'DELETE' }); load() } catch (e) { notify({ ok: false, text: e.message }) }
  }

  return (
    <div>
      <div className="toolbar">
        <button onClick={() => setOpen({})}>+ New profile</button>
        <button className="secondary" onClick={() => fileRef.current?.click()}>Import…</button>
        <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }}
          onChange={e => { if (e.target.files[0]) importFile(e.target.files[0]); e.target.value = '' }} />
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>A profile is a reusable recipe for one kind of service. Machine backups pick one or more.</span>
      </div>
      <table>
        <thead><tr><th>Profile</th><th>Backs up</th><th>Variables</th><th>Used by</th><th></th></tr></thead>
        <tbody>
          {profiles.map(p => (
            <tr key={p.id}>
              <td>
                <a href="#" onClick={e => { e.preventDefault(); setOpen(p) }} style={{ color: 'var(--text)', fontWeight: 500, textDecoration: 'none' }}>{p.name}</a>
                {p.builtin && <span className="badge badge-gray" style={{ marginLeft: 6 }}>built-in</span>}
                <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{p.description}</div>
              </td>
              <td style={{ fontSize: 12 }}>
                {p.paths.map(x => <div key={x}><code>{x}</code></div>)}
                {p.dumps.map(d => <div key={d.name} style={{ color: 'var(--text-muted)' }}>+ dump {d.name}</div>)}
                {(p.pre_command || p.post_command) && <span className="badge badge-gray">stops / starts</span>}
              </td>
              <td style={{ fontSize: 12 }}>{p.variables.map(v => <div key={v.name}><code>{`{{${v.name}}}`}</code>{v.secret && ' 🔒'}</div>)}</td>
              <td style={{ fontSize: 12 }}>{p.used_by.join(', ') || <span style={{ color: 'var(--text-muted)' }}>—</span>}</td>
              <td>
                <div style={{ display: 'flex', gap: 4, justifyContent: 'flex-end' }}>
                  <button className="secondary" onClick={() => setOpen(p)}>{p.builtin ? 'View' : '✎'}</button>
                  <button className="secondary" title="Duplicate" onClick={async () => {
                    try { await apiJson(api, `${PROFILES_API}/${p.id}/duplicate`, { method: 'POST' }); load() } catch (e) { notify({ ok: false, text: e.message }) }
                  }}>⧉</button>
                  {isAdmin && <button className="secondary" title="Export as a file to share or keep" onClick={() => exportProfile(p)}>⇩</button>}
                  {!p.builtin && <button className="secondary" style={{ color: 'var(--red)' }} disabled={p.used_by.length > 0}
                    title={p.used_by.length ? 'In use' : 'Delete'} onClick={() => remove(p)}>✕</button>}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {open && <ProfileForm api={api} initial={open} notify={notify} onClose={() => setOpen(null)}
        onSaved={(saved, reopen) => { load(); setOpen(reopen ? saved : null) }} />}
    </div>
  )
}
