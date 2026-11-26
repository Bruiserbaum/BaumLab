/**
 * Rack geometry: pure maths, no React.
 *
 * Adapted from Homelable's rack canvas (https://github.com/Pouzor/homelable,
 * frontend/src/rack/layout.ts). MIT License, Copyright (c) 2026 Remy Jardinet.
 *
 * Vertical: `u_start` is 1-based and ALWAYS counted from the bottom rail. A rack's
 * `numbering` only changes the printed labels, never storage.
 * Horizontal: a 12-column grid. Full = 12, half = 6, third = 4, quarter = 3.
 */

export const RACK_COLUMNS = 12
/** Pixel height of one rack unit at zoom 1. */
export const U_PX = 24
/** Usable width per rack standard. */
export const INNER_WIDTH_PX = { 19: 456, 10: 264 }
export const RAIL_PX = 14
export const NUMBER_GUTTER_PX = 22
export const FRAME_PAD_PX = 10
export const HEADER_PX = 20
export const INTERIOR_TOP_PX = FRAME_PAD_PX + HEADER_PX
export const MIN_RACK_U = 1
export const MAX_RACK_U = 48
/** A patch panel port is a pass-through: the wall run and the patch both hang off it. */
export const PATCH_PANEL_PORT_CABLES = 2

export const DEFAULT_RACK_STYLE = {
  frame: '#1c2129',
  rail: '#39424f',
  interior: '#0d1117',
  show_numbers: true,
  enclosed: false,
}

export const STATUS_COLORS = { online: '#39d353', offline: '#f85149', unknown: '#8b949e' }
export const CABLE_COLORS = { ethernet: '#39d353', fiber: '#f0a500' }
export const CABLE_COLOR_PRESETS = [
  '#39d353', '#00d4ff', '#f0a500', '#f85149', '#a855f7',
  '#e3b341', '#3b82f6', '#8b949e', '#f2f2f2', '#161b22',
]
export const PORT_CABLE_TYPE = { rj45: 'ethernet', sfp: 'fiber', 'sfp+': 'fiber' }

export const WIDTH_OPTIONS = [
  { span: 12, label: 'Full width' },
  { span: 6, label: 'Half' },
  { span: 4, label: 'Third' },
  { span: 3, label: 'Quarter' },
  { span: 2, label: 'Sixth' },
]

/** Short random id. `crypto.randomUUID` only exists on https/localhost, and BaumLab is often on plain http. */
export function uid() {
  const bytes = new Uint8Array(12)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
}

export const clamp = (v, min, max) => Math.min(max, Math.max(min, v))

export const rackStyle = rack => ({ ...DEFAULT_RACK_STYLE, ...(rack.style || {}) })
export const innerWidth = rack => INNER_WIDTH_PX[rack.width_standard] ?? INNER_WIDTH_PX[19]
export const columnWidth = rack => innerWidth(rack) / RACK_COLUMNS
const gutter = rack => (rackStyle(rack).show_numbers ? NUMBER_GUTTER_PX : 0)

/** Total node width, gutter and frame included. */
export const rackWidth = rack => gutter(rack) + RAIL_PX * 2 + innerWidth(rack) + FRAME_PAD_PX * 2
export const rackHeight = rack => rack.u_height * U_PX + INTERIOR_TOP_PX + FRAME_PAD_PX
/** X of the usable area's left edge, relative to the rack. */
export const interiorLeft = rack => gutter(rack) + FRAME_PAD_PX + RAIL_PX
export const chassisLeft = rack => gutter(rack)

/** Y of a mount's top edge, relative to the rack. */
export function uToY(rack, uStart, uHeight) {
  const topU = uStart + uHeight - 1
  return INTERIOR_TOP_PX + (rack.u_height - topU) * U_PX
}

/** Which U a point sits on (y relative to the rack), clamped into the rack. */
export function yToU(rack, y) {
  const fromTop = Math.floor((y - INTERIOR_TOP_PX) / U_PX)
  return clamp(rack.u_height - fromTop, 1, rack.u_height)
}

export function xToCol(rack, x) {
  return clamp(Math.floor((x - interiorLeft(rack)) / columnWidth(rack)), 0, RACK_COLUMNS - 1)
}

/** Printed label for U `u`, honouring the rack's numbering direction. */
export function uLabel(rack, u) {
  return rack.numbering === 'top-down' ? rack.u_height - u + 1 : u
}

/** Mount box relative to the rack. */
export function mountBox(rack, m) {
  const col = columnWidth(rack)
  return {
    x: interiorLeft(rack) + m.col_start * col,
    y: uToY(rack, m.u_start, m.u_height),
    width: m.col_span * col,
    height: m.u_height * U_PX,
  }
}

/** Port centre in canvas coordinates (rack position included). */
export function portPosition(rack, mount, port) {
  const box = mountBox(rack, mount)
  return {
    x: rack.pos_x + box.x + port.x * box.width,
    y: rack.pos_y + box.y + port.y * box.height,
  }
}

// ── Occupancy ────────────────────────────────────────────────────────────────

function overlaps(a, b) {
  return a.u_start < b.u_start + b.u_height && b.u_start < a.u_start + a.u_height &&
    a.col_start < b.col_start + b.col_span && b.col_start < a.col_start + a.col_span
}

export function isInBounds(rack, p) {
  return p.u_start >= 1 && p.u_height >= 1 && p.u_start + p.u_height - 1 <= rack.u_height &&
    p.col_start >= 0 && p.col_span >= 1 && p.col_start + p.col_span <= RACK_COLUMNS
}

