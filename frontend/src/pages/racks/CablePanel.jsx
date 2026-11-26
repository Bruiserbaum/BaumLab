/** Right-hand panel for the selected cable: its ends, type, colour, label; or unplug it. */
import React, { useEffect, useState } from 'react'
import { Field, Section } from './RackDeviceModal'
import { CABLE_COLORS, CABLE_COLOR_PRESETS } from './geometry'
import { useRackStore } from './store'

export function CablePanel() {
  const id = useRackStore(s => s.selectedCableId)
  const cable = useRackStore(s => s.cables.find(c => c.id === s.selectedCableId))
  const mounts = useRackStore(s => s.mounts)
  const racks = useRackStore(s => s.racks)
  const { updateCable, removeCable, selectCable } = useRackStore.getState()
  const [hex, setHex] = useState('')
  useEffect(() => { setHex(cable?.color || '') }, [id, cable?.color])
  if (!cable) return null

  const end = (mountId, portId) => {
    const m = mounts.find(x => x.id === mountId)
    const r = m && racks.find(x => x.id === m.rack_id)
    const p = m?.ports.find(x => x.id === portId)
    return { device: m?.label || '?', port: p?.label || '?', rack: r?.name, u: m?.u_start }
  }
  const a = end(cable.from_mount_id, cable.from_port_id)
  const b = end(cable.to_mount_id, cable.to_port_id)
  const commitHex = () => updateCable(cable.id, { color: /^#[0-9a-fA-F]{3,8}$/.test(hex) ? hex : CABLE_COLORS[cable.type] })

  return (
    <div className="card" style={{ width: 270, flexShrink: 0, alignSelf: 'flex-start', margin: 0, maxHeight: '100%', overflowY: 'auto' }}>
      <div style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
        <strong style={{ flex: 1, fontSize: 13 }}>Cable</strong>
        <button className="secondary" style={{ padding: '2px 8px' }} onClick={() => selectCable(null)}>✕</button>
      </div>
      <Section title="Ends">
        {[a, b].map((e, i) => (
          <div key={i} style={{ fontSize: 12, marginBottom: 6, display: 'flex', gap: 6, alignItems: 'baseline' }}>
            <span style={{ color: 'var(--text-muted)', width: 14 }}>{i ? 'B' : 'A'}</span>
            <span style={{ flex: 1 }}><strong>{e.device}</strong> · port {e.port}
              <div style={{ color: 'var(--text-muted)', fontSize: 11 }}>{e.rack} · U{e.u}</div></span>
          </div>
        ))}
      </Section>
      <Section title="Cable">
        <Field label="Type">
          <select value={cable.type} onChange={e => updateCable(cable.id, {
            type: e.target.value, color: cable.color === CABLE_COLORS[cable.type] ? CABLE_COLORS[e.target.value] : cable.color,
          })}>
            <option value="ethernet">Copper (Ethernet)</option><option value="fiber">Fibre / DAC</option>
          </select>
        </Field>
        <Field label="Colour">
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 6 }}>
            {CABLE_COLOR_PRESETS.map(c => (
              <button key={c} title={c} onClick={() => updateCable(cable.id, { color: c })} style={{
                width: 20, height: 20, padding: 0, borderRadius: 4, background: c,
                border: `2px solid ${cable.color === c ? '#e6edf3' : 'var(--border)'}`,
              }} />
            ))}
          </div>
          <input value={hex} onChange={e => setHex(e.target.value)} onBlur={commitHex}
            onKeyDown={e => { if (e.key === 'Enter') commitHex() }} style={{ fontFamily: 'monospace', width: 100 }} />
        </Field>
        <Field label="Label"><input maxLength={80} value={cable.label || ''} placeholder="e.g. Uplink, VLAN 20, 2 m" onChange={e => updateCable(cable.id, { label: e.target.value })} /></Field>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 12, marginBottom: 10 }}>
          <input type="checkbox" checked={cable.label_visible} onChange={e => updateCable(cable.id, { label_visible: e.target.checked })} /> Show the label on the run
        </label>
        <Field label="Notes"><textarea rows={3} value={cable.notes || ''} onChange={e => updateCable(cable.id, { notes: e.target.value })}
          style={{ background: 'var(--bg2)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, padding: 6, fontFamily: 'inherit' }} /></Field>
      </Section>
      <button className="secondary" style={{ color: 'var(--red)', width: '100%' }} onClick={() => removeCable(cable.id)}>Unplug</button>
      <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 8 }}>Delete / Backspace also unplugs it.</div>
    </div>
  )
}
