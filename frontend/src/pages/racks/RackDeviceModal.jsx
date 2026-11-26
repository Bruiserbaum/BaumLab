/**
 * Add or edit a mount: what it is (a BaumLab device, gear that is not on the network,
 * or an accessory), the plate it wears, its size, status, colours and ports.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Faceplate } from './Faceplate'
import { ACCESSORIES, faceplateGroups, getFaceplate, hasPortBay, seedPorts, suggestFaceplate } from './faceplates'
import { MAX_RACK_U, RACK_COLUMNS, U_PX, WIDTH_OPTIONS, clampPort, columnWidth, nextPortSpot, snapToPeers, uid } from './geometry'
import { resolveStatus, useRackStore } from './store'

export function Modal({ title, onClose, width = 760, children, footer }) {
  useEffect(() => {
    const onKey = e => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div onMouseDown={e => { if (e.target === e.currentTarget) onClose() }} style={{
      position: 'fixed', inset: 0, background: 'rgba(1,4,9,0.7)', zIndex: 900,
      display: 'flex', alignItems: 'flex-start', justifyContent: 'center', padding: '4vh 16px', overflowY: 'auto',
    }}>
      <div className="card" style={{ width, maxWidth: '100%', margin: 0, padding: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', padding: '12px 16px', borderBottom: '1px solid var(--border)' }}>
          <strong style={{ flex: 1, fontSize: 14 }}>{title}</strong>
          <button className="secondary" style={{ padding: '2px 8px' }} onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div style={{ padding: 16 }}>{children}</div>
        {footer && <div style={{ display: 'flex', gap: 8, padding: '12px 16px', borderTop: '1px solid var(--border)' }}>{footer}</div>}
      </div>
    </div>
  )
}

export const Field = ({ label, children, hint }) => (
  <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--text-muted)', marginBottom: 10 }}>
    {label}
    {children}
    {hint && <span style={{ fontSize: 11 }}>{hint}</span>}
  </label>
)

export const Section = ({ title, children, right }) => (
  <div style={{ marginBottom: 14 }}>
    <div style={{ display: 'flex', alignItems: 'center', marginBottom: 8, fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.6px', color: 'var(--text-muted)' }}>
      <span style={{ flex: 1 }}>{title}</span>{right}
    </div>
    {children}
  </div>
)

export function ColorField({ label, value, fallback, onChange }) {
  return (
    <Field label={label}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        <input type="color" value={value || fallback} onChange={e => onChange(e.target.value)}
          style={{ width: 36, height: 28, padding: 2 }} />
        <input value={value || ''} placeholder="default" onChange={e => onChange(e.target.value || null)} style={{ width: 90, fontFamily: 'monospace' }} />
        {value && <button className="secondary" style={{ padding: '3px 8px' }} onClick={() => onChange(null)}>Reset</button>}
      </div>
    </Field>
  )
}

/** Plate pixel size for a mount at zoom 1, in a 19" rack. */
const plateSize = (u, span) => ({ w: columnWidth({ width_standard: '19' }) * span, h: u * U_PX })

// ── Faceplate picker ─────────────────────────────────────────────────────────

function FaceplatePicker({ value, kind, onPick }) {
  const groups = faceplateGroups().map(g => ({ ...g, items: g.items.filter(f => (kind === 'accessory') === (f.kind === 'accessory')) }))
    .filter(g => g.items.length)
  const scale = 0.62
  return (
    <div style={{ maxHeight: 340, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6, padding: 10, background: 'var(--bg)' }}>
      {groups.map(g => (
        <div key={g.group} style={{ marginBottom: 10 }}>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>{g.group}</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {g.items.map(f => {
              const { w, h } = plateSize(f.uHeight, f.colSpan)
              return (
                <button key={f.id} type="button" onClick={() => onPick(f.id)} title={f.label} style={{
                  background: value === f.id ? 'rgba(31,111,235,0.15)' : 'transparent', padding: 6, borderRadius: 6,
                  border: `1px solid ${value === f.id ? 'var(--accent)' : 'var(--border)'}`, display: 'flex',
                  flexDirection: 'column', alignItems: 'flex-start', gap: 4, color: 'var(--text)',
                }}>
                  <Faceplate faceplateId={f.id} label="" status="online" ports={f.ports.map((p, i) => ({ ...p, id: String(i) }))}
                    width={Math.max(28, w * scale)} height={h * scale} showPorts portScale={scale} />
                  <span style={{ fontSize: 11 }}>{f.label}</span>
                </button>
              )
            })}
          </div>
        </div>
      ))}
    </div>
  )
}