/** True when the placement fits and hits nothing. `ignoreId` skips the mount being moved. */
export function canPlace(rack, mounts, p, ignoreId) {
  if (!isInBounds(rack, p)) return false
  return !mounts.some(m => m.rack_id === rack.id && m.id !== ignoreId && overlaps(p, m))
}

/**
 * Nearest valid placement for a drop: the target U first, then walking outwards,
 * trying the wanted column and then every other column run on each U.
 * Null when the rack has no room for it at all.
 */
export function findSlot(rack, mounts, desired, ignoreId) {
  const maxU = rack.u_height - desired.u_height + 1
  if (maxU < 1 || desired.col_span > RACK_COLUMNS) return null
  const colStart = clamp(desired.col_start, 0, RACK_COLUMNS - desired.col_span)
  const targetU = clamp(desired.u_start, 1, maxU)
  for (let offset = 0; offset < rack.u_height; offset++) {
    for (const u of offset === 0 ? [targetU] : [targetU - offset, targetU + offset]) {
      if (u < 1 || u > maxU) continue
      const wanted = { ...desired, u_start: u, col_start: colStart }
      if (canPlace(rack, mounts, wanted, ignoreId)) return wanted
      for (let c = 0; c <= RACK_COLUMNS - desired.col_span; c++) {
        const shifted = { ...desired, u_start: u, col_start: c }
        if (canPlace(rack, mounts, shifted, ignoreId)) return shifted
      }
    }
  }
  return null
}

/** Free U count: a U is free only when every column on it is free. */
export function freeUnits(rack, mounts) {
  let free = 0
  for (let u = 1; u <= rack.u_height; u++) {
    if (!mounts.some(m => m.rack_id === rack.id && u >= m.u_start && u < m.u_start + m.u_height)) free++
  }
  return free
}

// ── Cables ───────────────────────────────────────────────────────────────────

/** Slack loop: runs bulge out to the right, more so over long vertical runs. */
function bulgeFor(a, b) {
  return Math.min(90, 18 + Math.abs(b.y - a.y) * 0.45)
}

export function cablePath(a, b) {
  const k = bulgeFor(a, b)
  return `M ${a.x} ${a.y} C ${a.x + k} ${a.y + k * 0.4}, ${b.x + k} ${b.y + k * 0.4}, ${b.x} ${b.y}`
}

/** Midpoint of the same cubic at t = 0.5 — where a cable's label hangs. */
export function cableMidpoint(a, b) {
  const k = bulgeFor(a, b)
  const c1 = { x: a.x + k, y: a.y + k * 0.4 }
  const c2 = { x: b.x + k, y: b.y + k * 0.4 }
  return { x: (a.x + 3 * c1.x + 3 * c2.x + b.x) / 8, y: (a.y + 3 * c1.y + 3 * c2.y + b.y) / 8 }
}

/** How many cables a port on this plate takes. */
export const portCableLimit = mount => (mount.faceplate_id.startsWith('patch-') ? PATCH_PANEL_PORT_CABLES : 1)

export function cablesOnPort(cables, mountId, portId) {
  return cables.filter(c => (c.from_mount_id === mountId && c.from_port_id === portId) ||
    (c.to_mount_id === mountId && c.to_port_id === portId)).length
}

// ── Port placement (editor) ──────────────────────────────────────────────────

export const PORT_EDGE_INSET = 0.03
export const clampPort = ({ x, y }) => ({
  x: clamp(x, PORT_EDGE_INSET, 1 - PORT_EDGE_INSET),
  y: clamp(y, PORT_EDGE_INSET, 1 - PORT_EDGE_INSET),
})

/** Pull a dragged port onto the nearest peer's row/column within `px` pixels, each axis on its own. */
export function snapToPeers(pos, peers, width, height, px = 6) {
  const p = clampPort(pos)
  const near = (v, values, t) => {
    let best = null, bestD = t
    for (const c of values) { const d = Math.abs(c - v); if (d <= bestD) { best = c; bestD = d } }
    return best
  }
  const gx = near(p.x, peers.map(q => q.x), width > 0 ? px / width : 0)
  const gy = near(p.y, peers.map(q => q.y), height > 0 ? px / height : 0)
  return { x: gx ?? p.x, y: gy ?? p.y, guideX: gx, guideY: gy }
}

/** Where a newly added port lands: continue the last row, wrap at the right edge. */
export function nextPortSpot(ports) {
  const last = ports[ports.length - 1]
  if (!last) return { x: 0.5, y: 0.5 }
  const x = last.x + 0.06
  if (x <= 1 - PORT_EDGE_INSET) return { x, y: last.y }
  return clampPort({ x: PORT_EDGE_INSET, y: last.y + 0.2 })
}

// ── What is drawn ────────────────────────────────────────────────────────────

/**
 * Cables to draw. Patch mode and 'always' show every run; 'hover' shows the runs of
 * the hovered/selected device; 'hidden' shows none. The selected cable is always
 * drawn — its panel is open, and editing a run nobody can see reads as a bug.
 */
export function visibleCables(cables, { visibility, cableMode, focusMountId, selectedCableId }) {
  if (cableMode || visibility === 'always') return cables
  return cables.filter(c => c.id === selectedCableId ||
    (visibility === 'hover' && focusMountId && (c.from_mount_id === focusMountId || c.to_mount_id === focusMountId)))
}

/** Port id → colour of the first cable on it. */
export function patchedPortColors(cables) {
  const out = new Map()
  for (const c of cables) {
    if (!out.has(c.from_port_id)) out.set(c.from_port_id, c.color)
    if (!out.has(c.to_port_id)) out.set(c.to_port_id, c.color)
  }
  return out
}
