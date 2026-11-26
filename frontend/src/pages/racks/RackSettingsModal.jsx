/** Edit a rack: name, location, height, 19"/10", numbering, colours; or delete it. */
import React, { useState } from 'react'
import { ColorField, Field, Modal, Section } from './RackDeviceModal'
import { DEFAULT_RACK_STYLE, MAX_RACK_U, MIN_RACK_U, rackStyle } from './geometry'
import { useRackStore } from './store'

export function RackSettingsModal() {
  const id = useRackStore(s => s.rackEditor)
  if (!id) return null
  return <RackForm key={id} id={id} />
}

function RackForm({ id }) {
  const { racks, mounts, cables, updateRack, deleteRack, closeRackEditor } = useRackStore.getState()
  const rack = racks.find(r => r.id === id)
  const [draft, setDraft] = useState(() => ({ ...rack, style: rackStyle(rack) }))
  const [error, setError] = useState('')
  if (!rack) return null
  const set = patch => setDraft(d => ({ ...d, ...patch }))
  const setStyle = patch => setDraft(d => ({ ...d, style: { ...d.style, ...patch } }))
  const inRack = mounts.filter(m => m.rack_id === id)
  const inRackIds = new Set(inRack.map(m => m.id))
  const cableCount = cables.filter(c => inRackIds.has(c.from_mount_id) || inRackIds.has(c.to_mount_id)).length

  const save = () => {
    if (!draft.name.trim()) { setError('Give the rack a name.'); return }
    const err = updateRack(id, { ...draft, name: draft.name.trim() })
    if (err) setError(err)
    else closeRackEditor()
  }

  return (
    <Modal title={`Rack settings — ${rack.name}`} onClose={closeRackEditor} width={520}
      footer={<>
        <button className="secondary" style={{ color: 'var(--red)' }} onClick={() => {
          const what = inRack.length ? ` This unmounts ${inRack.length} device${inRack.length > 1 ? 's' : ''}${cableCount ? ` and unplugs ${cableCount} cable${cableCount > 1 ? 's' : ''}` : ''}.` : ''
          if (confirm(`Delete ${rack.name}?${what} The devices themselves stay in BaumLab.`)) deleteRack(id)
        }}>Delete rack</button>
        <span style={{ flex: 1, color: 'var(--red)', fontSize: 12, alignSelf: 'center' }}>{error}</span>
        <button className="secondary" onClick={closeRackEditor}>Cancel</button>
        <button onClick={save}>Save</button>
      </>}>
      <Section title="Rack">
        <Field label="Name"><input maxLength={80} value={draft.name} onChange={e => set({ name: e.target.value })} /></Field>
        <Field label="Location"><input maxLength={120} value={draft.location || ''} placeholder="Garage, closet…" onChange={e => set({ location: e.target.value })} /></Field>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <Field label={`Height (U, ${MIN_RACK_U}–${MAX_RACK_U})`} hint="Shrinking moves gear down where it fits.">
            <input type="number" min={MIN_RACK_U} max={MAX_RACK_U} value={draft.u_height} style={{ width: 80 }}
              onChange={e => set({ u_height: e.target.value })} />
          </Field>
          <Field label="Width">
            <select value={draft.width_standard} onChange={e => set({ width_standard: e.target.value })}>
              <option value="19">19″</option><option value="10">10″</option>
            </select>
          </Field>
          <Field label="U numbers">
            <select value={draft.numbering} onChange={e => set({ numbering: e.target.value })}>
              <option value="bottom-up">1 at the bottom</option><option value="top-down">1 at the top</option>
            </select>
          </Field>
        </div>
      </Section>
      <Section title="Look" right={<button className="secondary" style={{ padding: '2px 8px', fontSize: 11 }} onClick={() => setStyle(DEFAULT_RACK_STYLE)}>Reset</button>}>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <ColorField label="Frame" value={draft.style.frame} fallback={DEFAULT_RACK_STYLE.frame} onChange={v => setStyle({ frame: v || DEFAULT_RACK_STYLE.frame })} />
          <ColorField label="Rails" value={draft.style.rail} fallback={DEFAULT_RACK_STYLE.rail} onChange={v => setStyle({ rail: v || DEFAULT_RACK_STYLE.rail })} />
          <ColorField label="Inside" value={draft.style.interior} fallback={DEFAULT_RACK_STYLE.interior} onChange={v => setStyle({ interior: v || DEFAULT_RACK_STYLE.interior })} />
        </div>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13, marginBottom: 6 }}>
          <input type="checkbox" checked={draft.style.show_numbers} onChange={e => setStyle({ show_numbers: e.target.checked })} /> Show U numbers
        </label>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13 }}>
          <input type="checkbox" checked={draft.style.enclosed} onChange={e => setStyle({ enclosed: e.target.checked })} /> Enclosed cabinet
        </label>
      </Section>
    </Modal>
  )
}