// ── Port position editor ─────────────────────────────────────────────────────

/** The plate drawn large; in edit mode each port gets a handle to drag, with snapping to peers. */
function PlateStage({ draft, editing, selectedPort, onSelectPort, onMovePort }) {
  const { w, h } = plateSize(draft.u_height, draft.col_span)
  const maxW = 700
  const scale = Math.min(maxW / w, 140 / h, 4)
  const W = w * scale, H = h * scale
  const ref = useRef(null)
  const [guides, setGuides] = useState(null)
  const dragging = useRef(null)

  const toUnit = e => {
    const r = ref.current.getBoundingClientRect()
    return { x: (e.clientX - r.left) / W, y: (e.clientY - r.top) / H }
  }

  return (
    <div style={{ background: 'radial-gradient(#30363d 1px, transparent 1px) 0 0 / 14px 14px', border: '1px solid var(--border)', borderRadius: 6, padding: 16, display: 'flex', justifyContent: 'center', marginBottom: 14 }}>
      <div ref={ref} style={{ position: 'relative', width: W, height: H }}>
        <Faceplate faceplateId={draft.faceplate_id} label={draft.label} status={draft.previewStatus}
          ports={draft.ports} width={W} height={H} color={draft.color} textColor={draft.text_color}
          bayColor={draft.bay_color} showPorts portScale={Math.min(scale, 2.2)} />
        {guides?.x != null && <div style={{ position: 'absolute', left: guides.x * W, top: -6, bottom: -6, width: 1, background: '#1f6feb' }} />}
        {guides?.y != null && <div style={{ position: 'absolute', top: guides.y * H, left: -6, right: -6, height: 1, background: '#1f6feb' }} />}
        {editing && draft.ports.map(p => (
          <div key={p.id} title={p.label}
            onPointerDown={e => {
              e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId)
              dragging.current = p.id; onSelectPort(p.id)
            }}
            onPointerMove={e => {
              if (dragging.current !== p.id) return
              const peers = draft.ports.filter(q => q.id !== p.id)
              const s = snapToPeers(toUnit(e), peers, W, H)
              setGuides({ x: s.guideX, y: s.guideY })
              onMovePort(p.id, { x: s.x, y: s.y })
            }}
            onPointerUp={() => { dragging.current = null; setGuides(null) }}
            style={{
              position: 'absolute', left: p.x * W - 8, top: p.y * H - 8, width: 16, height: 16, borderRadius: '50%',
              border: `2px solid ${selectedPort === p.id ? '#1f6feb' : '#e3b341'}`, background: 'rgba(13,17,23,0.35)',
              cursor: 'move', touchAction: 'none', boxSizing: 'border-box',
            }} />
        ))}
      </div>
    </div>
  )
}

// ── Modal ────────────────────────────────────────────────────────────────────

export function RackDeviceModal() {
  const editor = useRackStore(s => s.mountEditor)
  if (!editor) return null
  return <MountForm key={editor.mountId || 'new'} editor={editor} />
}

