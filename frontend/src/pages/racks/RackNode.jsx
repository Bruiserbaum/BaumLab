/** One rack = one React Flow node. The U grid and the gear inside it are drawn by hand. */
import React, { useCallback, useMemo, useState } from 'react'
import { useReactFlow } from 'reactflow'
import { Faceplate, platePortsAlwaysOn } from './Faceplate'
import { RackChassis } from './RackChassis'
import { getFaceplate, suggestFaceplate } from './faceplates'
import {
  INTERIOR_TOP_PX, RACK_COLUMNS, U_PX, columnWidth, findSlot, interiorLeft, mountBox,
  patchedPortColors, rackHeight, rackWidth, visibleCables, xToCol, yToU,
} from './geometry'
import { currentDrag, endDrag, readDrop, startDrag } from './dnd'
import { resolveStatus, useRackStore } from './store'
import { notify } from './notify'

const PATCH_MESSAGES = {
  full: 'That port already has a cable — unplug it first',
  exists: 'Those two ports are already cabled',
}

export function RackNode({ id }) {
  const rack = useRackStore(s => s.racks.find(r => r.id === id))
  const mounts = useRackStore(s => s.mounts)
  const cables = useRackStore(s => s.cables)
  const inventory = useRackStore(s => s.inventory)
  const selectedMountId = useRackStore(s => s.selectedMountId)
  const selectedRackId = useRackStore(s => s.selectedRackId)
  const selectedCableId = useRackStore(s => s.selectedCableId)
  const hoveredMountId = useRackStore(s => s.hoveredMountId)
  const cableMode = useRackStore(s => s.cableMode)
  const cableDraft = useRackStore(s => s.cableDraft)
  const visibility = useRackStore(s => s.cableVisibility)
  const actions = useRackStore.getState()

  const { getZoom } = useReactFlow()
  const [preview, setPreview] = useState(null)

  const inventoryById = useMemo(() => new Map(inventory.map(d => [d.id, d])), [inventory])
  const patched = useMemo(() => patchedPortColors(cables), [cables])
  const focus = hoveredMountId ?? selectedMountId
  // A cable must never end on an invisible socket: reveal both ends of every drawn run
  const revealed = useMemo(() => {
    const ids = new Set()
    for (const c of visibleCables(cables, { visibility, cableMode, focusMountId: focus, selectedCableId })) {
      ids.add(c.from_port_id); ids.add(c.to_port_id)
    }
    return ids
  }, [cables, visibility, cableMode, focus, selectedCableId])

  const local = useCallback(e => {
    const rect = e.currentTarget.getBoundingClientRect()
    const zoom = getZoom() || 1
    return { x: (e.clientX - rect.left) / zoom, y: (e.clientY - rect.top) / zoom }
  }, [getZoom])

  /** Where a drag would land: the wanted spot centred on the pointer, then the nearest free slot. */
  const placementFor = useCallback((payload, pt) => {
    let size
    if (payload.kind === 'mount') size = mounts.find(m => m.id === payload.id)
    else if (payload.kind === 'accessory') { const f = getFaceplate(payload.id); size = { u_height: f.uHeight, col_span: f.colSpan } }
    else {
      const d = inventoryById.get(payload.id)
      const f = getFaceplate(d ? suggestFaceplate(d.device_type) : 'server-1u')
      size = { u_height: f.uHeight, col_span: f.colSpan }
    }
    if (!size) return null
    const desired = {
      u_start: Math.max(1, yToU(rack, pt.y) - Math.floor((size.u_height - 1) / 2)),
      u_height: size.u_height,
      col_start: Math.min(xToCol(rack, pt.x), RACK_COLUMNS - size.col_span),
      col_span: size.col_span,
    }
    const slot = findSlot(rack, mounts, desired, payload.kind === 'mount' ? payload.id : undefined)
    return slot ? { ...slot, valid: true } : { ...desired, valid: false }
  }, [rack, mounts, inventoryById])

  const onDragOver = useCallback(e => {
    const payload = currentDrag()
    if (!rack || !payload) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    setPreview(placementFor(payload, local(e)))
  }, [rack, placementFor, local])

  const onDrop = useCallback(e => {
    e.preventDefault()
    const payload = readDrop(e.dataTransfer)
    setPreview(null)
    endDrag()
    if (!rack || !payload) return
    const spot = placementFor(payload, local(e))
    if (!spot?.valid) { notify(`No room for that in ${rack.name}`); return }
    const at = { u_start: spot.u_start + Math.floor((spot.u_height - 1) / 2), col_start: spot.col_start }
    if (payload.kind === 'inventory') actions.mountFromInventory(payload.id, rack.id, at)
    else if (payload.kind === 'accessory') actions.mountAccessory(payload.id, rack.id, at)
    else actions.moveMount(payload.id, rack.id, { u_start: spot.u_start, col_start: spot.col_start, u_height: spot.u_height, col_span: spot.col_span })
  }, [rack, placementFor, local, actions])

  if (!rack) return null
  const col = columnWidth(rack)
  const inRack = mounts.filter(m => m.rack_id === id)

  const report = res => { if (PATCH_MESSAGES[res]) notify(PATCH_MESSAGES[res]) }

  return (
    <div style={{ width: rackWidth(rack), height: rackHeight(rack), position: 'relative' }}
      onDragOver={onDragOver}
      onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget)) setPreview(null) }}
      onDrop={onDrop}
      onClick={() => actions.selectRack(rack.id)}
      onDoubleClick={() => actions.openRackEditor(rack.id)}>
      <RackChassis rack={rack} selected={selectedRackId === rack.id} />

      {preview && (
        <div style={{
          position: 'absolute', pointerEvents: 'none', borderRadius: 3,
          left: interiorLeft(rack) + preview.col_start * col,
          top: INTERIOR_TOP_PX + (rack.u_height - preview.u_start - preview.u_height + 1) * U_PX,
          width: preview.col_span * col, height: preview.u_height * U_PX,
          border: `1.5px dashed ${preview.valid ? '#39d353' : '#f85149'}`,
          background: preview.valid ? 'rgba(57,211,83,0.12)' : 'rgba(248,81,73,0.12)',
        }} />
      )}

      {inRack.map(m => {
        const box = mountBox(rack, m)
        const focused = focus === m.id
        return (
          <div key={m.id} className="nodrag"
            draggable={!cableMode}
            onDragStart={e => { e.stopPropagation(); startDrag(e.dataTransfer, { kind: 'mount', id: m.id }) }}
            onDragEnd={() => { endDrag(); setPreview(null) }}
            onClick={e => { e.stopPropagation(); actions.selectMount(m.id) }}
            onDoubleClick={e => { e.stopPropagation(); actions.openMountEditor({ mode: 'edit', mountId: m.id }) }}
            onMouseEnter={() => actions.hoverMount(m.id)}
            onMouseLeave={() => actions.hoverMount(null)}
            title={`${m.label} · ${m.u_height}U · U${m.u_start}`}
            style={{ position: 'absolute', left: box.x, top: box.y, width: box.width, height: box.height, cursor: cableMode ? 'default' : 'grab' }}>
            <Faceplate
              faceplateId={m.faceplate_id} label={m.label} status={resolveStatus(m, inventoryById)}
              ports={m.ports} width={box.width} height={box.height}
              color={m.color} textColor={m.text_color} bayColor={m.bay_color}
              selected={selectedMountId === m.id}
              showPorts={platePortsAlwaysOn(m) || focused || cableMode || visibility === 'always'}
              revealedPortIds={revealed}
              interactivePorts={cableMode}
              patchedPorts={patched}
              draftPortId={cableDraft?.mountId === m.id ? cableDraft.portId : null}
              onPortPointerDown={portId => report(actions.portDown(m.id, portId, null))}
              onPortPointerUp={portId => report(actions.portUp(m.id, portId))}
            />
          </div>
        )
      })}
    </div>
  )
}
