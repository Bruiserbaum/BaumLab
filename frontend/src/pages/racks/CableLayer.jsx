/**
 * Port-to-port patch cables, drawn above the racks in flow coordinates.
 *
 * reactflow v11 has no ViewportPortal, so this is an overlay <svg> that applies the
 * viewport transform itself. Cables are not React Flow edges: they join ports, not
 * nodes, and may run between racks.
 */
import React from 'react'
import { useStore } from 'reactflow'
import { cableMidpoint, cablePath, portPosition, visibleCables } from './geometry'
import { useRackStore } from './store'

const transformSel = s => s.transform

/** Resolve every visible cable to its two end points. Shared with the PNG export. */
export function resolveCables(racks, mounts, cables) {
  const rackById = new Map(racks.map(r => [r.id, r]))
  const mountById = new Map(mounts.map(m => [m.id, m]))
  const end = (mountId, portId) => {
    const m = mountById.get(mountId)
    const r = m && rackById.get(m.rack_id)
    const p = m?.ports.find(x => x.id === portId)
    return r && p ? portPosition(r, m, p) : null
  }
  const out = []
  for (const cable of cables) {
    const from = end(cable.from_mount_id, cable.from_port_id)
    const to = end(cable.to_mount_id, cable.to_port_id)
    if (from && to) out.push({ cable, from, to })
  }
  return out
}

/** The drawing itself (no interaction) — also used by the PNG export. */
export function CableRun({ cable, from, to, dim, selected, onSelect, interactive }) {
  const d = cablePath(from, to)
  const mid = cableMidpoint(from, to)
  const label = cable.label_visible && cable.label?.trim()
  return (
    <g opacity={dim ? 0.25 : 1}>
      {selected && <path d={d} fill="none" stroke="#1f6feb" strokeWidth={6} strokeOpacity={0.45} strokeLinecap="round" />}
      <path d={d} fill="none" stroke={cable.color} strokeWidth={cable.type === 'fiber' ? 1.6 : 2.2}
        strokeDasharray={cable.type === 'fiber' ? '6 3' : undefined} strokeLinecap="round" />
      {interactive && (
        <path d={d} fill="none" stroke="transparent" strokeWidth={10} style={{ pointerEvents: 'stroke', cursor: 'pointer' }}
          onClick={e => { e.stopPropagation(); onSelect?.(cable.id) }}>
          <title>{cable.label || `${cable.type} patch`}</title>
        </path>
      )}
      {label && (
        <g transform={`translate(${mid.x} ${mid.y})`} style={interactive ? { pointerEvents: 'all', cursor: 'pointer' } : undefined}
          onClick={interactive ? e => { e.stopPropagation(); onSelect?.(cable.id) } : undefined}>
          <rect x={-label.length * 3.1 - 6} y={-8} width={label.length * 6.2 + 12} height={16} rx={4}
            fill="#161b22" stroke={selected ? '#1f6feb' : cable.color} strokeWidth={1} />
          <text fontSize={10} fill="#e6edf3" textAnchor="middle" dominantBaseline="central"
            fontFamily="Inter, system-ui, sans-serif">{label}</text>
        </g>
      )}
    </g>
  )
}

export function CableLayer() {
  const [tx, ty, zoom] = useStore(transformSel)
  const racks = useRackStore(s => s.racks)
  const mounts = useRackStore(s => s.mounts)
  const cables = useRackStore(s => s.cables)
  const visibility = useRackStore(s => s.cableVisibility)
  const cableMode = useRackStore(s => s.cableMode)
  const hovered = useRackStore(s => s.hoveredMountId)
  const selectedMountId = useRackStore(s => s.selectedMountId)
  const selectedCableId = useRackStore(s => s.selectedCableId)
  const draft = useRackStore(s => s.cableDraft)
  const drag = useRackStore(s => s.cableDrag)
  const selectCable = useRackStore(s => s.selectCable)

  const focus = hovered ?? selectedMountId
  const shown = resolveCables(racks, mounts, visibleCables(cables, { visibility, cableMode, focusMountId: focus, selectedCableId }))

  // The rubber band of a patch being dragged out of a port
  let band = null
  if (draft && drag?.pointer) {
    const m = mounts.find(x => x.id === draft.mountId)
    const r = m && racks.find(x => x.id === m.rack_id)
    const p = m?.ports.find(x => x.id === draft.portId)
    if (r && p) {
      const a = portPosition(r, m, p)
      band = <path d={cablePath(a, drag.pointer)} fill="none" stroke="#1f6feb" strokeWidth={2} strokeDasharray="5 4" />
    }
  }

  if (!shown.length && !band) return null
  // While a port is armed the next release belongs to the ports, not the runs drawn over them
  const interactive = !draft

  return (
    <svg style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', zIndex: 4, pointerEvents: 'none', overflow: 'visible' }}>
      <g transform={`translate(${tx} ${ty}) scale(${zoom})`}>
        {shown.map(({ cable, from, to }) => (
          <CableRun key={cable.id} cable={cable} from={from} to={to}
            selected={cable.id === selectedCableId}
            dim={cableMode && focus && cable.from_mount_id !== focus && cable.to_mount_id !== focus}
            interactive={interactive} onSelect={selectCable} />
        ))}
        {band}
      </g>
    </svg>
  )
}