function MountForm({ editor }) {
  const { racks, mounts, inventory, cables, closeMountEditor, addMount, updateMount, removeMount } = useRackStore.getState()
  const existing = editor.mode === 'edit' ? mounts.find(m => m.id === editor.mountId) : null
  const inventoryById = useMemo(() => new Map(inventory.map(d => [d.id, d])), [inventory])

  const [source, setSource] = useState(existing ? (existing.device_id != null ? 'device' : getFaceplate(existing.faceplate_id).kind === 'accessory' ? 'accessory' : 'custom') : 'device')
  const [draft, setDraft] = useState(() => existing ? { ...existing, ports: existing.ports.map(p => ({ ...p })) } : {
    rack_id: editor.rackId, device_id: null, label: '', faceplate_id: 'server-1u', u_height: 1, col_span: RACK_COLUMNS,
    status: 'auto', port_visibility: 'auto', color: null, text_color: null, bay_color: null, notes: '', ports: seedPorts('server-1u'),
  })
  const [search, setSearch] = useState('')
  const [pickerOpen, setPickerOpen] = useState(false)
  const [positioning, setPositioning] = useState(false)
  const [selectedPort, setSelectedPort] = useState(null)
  const [error, setError] = useState('')

  const set = patch => setDraft(d => ({ ...d, ...patch }))
  const plate = getFaceplate(draft.faceplate_id)
  const linked = draft.device_id != null ? inventoryById.get(draft.device_id) : null
  const cabledPorts = new Set(existing ? cables.flatMap(c => [
    c.from_mount_id === existing.id ? c.from_port_id : null, c.to_mount_id === existing.id ? c.to_port_id : null]) : [])

  const applyPlate = id => {
    const f = getFaceplate(id)
    set({ faceplate_id: id, u_height: f.uHeight, col_span: f.colSpan, ports: seedPorts(id),
      label: !draft.label || draft.label === plate.label ? (source === 'device' && linked ? linked.label : f.label) : draft.label })
    setPickerOpen(false)
  }

  const pickDevice = d => {
    const fp = suggestFaceplate(d.device_type)
    const f = getFaceplate(fp)
    set({ device_id: d.id, label: d.label, faceplate_id: fp, u_height: f.uHeight, col_span: f.colSpan, ports: seedPorts(fp) })
  }

  const switchSource = s => {
    setSource(s)
    if (s === 'accessory') applyPlate(ACCESSORIES[0].id)
    else if (getFaceplate(draft.faceplate_id).kind === 'accessory') applyPlate('server-1u')
    if (s !== 'device') set({ device_id: null })
    if (s === 'accessory') set({ status: 'unknown' })
  }

  // Arrow keys nudge the selected port while positioning (text fields keep their arrows)
  useEffect(() => {
    if (!positioning || !selectedPort) return
    const onKey = e => {
      const tag = e.target?.tagName
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return
      const step = e.shiftKey ? 0.05 : 0.01
      const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key]
      if (!d) return
      e.preventDefault()
      setDraft(dr => ({ ...dr, ports: dr.ports.map(p => (p.id === selectedPort ? { ...p, ...clampPort({ x: p.x + d[0], y: p.y + d[1] }) } : p)) }))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [positioning, selectedPort])

  const setPort = (id, patch) => setDraft(d => ({ ...d, ports: d.ports.map(p => (p.id === id ? { ...p, ...patch } : p)) }))
  const addPort = () => setDraft(d => {
    const spot = nextPortSpot(d.ports)
    return { ...d, ports: [...d.ports, { id: uid(), label: `P${d.ports.length + 1}`, type: 'rj45', ...spot }] }
  })

  const save = () => {
    if (source === 'device' && draft.device_id == null) { setError('Pick a device from the list, or choose “Not on the network”.'); return }
    const fields = { ...draft, label: draft.label.trim() || plate.label, u_height: Math.max(1, Math.min(MAX_RACK_U, Number(draft.u_height) || 1)) }
    delete fields.previewStatus
    let err = null
    if (existing) err = updateMount(existing.id, fields)
    else {
      const id = addMount(editor.rackId, editor.at, fields)
      if (!id) err = `There is no room for this in ${racks.find(r => r.id === editor.rackId)?.name || 'the rack'}.`
    }
    if (err) setError(err)
    else closeMountEditor()
  }

  const filtered = inventory.filter(d => {
    const q = search.trim().toLowerCase()
    return !q || [d.label, d.ip, d.mac, d.hostname, d.vendor, d.device_type].some(v => v && String(v).toLowerCase().includes(q))
  })
  const previewStatus = resolveStatus(draft, inventoryById)

  return (
    <Modal title={existing ? `Edit ${existing.label}` : 'Add to rack'} onClose={closeMountEditor} width={820}
      footer={<>
        {existing && <button className="secondary" style={{ color: 'var(--red)' }}
          onClick={() => { if (confirm(`Unmount ${existing.label}? Its cables are unplugged too.`)) removeMount(existing.id) }}>Unmount</button>}
        <span style={{ flex: 1, color: 'var(--red)', fontSize: 12, alignSelf: 'center' }}>{error}</span>
        <button className="secondary" onClick={closeMountEditor}>Cancel</button>
        <button onClick={save}>{existing ? 'Save' : 'Add'}</button>
      </>}>
      <PlateStage draft={{ ...draft, previewStatus }} editing={positioning} selectedPort={selectedPort}
        onSelectPort={setSelectedPort} onMovePort={(id, pos) => setPort(id, pos)} />

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 20 }}>
        <div>
          <Section title="What is it">
            <div style={{ display: 'flex', gap: 6, marginBottom: 10 }}>
              {[['device', 'BaumLab device'], ['custom', 'Not on the network'], ['accessory', 'Accessory']].map(([k, l]) => (
                <button key={k} className={source === k ? '' : 'secondary'} style={{ padding: '4px 10px', fontSize: 12 }} onClick={() => switchSource(k)}>{l}</button>
              ))}
            </div>
            {source === 'device' && (
              <>
                <input placeholder="Search name, IP, MAC, vendor…" value={search} onChange={e => setSearch(e.target.value)} style={{ width: '100%', boxSizing: 'border-box', marginBottom: 6 }} />
                <div style={{ maxHeight: 170, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
                  {filtered.length === 0 && <div style={{ padding: 10, fontSize: 12, color: 'var(--text-muted)' }}>No devices match. Run a scan on the Devices page, or add it as “Not on the network”.</div>}
                  {filtered.map(d => (
                    <div key={d.id} onClick={() => pickDevice(d)} style={{
                      display: 'flex', alignItems: 'center', gap: 8, padding: '6px 10px', fontSize: 12, cursor: 'pointer',
                      background: draft.device_id === d.id ? 'rgba(31,111,235,0.18)' : undefined, borderBottom: '1px solid var(--border)',
                    }}>
                      <span style={{ width: 7, height: 7, borderRadius: '50%', background: d.status === 'online' ? '#39d353' : '#f85149', flexShrink: 0 }} />
                      <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{d.label}</span>
                      <span style={{ fontFamily: 'monospace', color: 'var(--text-muted)' }}>{d.ip}</span>
                      {d.racked.length > 0 && !d.racked.includes(existing?.id) && <span className="badge badge-gray">racked</span>}
                    </div>
                  ))}
                </div>
              </>
            )}
          </Section>

          {linked && (
            <Section title="Linked device">
              {[['IP', linked.ip], ['MAC', linked.mac], ['Hostname', linked.hostname], ['Vendor', linked.vendor],
                ['Type', linked.device_type], ['OS', linked.os_guess], ['Status', linked.status],
                ['Last seen', linked.last_seen && new Date(linked.last_seen + 'Z').toLocaleString()]].filter(([, v]) => v).map(([k, v]) => (
                <div key={k} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 4 }}>
                  <span style={{ color: 'var(--text-muted)' }}>{k}</span><span style={{ fontFamily: ['IP', 'MAC'].includes(k) ? 'monospace' : undefined }}>{v}</span>
                </div>
              ))}
            </Section>
          )}

          <Section title="Information">
            <Field label="Label"><input maxLength={80} value={draft.label} onChange={e => set({ label: e.target.value })} placeholder={plate.label} /></Field>
            {source !== 'accessory' && (
              <Field label="Status light" hint={draft.status === 'auto' ? (draft.device_id != null ? 'Follows the device’s monitors (or its last scan).' : 'Not linked to a device — shows grey.') : null}>
                <select value={draft.status} onChange={e => set({ status: e.target.value })}>
                  <option value="auto">Automatic</option><option value="online">Always green</option>
                  <option value="offline">Always red</option><option value="unknown">Grey</option>
                </select>
              </Field>
            )}
            <Field label="Notes"><textarea rows={2} value={draft.notes || ''} onChange={e => set({ notes: e.target.value })}
              style={{ background: 'var(--bg2)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, padding: 6, fontFamily: 'inherit' }} /></Field>
          </Section>
        </div>

        <div>
          <Section title="Faceplate">
            <button className="secondary" style={{ width: '100%', textAlign: 'left', marginBottom: 8 }} onClick={() => setPickerOpen(o => !o)}>
              {plate.label} <span style={{ float: 'right', color: 'var(--text-muted)' }}>{pickerOpen ? 'Close' : 'Change…'}</span>
            </button>
            {pickerOpen && <FaceplatePicker value={draft.faceplate_id} kind={source === 'accessory' ? 'accessory' : 'device'} onPick={applyPlate} />}
            <div style={{ display: 'flex', gap: 10, marginTop: 8 }}>
              <Field label="Height (U)"><input type="number" min={1} max={MAX_RACK_U} value={draft.u_height} style={{ width: 70 }}
                onChange={e => set({ u_height: e.target.value === '' ? '' : Math.max(1, Math.min(MAX_RACK_U, Number(e.target.value))) })} /></Field>
              <Field label="Width">
                <select value={draft.col_span} onChange={e => set({ col_span: Number(e.target.value), col_start: 0 })}>
                  {WIDTH_OPTIONS.map(o => <option key={o.span} value={o.span}>{o.label}</option>)}
                </select>
              </Field>
            </div>
          </Section>

          <Section title="Appearance">
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <ColorField label="Panel" value={draft.color} fallback={plate.elements.find(e => e.kind === 'panel')?.fill || '#2b323c'} onChange={v => set({ color: v })} />
              <ColorField label="Label" value={draft.text_color} fallback="#e6edf3" onChange={v => set({ text_color: v })} />
              {hasPortBay(draft.faceplate_id) && <ColorField label="Port bay" value={draft.bay_color} fallback={plate.elements.find(e => e.kind === 'strip')?.fill || '#11161d'} onChange={v => set({ bay_color: v })} />}
            </div>
          </Section>

          {source !== 'accessory' && (
            <Section title={`Ports (${draft.ports.length})`} right={
              <span style={{ display: 'flex', gap: 6 }}>
                <button className={positioning ? '' : 'secondary'} style={{ padding: '2px 8px', fontSize: 11 }} onClick={() => setPositioning(p => !p)}>
                  {positioning ? 'Done positioning' : 'Position'}
                </button>
                <button className="secondary" style={{ padding: '2px 8px', fontSize: 11 }} title="Replace the ports with the faceplate's own"
                  onClick={() => { if (confirm('Replace the port list with the faceplate’s default ports? Cables on removed ports are unplugged when you save.')) set({ ports: seedPorts(draft.faceplate_id) }) }}>Reset</button>
                <button className="secondary" style={{ padding: '2px 8px', fontSize: 11 }} onClick={addPort}>+ Port</button>
              </span>
            }>
              {positioning && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>Drag the yellow handles on the plate. Click one and use the arrow keys to nudge it (Shift = bigger steps). Ports snap into line with each other.</div>}
              <Field label="Show sockets">
                <select value={draft.port_visibility} onChange={e => set({ port_visibility: e.target.value })}>
                  <option value="auto">Automatic (switches and patch panels always, others on hover)</option>
                  <option value="always">Always</option><option value="hover">Only on hover / select</option>
                </select>
              </Field>
              <div style={{ maxHeight: 220, overflowY: 'auto', display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 4 }}>
                {draft.ports.map(p => (
                  <div key={p.id} onClick={() => setSelectedPort(p.id)} style={{ display: 'flex', gap: 4, alignItems: 'center',
                    outline: selectedPort === p.id ? '1px solid var(--accent)' : 'none', borderRadius: 4, padding: 2 }}>
                    <input maxLength={40} value={p.label} onChange={e => setPort(p.id, { label: e.target.value })} style={{ width: 60, padding: '3px 6px', fontSize: 12 }} />
                    <select value={p.type} onChange={e => setPort(p.id, { type: e.target.value })} style={{ padding: '3px 4px', fontSize: 12 }}>
                      <option value="rj45">RJ45</option><option value="sfp">SFP</option><option value="sfp+">SFP+</option>
                    </select>
                    {cabledPorts.has(p.id) && <span title="Has a cable" style={{ color: '#39d353', fontSize: 10 }}>●</span>}
                    <button className="secondary" style={{ padding: '1px 6px', fontSize: 11 }} title="Remove port"
                      onClick={e => { e.stopPropagation(); setDraft(d => ({ ...d, ports: d.ports.filter(x => x.id !== p.id) })) }}>✕</button>
                  </div>
                ))}
              </div>
            </Section>
          )}
        </div>
      </div>
    </Modal>
  )
}

