/**
 * Rack view state: the layout (racks, mounts, cables), the device inventory, and UI
 * state (selection, patch mode, editors). Every layout edit bumps `editSeq`; the page
 * saves when it differs from `savedSeq`.
 */
import { create } from 'zustand'
import { ACCESSORIES, getFaceplate, seedPorts, suggestFaceplate } from './faceplates'
import {
  CABLE_COLORS, DEFAULT_RACK_STYLE, MAX_RACK_U, MIN_RACK_U, PORT_CABLE_TYPE, RACK_COLUMNS,
  cablesOnPort, clamp, findSlot, portCableLimit, rackWidth, uid,
} from './geometry'

const VIS_KEY = 'bl_rack_cable_visibility'
const readVis = () => { try { return localStorage.getItem(VIS_KEY) || 'hover' } catch { return 'hover' } }

/** Colour of a mount's LED: pinned by hand, or `auto` = follow the BaumLab device (monitor / last scan). */
export function resolveStatus(mount, inventoryById) {
  if (mount.status !== 'auto') return mount.status
  if (mount.device_id == null) return 'unknown'
  return inventoryById.get(mount.device_id)?.status || 'unknown'
}

const bump = s => ({ editSeq: s.editSeq + 1 })

export const useRackStore = create((set, get) => ({
  racks: [],
  mounts: [],
  cables: [],
  inventory: [],
  loading: true,
  loadError: null,
  editSeq: 0,
  savedSeq: 0,

  selectedMountId: null,
  selectedRackId: null,
  selectedCableId: null,
  hoveredMountId: null,
  cableMode: false,
  cableVisibility: readVis(),
  /** First end of a patch being drawn: {mountId, portId}. */
  cableDraft: null,
  /** Pointer position (flow coords) while a patch is dragged out of a port. */
  cableDrag: null,
  /** {mode:'new', rackId, at} | {mode:'edit', mountId} */
  mountEditor: null,
  rackEditor: null,

  // ── Load / save bookkeeping ────────────────────────────────────────────────
  setLayout: ({ racks, mounts, cables }) => set(s => ({
    racks, mounts, cables, loading: false, loadError: null, savedSeq: s.editSeq,
  })),
  setLoadError: loadError => set({ loading: false, loadError }),
  markSaved: seq => set({ savedSeq: seq }),
  setInventory: inventory => set({ inventory }),

  // ── Selection / UI ─────────────────────────────────────────────────────────
  selectMount: id => set({ selectedMountId: id, selectedRackId: null, selectedCableId: null }),
  selectRack: id => set({ selectedRackId: id, selectedMountId: null, selectedCableId: null }),
  selectCable: id => set({ selectedCableId: id, selectedMountId: null, selectedRackId: null }),
  clearSelection: () => set({ selectedMountId: null, selectedRackId: null, selectedCableId: null }),
  hoverMount: id => set({ hoveredMountId: id }),
  setCableVisibility: v => { try { localStorage.setItem(VIS_KEY, v) } catch { /* private mode */ } set({ cableVisibility: v }) },
  toggleCableMode: () => set(s => ({ cableMode: !s.cableMode, cableDraft: null, cableDrag: null })),
  openMountEditor: editor => set({ mountEditor: editor }),
  closeMountEditor: () => set({ mountEditor: null }),
  openRackEditor: id => set({ rackEditor: id }),
  closeRackEditor: () => set({ rackEditor: null }),

  // ── Racks ──────────────────────────────────────────────────────────────────
  addRack: () => {
    const { racks } = get()
    const right = racks.reduce((x, r) => Math.max(x, r.pos_x + rackWidth(r)), -80)
    const rack = {
      id: uid(), name: `Rack ${racks.length + 1}`, location: '', u_height: 24, width_standard: '19',
      numbering: 'bottom-up', style: { ...DEFAULT_RACK_STYLE }, pos_x: right + 80, pos_y: 0,
    }
    set(s => ({ racks: [...s.racks, rack], ...bump(s) }))
    return rack.id
  },

  /** `final` is false while the rack is still being dragged: move it, but count the edit once, on release. */
  moveRack: (id, pos, final = true) => set(s => ({
    racks: s.racks.map(r => (r.id === id ? { ...r, pos_x: pos.x, pos_y: pos.y } : r)),
    ...(final ? bump(s) : {}),
  })),

  /**
   * Edit a rack. Shrinking it relocates every mount the new height pushes above the
   * top rail, one at a time. Returns an error message (and changes nothing) when one
   * has nowhere to go.
   */
  updateRack: (id, patch) => {
    const s = get()
    const old = s.racks.find(r => r.id === id)
    if (!old) return 'Rack not found'
    const rack = { ...old, ...patch }
    rack.u_height = clamp(Math.round(Number(rack.u_height) || old.u_height), MIN_RACK_U, MAX_RACK_U)
    let mounts = s.mounts
    if (rack.u_height < old.u_height) {
      const inRack = mounts.filter(m => m.rack_id === id)
      let working = mounts.filter(m => m.rack_id !== id || m.u_start + m.u_height - 1 <= rack.u_height)
      for (const m of inRack.filter(m => m.u_start + m.u_height - 1 > rack.u_height)) {
        const slot = findSlot(rack, working, { ...m, u_start: rack.u_height - m.u_height + 1 }, m.id)
        if (!slot) return `“${m.label}” would not fit in ${rack.u_height}U — move or unmount something first`
        working = [...working, { ...m, ...slot }]
      }
      mounts = working
    }
    set(st => ({ racks: st.racks.map(r => (r.id === id ? rack : r)), mounts, ...bump(st) }))
    return null
  },

  deleteRack: id => set(s => {
    const gone = new Set(s.mounts.filter(m => m.rack_id === id).map(m => m.id))
    return {
      racks: s.racks.filter(r => r.id !== id),
      mounts: s.mounts.filter(m => !gone.has(m.id)),
      cables: s.cables.filter(c => !gone.has(c.from_mount_id) && !gone.has(c.to_mount_id)),
      selectedRackId: null, rackEditor: null, ...bump(s),
    }
  }),

  // ── Mounts ─────────────────────────────────────────────────────────────────
  /**
   * Put a new mount in a rack at (or nearest to) the wanted spot.
   * `fields` may carry label/device_id/faceplate_id/ports/colours; size comes from the plate unless given.
   * Returns the new id, or null when the rack is full.
   */
  addMount: (rackId, at, fields) => {
    const s = get()
    const rack = s.racks.find(r => r.id === rackId)
    if (!rack) return null
    const plate = getFaceplate(fields.faceplate_id)
    const u_height = fields.u_height ?? plate.uHeight
    const col_span = fields.col_span ?? plate.colSpan
    const desired = {
      u_start: Math.max(1, (at?.u_start ?? rack.u_height) - Math.floor((u_height - 1) / 2)),
      u_height, col_start: Math.min(at?.col_start ?? 0, RACK_COLUMNS - col_span), col_span,
    }
    const slot = findSlot(rack, s.mounts, desired)
    if (!slot) return null
    const mount = {
      id: uid(), rack_id: rackId, device_id: null, label: plate.label, status: 'auto',
      port_visibility: 'auto', color: null, text_color: null, bay_color: null, notes: null,
      ports: seedPorts(plate.id), ...fields, ...slot,
    }
    set(st => ({ mounts: [...st.mounts, mount], selectedMountId: mount.id, ...bump(st) }))
    return mount.id
  },

  mountFromInventory: (deviceId, rackId, at) => {
    const d = get().inventory.find(i => i.id === deviceId)
    if (!d) return null
    const faceplate_id = suggestFaceplate(d.device_type)
    return get().addMount(rackId, at, { device_id: d.id, label: d.label, faceplate_id, ports: seedPorts(faceplate_id) })
  },

  mountAccessory: (faceplateId, rackId, at) => {
    const plate = ACCESSORIES.find(a => a.id === faceplateId) || getFaceplate(faceplateId)
    return get().addMount(rackId, at, { faceplate_id: plate.id, label: plate.label, status: 'unknown' })
  },

  moveMount: (id, rackId, placement) => set(s => ({
    mounts: s.mounts.map(m => (m.id === id ? { ...m, rack_id: rackId, ...placement } : m)), ...bump(s),
  })),

  /**
   * Edit a mount. A size change relocates it to the nearest slot that takes the new
   * size; cables on ports that no longer exist are unplugged. Returns an error or null.
   */
  updateMount: (id, patch) => {
    const s = get()
    const old = s.mounts.find(m => m.id === id)
    if (!old) return 'Device not found'
    let next = { ...old, ...patch }
    const rackId = next.rack_id
    const rack = s.racks.find(r => r.id === rackId)
    const moved = ['u_height', 'col_span', 'u_start', 'col_start', 'rack_id'].some(k => next[k] !== old[k])
    if (moved) {
      const slot = findSlot(rack, s.mounts, next, id)
      if (!slot) return `There is no room for a ${next.u_height}U device that wide in ${rack.name}`
      next = { ...next, ...slot }
    }
    const portIds = new Set(next.ports.map(p => p.id))
    const cables = s.cables.filter(c =>
      !(c.from_mount_id === id && !portIds.has(c.from_port_id)) && !(c.to_mount_id === id && !portIds.has(c.to_port_id)))
    set(st => ({ mounts: st.mounts.map(m => (m.id === id ? next : m)), cables, ...bump(st) }))
    return null
  },

  removeMount: id => set(s => ({
    mounts: s.mounts.filter(m => m.id !== id),
    cables: s.cables.filter(c => c.from_mount_id !== id && c.to_mount_id !== id),
    selectedMountId: s.selectedMountId === id ? null : s.selectedMountId,
    mountEditor: null, ...bump(s),
  })),

  // ── Cables ─────────────────────────────────────────────────────────────────
  /** Cable two ports. Returns 'ok' | 'same' | 'full' | 'exists'. */
  connect: (a, b) => {
    const s = get()
    if (a.mountId === b.mountId && a.portId === b.portId) return 'same'
    const ma = s.mounts.find(m => m.id === a.mountId)
    const mb = s.mounts.find(m => m.id === b.mountId)
    const pa = ma?.ports.find(p => p.id === a.portId)
    if (!ma || !mb || !pa) return 'same'
    const exists = s.cables.some(c =>
      (c.from_mount_id === a.mountId && c.from_port_id === a.portId && c.to_mount_id === b.mountId && c.to_port_id === b.portId) ||
      (c.to_mount_id === a.mountId && c.to_port_id === a.portId && c.from_mount_id === b.mountId && c.from_port_id === b.portId))
    if (exists) return 'exists'
    if (cablesOnPort(s.cables, a.mountId, a.portId) >= portCableLimit(ma) ||
        cablesOnPort(s.cables, b.mountId, b.portId) >= portCableLimit(mb)) return 'full'
    const type = PORT_CABLE_TYPE[pa.type] || 'ethernet'
    const cable = {
      id: uid(), from_mount_id: a.mountId, from_port_id: a.portId, to_mount_id: b.mountId, to_port_id: b.portId,
      type, color: CABLE_COLORS[type], label: null, label_visible: false, notes: null,
    }
    set(st => ({ cables: [...st.cables, cable], ...bump(st) }))
    return 'ok'
  },

  /** Press on a port in patch mode. Closes a click-then-click patch, or starts a new one. */
  portDown: (mountId, portId, pointer) => {
    const { cableDraft, connect } = get()
    if (cableDraft) {
      // A second press closes the patch; pressing the armed port again just disarms it
      const res = connect(cableDraft, { mountId, portId })
      set({ cableDraft: null, cableDrag: null })
      return res === "same" ? null : res
    }
    set({ cableDraft: { mountId, portId }, cableDrag: { pointer, moved: false } })
    return null
  },
  /** Release over a port: closes a dragged patch. A release on the start port keeps the draft (click mode). */
  portUp: (mountId, portId) => {
    const { cableDraft, cableDrag, connect } = get()
    if (!cableDraft || !cableDrag) return null
    if (cableDraft.mountId === mountId && cableDraft.portId === portId) { set({ cableDrag: null }); return null }
    const res = connect(cableDraft, { mountId, portId })
    set({ cableDraft: null, cableDrag: null })
    return res
  },
  dragTo: pointer => set(s => (s.cableDrag ? { cableDrag: { pointer, moved: true } } : {})),
  /** Released on nothing: a dragged patch is dropped, a clicked one stays armed. */
  releaseOnNothing: () => set(s => (s.cableDrag?.moved ? { cableDraft: null, cableDrag: null } : { cableDrag: null })),
  cancelDraft: () => set({ cableDraft: null, cableDrag: null }),

  updateCable: (id, patch) => set(s => ({
    cables: s.cables.map(c => (c.id === id ? { ...c, ...patch } : c)), ...bump(s),
  })),
  removeCable: id => set(s => ({
    cables: s.cables.filter(c => c.id !== id),
    selectedCableId: s.selectedCableId === id ? null : s.selectedCableId, ...bump(s),
  })),

  /**
   * Turn UniFi links ({a, a_port, b, b_port} in BaumLab device ids) into cables between
   * racked devices. A switch port number lands on the port with that label (or index) when
   * it is free; otherwise the first free port of a matching kind is used. Device pairs that
   * are already cabled are skipped, so re-running only adds what is missing.
   */
  importLinks: links => {
    const s = get()
    const mountsByDevice = new Map()
    for (const m of s.mounts) if (m.device_id != null && m.ports.length) mountsByDevice.set(m.device_id, m)
    const cabledPairs = new Set(s.cables.map(c => [c.from_mount_id, c.to_mount_id].sort().join('|')))
    let cables = [...s.cables]
    let added = 0, skipped = 0

    const pickPort = (mount, number) => {
      const free = p => cablesOnPort(cables, mount.id, p.id) < portCableLimit(mount)
      if (number != null) {
        const byLabel = mount.ports.find(p => p.label === String(number) || p.label.replace(/\D+/g, '') === String(number))
        const byIndex = mount.ports[number - 1]
        for (const p of [byLabel, byIndex]) if (p && free(p)) return p
      }
      return mount.ports.find(p => p.type === 'rj45' && free(p)) || mount.ports.find(free)
    }

    for (const l of links) {
      const ma = mountsByDevice.get(l.a), mb = mountsByDevice.get(l.b)
      if (!ma || !mb || ma.id === mb.id) { skipped++; continue }
      const pair = [ma.id, mb.id].sort().join('|')
      if (cabledPairs.has(pair)) continue
      const pa = pickPort(ma, l.a_port), pb = pickPort(mb, l.b_port)
      if (!pa || !pb) { skipped++; continue }
      const type = PORT_CABLE_TYPE[pa.type] || 'ethernet'
      cables.push({
        id: uid(), from_mount_id: ma.id, from_port_id: pa.id, to_mount_id: mb.id, to_port_id: pb.id,
        type, color: CABLE_COLORS[type], label: l.a_port != null ? `Port ${l.a_port}` : null,
        label_visible: false, notes: 'Imported from UniFi',
      })
      cabledPairs.add(pair)
      added++
    }
    if (added) set(st => ({ cables, ...bump(st) }))
    return { added, skipped }
  },
}))
