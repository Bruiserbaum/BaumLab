import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { API, CRON_PRESETS, Field, Modal, ServicePicker, StatusBadge, ago, apiJson, fmtBytes, fullDate } from './common'
import Profiles, { PROFILES_API, renderTpl } from './Profiles'

const SSH_API = `${API}/ssh`
const MASK = '••••••••'

const blank = {
  name: '', host_id: '', profiles: [], paths: [], excludes: [], use_sudo: true, pre_command: '', post_command: '',
  system_info: true, encrypt: true, destination_id: '', schedule_cron: '15 3 * * *', retention_days: 30, enabled: true, service_ids: [],
}
const lines = text => text.split('\n').map(s => s.trim()).filter(Boolean)

/** One profile picked on a backup: its variables to fill in, and what it will add. */
function ProfileCard({ profile, entry, onChange, onRemove }) {
  if (!profile) {
    return <div className="card" style={{ margin: '0 0 8px', padding: 10, fontSize: 12, borderColor: 'var(--red)' }}>
      A profile this backup used was deleted. <button type="button" className="secondary" style={{ padding: '1px 8px' }} onClick={onRemove}>Remove</button></div>
  }
  const values = Object.fromEntries(profile.variables.map(v => [v.name, v.secret ? `<${v.name}>` : (entry.vars[v.name] ?? v.default)]))
  return (
    <div className="card" style={{ margin: '0 0 8px', padding: 10 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
        <strong style={{ fontSize: 13, flex: 1 }}>{profile.name}</strong>
        <button type="button" className="secondary" style={{ padding: '1px 8px', fontSize: 11 }} onClick={onRemove}>Remove</button>
      </div>
      {profile.description && <div style={{ fontSize: 11, color: 'var(--text-muted)', margin: '2px 0 6px' }}>{profile.description}</div>}
      {profile.variables.map(v => (
        <Field key={v.name} label={v.label} hint={v.hint} style={{ marginBottom: 6 }}>
          <input type={v.secret ? 'password' : 'text'} autoComplete="new-password" required
            value={entry.vars[v.name] ?? (v.secret ? '' : v.default)} placeholder={v.secret ? 'secret — stored encrypted' : v.default}
            title={v.secret && entry.vars[v.name] === MASK ? 'Saved — type to replace it' : undefined}
            onChange={e => onChange({ ...entry.vars, [v.name]: e.target.value })}
            style={{ fontFamily: v.secret ? undefined : 'monospace', fontSize: 12 }} />
        </Field>
      ))}
      <div style={{ fontSize: 11, color: 'var(--text-muted)', lineHeight: 1.6 }}>
        {profile.paths.map(p => <div key={p}>📁 <code>{renderTpl(p, values)}</code></div>)}
        {profile.dumps.map(d => <div key={d.name}>🛢 dump → {d.name}</div>)}
        {profile.pre_command && <div title={renderTpl(profile.pre_command, values)}>⏸ runs a before-command (stops something)</div>}
        {profile.after_restore && <div title={renderTpl(profile.after_restore, values)}>↻ after a restore: <code>{renderTpl(profile.after_restore, values).split('\n')[0]}</code></div>}
      </div>
    </div>
  )
}

/** Paths a backup will archive, with variables filled in — for the Check paths button. */
function resolvedPaths(form, profiles, extra) {
  const out = []
  for (const e of form.profiles) {
    const p = profiles.find(x => x.id === e.profile_id)
    if (!p) continue
    const values = Object.fromEntries(p.variables.map(v => [v.name, e.vars[v.name] ?? v.default]))
    for (const t of p.paths) out.push(renderTpl(t, values))
  }
  return [...new Set([...out, ...extra])].filter(x => !x.includes('{{'))
}

/** "Find it for me": what a look at the machine turned up, each with a button that fills the form in. */
function Found({ result, onUse }) {
  const box = { fontSize: 12, border: '1px solid var(--border)', borderRadius: 6, padding: 8, marginBottom: 10 }
  if (result.error) return <div style={{ color: 'var(--red)', fontSize: 12, marginBottom: 10 }}>{result.error}</div>
  return (
    <div style={box}>
      {result.found.map((f, i) => (
        <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', marginBottom: 6 }}>
          <div style={{ flex: 1 }}><strong>{f.title}</strong><div style={{ color: 'var(--text-muted)' }}>{f.detail}</div></div>
          <button type="button" style={{ padding: '2px 10px', fontSize: 12 }} onClick={() => onUse(f)}>Use this</button>
        </div>
      ))}
      {result.found.length === 0 && <div style={{ marginBottom: 6 }}>No nginx found on {result.host}. Check that this is the machine the proxy really runs on.</div>}
      {result.notes.map((n, i) => <div key={i} style={{ color: 'var(--text-muted)' }}>{n}</div>)}
      <div style={{ color: 'var(--text-muted)', marginTop: 4 }}>
        {result.host}{result.listening && <> · web ports: {result.listening.join(', ') || 'nothing is listening on 80, 81 or 443'}</>}
      </div>
    </div>
  )
}

function MachineForm({ api, initial, hosts, profiles, destinations, services, passphraseSet, onSaved, onCancel, notify }) {
  const [form, setForm] = useState({ ...blank, destination_id: destinations[0]?.id ?? '', host_id: hosts[0]?.id ?? '', ...initial,
    profiles: (initial?.profiles || []).map(e => ({ profile_id: e.profile_id, vars: { ...e.vars } })) })
  const [pathsText, setPathsText] = useState((initial?.paths || []).join('\n'))
  const [excludesText, setExcludesText] = useState((initial?.excludes || []).join('\n'))
  const [check, setCheck] = useState(null)     // result | {error} | 'running'
  const [finding, setFinding] = useState(null) // result | {error} | 'running'
  const [saving, setSaving] = useState(false)
  const editing = initial?.id != null
  const set = patch => setForm(f => ({ ...f, ...patch }))
  const host = hosts.find(h => h.id === Number(form.host_id))

  const addPath = p => {
    const have = lines(pathsText)
    if (!have.includes(p)) setPathsText([...have, p].join('\n'))
    setCheck(null)
  }

  const addProfile = id => {
    const p = profiles.find(x => x.id === id)
    if (!p) return
    set({ profiles: [...form.profiles, { profile_id: id, vars: Object.fromEntries(p.variables.map(v => [v.name, v.secret ? '' : v.default])) }] })
    if (!form.name && host) set({ name: `${host.name} ${p.name.replace(/\s*\(.*\)$/, '')}` })
    setCheck(null)
  }
  const setEntry = (i, vars) => { set({ profiles: form.profiles.map((e, j) => (j === i ? { ...e, vars } : e)) }); setCheck(null) }
  const allPaths = resolvedPaths(form, profiles, lines(pathsText))

  async function runFind() {
    setFinding('running')
    try {
      setFinding(await apiJson(api, `${SSH_API}/detect`, {
        method: 'POST', body: JSON.stringify({ host_id: Number(form.host_id), use_sudo: form.use_sudo }),
      }))
    } catch (e) { setFinding({ error: e.message }) }
  }

  function useFound(f) {
    const p = f.profile_key && profiles.find(x => x.builtin && x.key === f.profile_key)
    const patch = { name: form.name || `${host?.name ?? ''} proxy`.trim() }
    if (p) {
      const entry = { profile_id: p.id, vars: { ...Object.fromEntries(p.variables.map(v => [v.name, v.secret ? '' : v.default])), ...f.vars } }
      patch.profiles = [...form.profiles.filter(e => e.profile_id !== p.id), entry]
    }
    if (f.pre_command) patch.pre_command = f.pre_command
    if (f.post_command) patch.post_command = f.post_command
    set(patch)
    setPathsText([...new Set([...lines(pathsText), ...f.paths])].join('\n'))
    setFinding(null)
    setCheck(null)
  }

  async function runCheck() {
    setCheck('running')
    try {
      setCheck(await apiJson(api, `${SSH_API}/check`, {
        method: 'POST', body: JSON.stringify({ host_id: Number(form.host_id), paths: allPaths, use_sudo: form.use_sudo }),
      }))
    } catch (e) { setCheck({ error: e.message }) }
  }

  async function save(e) {
    e.preventDefault()
    setSaving(true)
    try {
      const body = {
        ...form, host_id: Number(form.host_id), destination_id: Number(form.destination_id),
        retention_days: Number(form.retention_days), paths: lines(pathsText), excludes: lines(excludesText),
        profiles: form.profiles.map(e => ({ profile_id: e.profile_id, vars: Object.fromEntries(Object.entries(e.vars).map(([k, v]) => [k, String(v ?? '')])) })),
        schedule_cron: form.schedule_cron || null,
      }
      const saved = await apiJson(api, editing ? `${SSH_API}/${initial.id}` : SSH_API, { method: editing ? 'PUT' : 'POST', body: JSON.stringify(body) })
      onSaved(saved)
    } catch (err) {
      notify({ ok: false, text: err.message })
    }
    setSaving(false)
  }

  if (destinations.length === 0) return <div className="card" style={{ color: 'var(--text-muted)' }}>Add a destination first (Destinations tab).</div>
  if (hosts.length === 0) {
    return (
      <div className="card" style={{ fontSize: 13 }}>
        Machine backups connect with the SSH hosts from the <Link to="/terminal">Terminal</Link> page, so the login stays in the vault.
        Add the machine there first (address, user, password or key), then come back.
        <div style={{ marginTop: 8 }}><button className="secondary" onClick={onCancel}>Close</button></div>
      </div>
    )
  }

  const sizeTotal = check?.paths?.reduce((n, p) => n + (p.size || 0), 0)

  return (
    <form className="card" onSubmit={save}>
      <h2 style={{ marginTop: 0, fontSize: 15, color: 'var(--text)' }}>{editing ? `Edit ${initial.name}` : 'New machine backup'}</h2>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 16 }}>
        <div>
          <Field label="Name"><input required maxLength={80} value={form.name} onChange={e => set({ name: e.target.value })} placeholder="proxy nginx" /></Field>
          <Field label="Machine" hint="an SSH host from the Terminal page">
            <select required value={form.host_id} onChange={e => { set({ host_id: e.target.value }); setCheck(null); setFinding(null) }}>
              {hosts.map(h => <option key={h.id} value={h.id}>{h.name} — {h.username}@{h.address}{h.has_login ? '' : ' (no login saved!)'}</option>)}
            </select>
          </Field>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10 }}>
            <button type="button" className="secondary" disabled={finding === 'running' || !form.host_id} onClick={runFind} style={{ whiteSpace: 'nowrap' }}>
              {finding === 'running' ? 'Looking…' : 'Find my proxy'}
            </button>
            <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Looks on the machine for nginx or Nginx Proxy Manager and fills in what to back up. Changes nothing there.</span>
          </div>
          {finding && finding !== 'running' && <Found result={finding} onUse={useFound} />}
          <Field label="What runs on it" hint="service profiles: paths, database dumps, stop/start">
            <div>
              {form.profiles.map((e, i) => (
                <ProfileCard key={e.profile_id} profile={profiles.find(p => p.id === e.profile_id)} entry={e}
                  onChange={vars => setEntry(i, vars)}
                  onRemove={() => { set({ profiles: form.profiles.filter((_, j) => j !== i) }); setCheck(null) }} />
              ))}
              <select value="" onChange={e => e.target.value && addProfile(Number(e.target.value))} style={{ width: '100%' }}>
                <option value="">{form.profiles.length ? '+ Add another profile…' : '+ Add a profile (nginx, WordPress…)'}</option>
                {profiles.filter(p => !form.profiles.some(e => e.profile_id === p.id)).map(p => (
                  <option key={p.id} value={p.id}>{p.name}{p.builtin ? '' : ' (yours)'}</option>
                ))}
              </select>
            </div>
          </Field>
          <Field label="Extra paths" hint="optional, one per line">
            <textarea rows={3} value={pathsText} onChange={e => { setPathsText(e.target.value); setCheck(null) }}
              placeholder={'/opt/scripts\n/home/me/.config/something'}
              style={{ fontFamily: 'monospace', fontSize: 12, background: 'var(--bg2)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, padding: 8 }} />
          </Field>
          {host && (
            <div style={{ marginTop: -6, marginBottom: 10 }}>
              <button type="button" className="secondary" style={{ padding: '2px 8px', fontSize: 11 }}
                onClick={() => addPath(host.username === 'root' ? '/root' : `/home/${host.username}`)}>+ {host.username}'s home folder</button>
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10 }}>
            <button type="button" className="secondary" disabled={check === 'running' || !allPaths.length || !form.host_id} onClick={runCheck}>
              {check === 'running' ? 'Connecting…' : 'Check paths'}
            </button>
            <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Connects now and checks each path exists, and how big it is.</span>
          </div>
          {check?.error && <div style={{ color: 'var(--red)', fontSize: 12, marginBottom: 10 }}>{check.error}</div>}
          {check?.paths && (
            <div style={{ fontSize: 12, border: '1px solid var(--border)', borderRadius: 6, padding: 8, marginBottom: 10 }}>
              {check.paths.map(p => (
                <div key={p.path} style={{ display: 'flex', gap: 8 }}>
                  <span style={{ color: p.exists ? 'var(--green)' : 'var(--red)' }}>{p.exists ? '✓' : '✗'}</span>
                  <code style={{ flex: 1 }}>{p.path}</code>
                  <span style={{ color: 'var(--text-muted)' }}>{p.exists ? fmtBytes(p.size) : 'not found'}</span>
                </div>
              ))}
              <div style={{ color: 'var(--text-muted)', marginTop: 6 }}>
                {check.host} · {check.sudo === 'none' ? (form.use_sudo ? 'already root' : 'no sudo') : check.sudo === 'nopasswd' ? 'sudo OK' : 'sudo with the login password'}
                {' · '}{check.tar}{sizeTotal ? ` · about ${fmtBytes(sizeTotal)} before compression` : ''}
              </div>
            </div>
          )}
          <Field label="Leave out" hint="tar patterns, one per line">
            <textarea rows={2} value={excludesText} onChange={e => setExcludesText(e.target.value)} placeholder={'*.log\nnode_modules'}
              style={{ fontFamily: 'monospace', fontSize: 12, background: 'var(--bg2)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, padding: 8 }} />
          </Field>
        </div>

        <div>
          <label style={{ display: 'flex', gap: 6, fontSize: 13, alignItems: 'flex-start', marginBottom: 12 }}>
            <input type="checkbox" checked={form.use_sudo} onChange={e => { set({ use_sudo: e.target.checked }); setCheck(null) }} />
            <span>Use sudo to read root-owned files
              <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>Passwordless sudo if allowed, otherwise the SSH password (hosts that sign in with a key need passwordless sudo).</div></span>
          </label>
          <Field label="Extra before-command" hint="optional; runs after the profiles' own">
            <input value={form.pre_command || ''} onChange={e => set({ pre_command: e.target.value })} placeholder="e.g. systemctl stop myapp" style={{ fontFamily: 'monospace', fontSize: 12 }} />
          </Field>
          <Field label="Extra after-command" hint="runs before the profiles' own">
            <input value={form.post_command || ''} onChange={e => set({ post_command: e.target.value })} placeholder="e.g. systemctl start myapp" style={{ fontFamily: 'monospace', fontSize: 12 }} />
          </Field>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: -6, marginBottom: 12 }}>
            Order: database dumps first (services still up), then before-commands, the copy, and after-commands in reverse order.
            Something you'd repeat on another machine? Make it a profile (Profiles button above the list).
          </div>
          <label style={{ display: 'flex', gap: 6, fontSize: 13, alignItems: 'flex-start', marginBottom: 12 }}>
            <input type="checkbox" checked={form.system_info} onChange={e => set({ system_info: e.target.checked })} />
            <span>Also save system info
              <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>OS version, installed packages, enabled services, crontab, network, disks: what you'd need to rebuild the box.</div></span>
          </label>
        </div>

        <div>
          <Field label="Destination">
            <select required value={form.destination_id} onChange={e => set({ destination_id: e.target.value })}>
              {destinations.map(d => <option key={d.id} value={d.id}>{d.name} ({d.type})</option>)}
            </select>
          </Field>
          <Field label="Schedule (cron)" hint="blank = manual only">
            <div style={{ display: 'flex', gap: 6 }}>
              <select value={CRON_PRESETS.some(([c]) => c === form.schedule_cron) ? form.schedule_cron : ''}
                onChange={e => e.target.value && set({ schedule_cron: e.target.value })}>
                <option value="">Custom…</option>
                {CRON_PRESETS.map(([c, label]) => <option key={c} value={c}>{label}</option>)}
              </select>
              <input value={form.schedule_cron || ''} style={{ width: 120, fontFamily: 'monospace' }} onChange={e => set({ schedule_cron: e.target.value })} />
            </div>
          </Field>
          <Field label="Keep archives for (days)" hint="0 = forever">
            <input type="number" min={0} value={form.retention_days} style={{ width: 100 }} onChange={e => set({ retention_days: e.target.value })} />
          </Field>
          <label style={{ display: 'flex', gap: 6, fontSize: 13, alignItems: 'flex-start', marginBottom: 12 }}>
            <input type="checkbox" checked={form.encrypt} onChange={e => set({ encrypt: e.target.checked })} />
            <span>Encrypt with the recovery passphrase
              <div style={{ fontSize: 11, color: form.encrypt && passphraseSet ? 'var(--text-muted)' : 'var(--red)' }}>
                {!form.encrypt ? 'Anyone who can open the destination can read the files, including private keys and passwords.'
                  : passphraseSet === false ? 'No recovery passphrase is set yet: set one under Recovery kits first.'
                  : 'Sealed before it leaves BaumLab. Without the passphrase the backup can\'t be opened.'}
              </div></span>
          </label>
          <label style={{ display: 'flex', gap: 6, fontSize: 13, alignItems: 'center', marginBottom: 12 }}>
            <input type="checkbox" checked={form.enabled} onChange={e => set({ enabled: e.target.checked })} /> Enabled (runs on schedule)
          </label>
        </div>
      </div>
      <Field label="Protects these services">
        <ServicePicker services={services} value={form.service_ids} onChange={ids => set({ service_ids: ids })} />
      </Field>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : editing ? 'Save' : 'Create backup'}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}

function RestoreMachine({ api, backup, hosts, onClose, notify }) {
  const [archives, setArchives] = useState(null)
  const [error, setError] = useState('')
  const [chosen, setChosen] = useState('')
  const [target, setTarget] = useState('folder')
  const [folder, setFolder] = useState('/tmp/baumlab-restore')
  const [runCommands, setRunCommands] = useState(true)
  const [hostId, setHostId] = useState(backup.host_id)
  const [passphrase, setPassphrase] = useState('')
  const host = hosts.find(h => h.id === Number(hostId)) ?? backup.host
  const elsewhere = Number(hostId) !== backup.host_id

  useEffect(() => {
    apiJson(api, `${SSH_API}/${backup.id}/archives`)
      .then(list => { setArchives(list); setChosen(list[0]?.name ?? '') })
      .catch(e => setError(e.message))
  }, [])

  async function restore() {
    const where = target === 'original' ? 'their original locations (existing files are OVERWRITTEN)' : folder
    if (!confirm(`Restore ${backup.name} from ${chosen} onto ${host?.name} (${host?.address})?\n\nFiles go to ${where}.`)) return
    try {
      const r = await apiJson(api, `${SSH_API}/${backup.id}/restore`, {
        method: 'POST', body: JSON.stringify({ filename: chosen, target, folder, run_commands: runCommands, host_id: Number(hostId), passphrase: passphrase || null }),
      })
      notify({ ok: true, text: `Restore of ${backup.name} into ${r.target} started — follow it in History` })
      onClose()
    } catch (e) { setError(e.message) }
  }

  return (
    <Modal title={`Restore ${backup.name}`} onClose={onClose}>
      {error && <div style={{ color: 'var(--red)', fontSize: 12, marginBottom: 8 }}>{error}</div>}
      {!archives && !error && <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>Listing archives…</div>}
      {archives && archives.length === 0 && <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>No archives found for this backup yet.</div>}
      {archives && archives.length > 0 && <>
        <div style={{ maxHeight: 220, overflowY: 'auto', marginBottom: 12 }}>
          <table>
            <thead><tr><th></th><th>Archive</th><th>Size</th><th>Date</th></tr></thead>
            <tbody>
              {archives.map(a => (
                <tr key={a.name} onClick={() => setChosen(a.name)} style={{ cursor: 'pointer' }}>
                  <td><input type="radio" checked={chosen === a.name} onChange={() => setChosen(a.name)} /></td>
                  <td style={{ fontFamily: 'monospace', fontSize: 12 }}>{a.name}</td>
                  <td>{fmtBytes(a.size)}</td>
                  <td style={{ fontSize: 12 }}>{fullDate(a.modified)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Field label="Restore onto" hint="an SSH host from the Terminal page">
          <select value={hostId} onChange={e => setHostId(e.target.value)}>
            {!hosts.some(h => h.id === backup.host_id) && <option value={backup.host_id}>(the original machine's SSH host was deleted)</option>}
            {hosts.map(h => <option key={h.id} value={h.id}>{h.name} — {h.address}{h.id === backup.host_id ? ' (the machine it was made from)' : ''}</option>)}
          </select>
        </Field>
        {elsewhere && (
          <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '-4px 0 10px' }}>
            Install the same software on {host?.name} first, in the same way. Then restore to the original places: the files go in and the service is restarted.
          </div>
        )}
        {chosen.endsWith('.enc') && (
          <Field label="Passphrase" hint="only if this backup was made with an older recovery passphrase">
            <input type="password" autoComplete="new-password" value={passphrase} onChange={e => setPassphrase(e.target.value)} />
          </Field>
        )}
        <label style={{ display: 'flex', gap: 6, fontSize: 13, marginBottom: 6, alignItems: 'center' }}>
          <input type="radio" checked={target === 'folder'} onChange={() => setTarget('folder')} />
          Into a folder on {host?.address}, to compare or copy from:
          <input value={folder} onChange={e => setFolder(e.target.value)} disabled={target !== 'folder'} style={{ fontFamily: 'monospace', fontSize: 12, flex: 1 }} />
        </label>
        <label style={{ display: 'flex', gap: 6, fontSize: 13, marginBottom: 6 }}>
          <input type="radio" checked={target === 'original'} onChange={() => setTarget('original')} />
          <span>Back where they came from <span style={{ color: 'var(--red)' }}>(overwrites the current files)</span></span>
        </label>
        {target === 'original' && (
          <label style={{ display: 'flex', gap: 6, fontSize: 13, marginBottom: 6, marginLeft: 22 }}>
            <input type="checkbox" checked={runCommands} onChange={e => setRunCommands(e.target.checked)} /> Run the restart commands that go with it (recommended)
          </label>
        )}
        <div style={{ fontSize: 11, color: 'var(--text-muted)', margin: '8px 0 12px' }}>
          Only the backed-up files are restored. System info in the archive is for reference.
        </div>
        <button onClick={restore} disabled={!chosen} style={target === 'original' ? { background: 'var(--red)' } : undefined}>Restore</button>
      </>}
    </Modal>
  )
}

/** Whether a backup looks like Nginx Proxy Manager, whose files its official Docker image can run on. */
const isNpm = (b, profiles) => b.paths.some(p => p === '/data' || /npm|proxy/i.test(p)) || /docker stop .*(npm|proxy)/i.test(b.pre_command || '')
  || b.profiles.some(e => profiles.find(p => p.id === e.profile_id)?.key?.startsWith('nginx-proxy-manager'))

function DeployProxy({ api, backup, current, onClose, notify }) {
  const [archives, setArchives] = useState(null)
  const [sources, setSources] = useState(null)
  const [error, setError] = useState('')
  const [form, setForm] = useState({ filename: '', host: '', http_port: 8080, https_port: 8443, admin_port: 8181,
                                     replace: !!current, version: '', passphrase: '' })
  const set = patch => setForm(f => ({ ...f, ...patch }))

  useEffect(() => {
    apiJson(api, `${SSH_API}/${backup.id}/archives`).then(list => { setArchives(list); set({ filename: list[0]?.name ?? '' }) }).catch(e => setError(e.message))
    apiJson(api, `${API}/kits/sources`).then(setSources).catch(e => setError(e.message))
  }, [])
  const hosts = (sources ?? []).flatMap(s => s.endpoints.map(ep => ({ connection: s.connection, ...ep })))

  async function submit(e) {
    e.preventDefault()
    const h = hosts[+form.host]
    try {
      await apiJson(api, `${SSH_API}/${backup.id}/proxy-copy`, { method: 'POST', body: JSON.stringify({
        filename: form.filename, connection: h.connection, endpoint_id: h.id, endpoint_name: h.name,
        http_port: +form.http_port, https_port: +form.https_port, admin_port: +form.admin_port,
        replace: form.replace, version: form.version || null, passphrase: form.passphrase || null }) })
      notify({ ok: true, text: 'Deploying the proxy as a container. Follow it in History' })
      onClose()
    } catch (err) { setError(err.message) }
  }

  const port = (key, label) => (
    <Field label={label}><input type="number" min={1} max={65535} required value={form[key]} style={{ width: 100 }} onChange={e => set({ [key]: e.target.value })} /></Field>
  )
  return (
    <Modal title={`Deploy ${backup.name} as Docker`} onClose={onClose}>
      <p style={{ margin: '0 0 10px', fontSize: 12, color: 'var(--text-muted)' }}>
        Runs this backup as the official Nginx Proxy Manager container on a Docker host. The real proxy isn't touched and keeps
        all traffic. The container holds your certificates' private keys and would also try to renew the certificates, so remove
        it when you're done testing.
      </p>
      {error && <div style={{ color: 'var(--red)', fontSize: 12, marginBottom: 8 }}>{error}</div>}
      <form onSubmit={submit}>
        <Field label="Backup">
          <select required value={form.filename} onChange={e => set({ filename: e.target.value })}>
            {!archives && <option value="">Looking…</option>}
            {archives?.length === 0 && <option value="">No archives yet: run the backup first</option>}
            {archives?.map(a => <option key={a.name} value={a.name}>{fullDate(a.modified)} ({fmtBytes(a.size)})</option>)}
          </select>
        </Field>
        <Field label="Docker host">
          <select required value={form.host} onChange={e => set({ host: e.target.value })}>
            <option value="">{sources ? '— choose —' : 'Looking…'}</option>
            {hosts.map((h, i) => <option key={i} value={i}>{h.connection} / {h.name}</option>)}
          </select>
        </Field>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          {port('http_port', 'HTTP port')}{port('https_port', 'HTTPS port')}{port('admin_port', 'Admin page port')}
        </div>
        <div style={{ fontSize: 11, color: 'var(--text-muted)', margin: '-4px 0 10px' }}>To replace a proxy that died, use 80, 443 and 81.</div>
        <Field label="Version" hint="blank = the version that was backed up">
          <input value={form.version} placeholder="like 2.12.6" style={{ width: 120 }} onChange={e => set({ version: e.target.value })} />
        </Field>
        {form.filename.endsWith('.enc') && (
          <Field label="Passphrase" hint="only if this backup was made with an older recovery passphrase">
            <input type="password" autoComplete="new-password" value={form.passphrase} onChange={e => set({ passphrase: e.target.value })} />
          </Field>
        )}
        <label style={{ display: 'flex', gap: 6, fontSize: 13, marginBottom: 10 }}>
          <input type="checkbox" checked={form.replace} onChange={e => set({ replace: e.target.checked })} /> Replace a copy that's already on that host
        </label>
        <button type="submit" disabled={!form.filename || form.host === ''}>Deploy</button>
      </form>
    </Modal>
  )
}

export default function Machines({ api, destinations, services, notify, openRun }) {
  const [backups, setBackups] = useState([])
  const [hosts, setHosts] = useState([])
  const [profiles, setProfiles] = useState([])
  const [passphraseSet, setPassphraseSet] = useState(null)
  const [view, setView] = useState('backups')     // backups | profiles
  const [editing, setEditing] = useState(null)
  const [restoring, setRestoring] = useState(null)
  const [deploying, setDeploying] = useState(null)
  const [proxyCopy, setProxyCopy] = useState(null)   // {copy, running}

  async function load() {
    try { setBackups(await apiJson(api, SSH_API)) } catch (e) { notify({ ok: false, text: e.message }) }
    apiJson(api, `${SSH_API}/proxy-copy`).then(setProxyCopy).catch(() => {})
  }
  useEffect(() => {
    load()
    apiJson(api, `${SSH_API}/hosts`).then(setHosts).catch(() => {})
    apiJson(api, PROFILES_API).then(setProfiles).catch(() => {})
    apiJson(api, `${API}/passphrase`).then(s => setPassphraseSet(s.set)).catch(() => {})
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [])

  async function runNow(b) {
    try {
      await apiJson(api, `${SSH_API}/${b.id}/run`, { method: 'POST' })
      notify({ ok: true, text: `${b.name} started` })
      setTimeout(load, 1500)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  async function remove(b) {
    if (!confirm(`Delete machine backup ${b.name}? Archives already uploaded are kept.`)) return
    await apiJson(api, `${SSH_API}/${b.id}`, { method: 'DELETE' }).catch(e => notify({ ok: false, text: e.message }))
    load()
  }

  async function checkContents(b) {
    try {
      await apiJson(api, `${SSH_API}/${b.id}/check-contents`, { method: 'POST' })
      notify({ ok: true, text: `Checking the newest archive of ${b.name}. The result is the top line here` })
      setTimeout(() => openRun({ kind: 'ssh', id: b.id }), 1500)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  async function removeCopy() {
    if (!confirm(`Remove the Docker copy of the proxy at ${proxyCopy.copy.url}? Its settings and certificates are deleted there. The real proxy and your backups aren't affected.`)) return
    try {
      await apiJson(api, `${SSH_API}/proxy-copy/remove`, { method: 'POST' })
      notify({ ok: true, text: 'Removing the copy. Result in History' })
      setTimeout(load, 3000)
    } catch (e) { notify({ ok: false, text: e.message }) }
  }

  const destName = id => destinations.find(d => d.id === id)?.name ?? '—'

  const viewSwitch = (
    <div style={{ display: 'flex', gap: 4, marginBottom: 12 }}>
      {[['backups', `Backups (${backups.length})`], ['profiles', `Profiles (${profiles.length})`]].map(([k, l]) => (
        <button key={k} className={view === k ? '' : 'secondary'} style={{ padding: '4px 12px' }} onClick={() => { setView(k); setEditing(null) }}>{l}</button>
      ))}
    </div>
  )

  if (view === 'profiles') {
    return <div>{viewSwitch}<Profiles api={api} notify={notify} onChanged={list => { setProfiles(list); load() }} /></div>
  }

  return (
    <div>
      {viewSwitch}
      {editing ? (
        <MachineForm api={api} initial={editing} hosts={hosts} profiles={profiles} destinations={destinations} services={services} notify={notify} passphraseSet={passphraseSet}
          onCancel={() => setEditing(null)}
          onSaved={b => { setEditing(null); notify({ ok: true, text: `Saved ${b.name}` }); load() }} />
      ) : (
        <div className="toolbar">
          <button onClick={() => setEditing({})}>+ New machine backup</button>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Machines BaumLab reaches over SSH (a proxy box, a Pi…), no Docker needed. Pick what runs on them from Profiles.</span>
        </div>
      )}

      {proxyCopy?.copy && (
        <div className="card" style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 13 }}>
          <span><b style={{ color: 'var(--text)' }}>Docker copy of the proxy</b> on {proxyCopy.copy.endpoint_name}:{' '}
            <a href={proxyCopy.copy.url} target="_blank" rel="noreferrer">admin page</a>, sites on ports {proxyCopy.copy.ports.http} and {proxyCopy.copy.ports.https}</span>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }} title={proxyCopy.copy.archive}>deployed {ago(proxyCopy.copy.deployed_at)}</span>
          <button className="secondary" style={{ marginLeft: 'auto' }} disabled={proxyCopy.running} onClick={removeCopy}>Remove</button>
        </div>
      )}

      {backups.length === 0 && !editing && (
        <div className="card" style={{ color: 'var(--text-muted)', textAlign: 'center', fontSize: 13 }}>
          No machine backups yet. Add the machine on the <Link to="/terminal">Terminal</Link> page, then create a backup here.
        </div>
      )}
      {backups.length > 0 && (
        <table>
          <thead>
            <tr><th>Status</th><th>Backup</th><th>Machine</th><th>What</th><th>Destination</th><th>Schedule</th><th>Last success</th><th>Next run</th><th></th></tr>
          </thead>
          <tbody>
            {backups.map(b => (
              <tr key={b.id}>
                <td>{b.running ? <StatusBadge status="running" /> : <StatusBadge status={b.freshness} title={b.last_run_status ? `Last run: ${b.last_run_status}` : ''} />}</td>
                <td style={{ fontWeight: 500 }}>{b.name}</td>
                <td style={{ fontSize: 12 }}>{b.host ? <>{b.host.name}<div style={{ color: 'var(--text-muted)' }}>{b.host.username}@{b.host.address}</div></> : <span style={{ color: 'var(--red)' }}>host deleted</span>}</td>
                <td style={{ fontSize: 12 }} title={b.paths.join('\n')}>
                  {b.profiles.map(p => <span key={p.profile_id} className="badge badge-blue" style={{ marginRight: 4 }}>{p.name}</span>)}
                  {b.paths.length > 0 && <span>{b.profiles.length ? '+ ' : ''}<code>{b.paths[0]}</code>{b.paths.length > 1 && <span style={{ color: 'var(--text-muted)' }}> +{b.paths.length - 1}</span>}</span>}
                  {(b.pre_command || b.post_command) && <span className="badge badge-gray" style={{ marginLeft: 6 }} title={[b.pre_command, b.post_command].filter(Boolean).join(' / ')}>commands</span>}
                </td>
                <td>{destName(b.destination_id)}{!b.encrypt && <span className="badge badge-gray" style={{ marginLeft: 6 }} title="Anyone who can open the destination can read these files. Edit the backup to encrypt it.">not encrypted</span>}</td>
                <td style={{ fontFamily: 'monospace', fontSize: 12 }}>{b.schedule_cron || 'manual'}</td>
                <td style={{ fontSize: 12 }} title={fullDate(b.last_success_at)}>{ago(b.last_success_at)}</td>
                <td style={{ fontSize: 12 }}>{b.enabled && b.schedule_cron ? ago(b.next_run) : '—'}</td>
                <td>
                  <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', whiteSpace: 'nowrap', minWidth: 250 }}>
                    <button className="secondary" disabled={b.running} onClick={() => runNow(b)}>▶ Run</button>
                    <button className="secondary" onClick={() => setRestoring(b)}>Restore</button>
                    <button className="secondary" disabled={b.running || !b.last_success_at} title="Download the newest archive and report what's in it" onClick={() => checkContents(b)}>Check contents</button>
                    {isNpm(b, profiles) && <button className="secondary" disabled={b.running} title="Run this backup as a container on a Docker host" onClick={() => setDeploying(b)}>Deploy as Docker</button>}
                    <button className="secondary" onClick={() => openRun({ kind: 'ssh', id: b.id })}>History</button>
                    <button className="secondary" onClick={() => setEditing(b)}>✎</button>
                    <button className="secondary" style={{ color: 'var(--red)' }} onClick={() => remove(b)}>✕</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {deploying && <DeployProxy api={api} backup={deploying} current={proxyCopy?.copy} notify={notify} onClose={() => { setDeploying(null); setTimeout(load, 2000) }} />}
      {restoring && <RestoreMachine api={api} backup={restoring} hosts={hosts} notify={notify} onClose={() => { setRestoring(null); load() }} />}
    </div>
  )
}
