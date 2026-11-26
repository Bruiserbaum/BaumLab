/**
 * Front-panel templates.
 *
 * Adapted from Homelable's faceplate catalog (https://github.com/Pouzor/homelable,
 * frontend/src/rack/faceplates.ts). MIT License, Copyright (c) 2026 Remy Jardinet.
 *
 * Artwork and ports are in unit coordinates (0..1 on both axes), so a plate scales
 * with U height, rack width and zoom. Each plate keeps three bands apart: the status
 * LED (far left), the name (`labelBox`) and the artwork/ports to the right of it.
 * Templates only seed the ports — they can be edited per mount afterwards.
 *
 * Element kinds: panel (background), vents, bays (drive doors), strip (port bay),
 * outlets (power sockets — artwork only, never a cable end).
 */
import { RACK_COLUMNS, uid } from './geometry'

/** Spread `count` ports evenly across a horizontal band, wrapping every `perRow`. */
export function bank({ type, count, x, w, perRow = count, prefix = 'P', start = 1 }) {
  const rows = Math.max(1, Math.ceil(count / perRow))
  const stepX = w / perRow
  return Array.from({ length: count }, (_, i) => ({
    label: `${prefix}${start + i}`,
    type,
    x: x + stepX * ((i % perRow) + 0.5),
    y: (Math.floor(i / perRow) + 1) / (rows + 1),
  }))
}

const STEEL = '#2b323c'
const STEEL_LIGHT = '#39424f'
const BLACK_BOX = '#1b1f26'
const VENT = '#141922'
const LABEL_LEFT = { x: 0.055, w: 0.24 }
const LABEL_TIGHT = { x: 0.05, w: 0.15 }
const LABEL_SMALL = { x: 0.1, w: 0.4 }

// Desktop NAS boxes (sitting on a shelf): drive doors over a thin bottom strip that
// carries the name, LED and sockets. 5U because the canvas squashes height ~1.8x.
const NAS_BAND = 0.86
const NAS_U = 5
const NAS_REF_SPAN = RACK_COLUMNS / 3
const nasPorts = ports => ports.map(p => ({ ...p, y: NAS_BAND }))
/** A drive door is a 3.5" disk whatever the chassis, so the stack grows with the bay count. */
function nasBays(cols, colSpan = NAS_REF_SPAN) {
  const scale = NAS_REF_SPAN / colSpan
  return { kind: 'bays', x: 0.05 * scale, y: 0.07, w: cols * 0.18 * scale, h: 0.68, cols, rows: 1, fill: BLACK_BOX }
}

const full = RACK_COLUMNS

export const FACEPLATES = [
  // ── Servers ────────────────────────────────────────────────────────────────
  { id: 'server-1u', label: 'Server 1U', kind: 'device', group: 'Servers', uHeight: 1, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: STEEL }, { kind: 'vents', x: 0.32, y: 0.22, w: 0.42, h: 0.56, cols: 16, rows: 2, fill: VENT }],
    ports: bank({ type: 'rj45', count: 2, x: 0.79, w: 0.16, prefix: 'eth' }) },
  { id: 'server-1u-bays', label: 'Server 1U — 4 bays', kind: 'device', group: 'Servers', uHeight: 1, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: STEEL }, { kind: 'bays', x: 0.32, y: 0.18, w: 0.42, h: 0.64, cols: 4, rows: 1, fill: BLACK_BOX }],
    ports: bank({ type: 'rj45', count: 2, x: 0.79, w: 0.16, prefix: 'eth' }) },
  { id: 'server-2u-bays', label: 'Server 2U — 8 bays', kind: 'device', group: 'Servers', uHeight: 2, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: STEEL }, { kind: 'bays', x: 0.32, y: 0.12, w: 0.42, h: 0.76, cols: 4, rows: 2, fill: BLACK_BOX }],
    ports: [
      ...bank({ type: 'rj45', count: 4, x: 0.78, w: 0.13, perRow: 2, prefix: 'eth' }),
      ...bank({ type: 'sfp+', count: 2, x: 0.92, w: 0.06, perRow: 1, prefix: 'sfp' }),
    ] },
  { id: 'server-4u-storage', label: 'Storage 4U — 12 bays', kind: 'device', group: 'Servers', uHeight: 4, colSpan: full,
    statusLed: true, labelBox: { x: 0.055, w: 0.18 },
    elements: [{ kind: 'panel', fill: STEEL_LIGHT }, { kind: 'bays', x: 0.26, y: 0.1, w: 0.5, h: 0.8, cols: 4, rows: 3, fill: BLACK_BOX }],
    ports: bank({ type: 'rj45', count: 2, x: 0.8, w: 0.14, prefix: 'eth' }) },
  { id: 'sff-half', label: 'SFF / mini PC (half width)', kind: 'device', group: 'Servers', uHeight: 1, colSpan: full / 2,
    statusLed: true, labelBox: LABEL_SMALL,
    elements: [{ kind: 'panel', fill: STEEL_LIGHT }, { kind: 'vents', x: 0.54, y: 0.25, w: 0.24, h: 0.5, cols: 8, rows: 2, fill: VENT }],
    ports: bank({ type: 'rj45', count: 1, x: 0.82, w: 0.12, prefix: 'eth' }) },
  { id: 'mini-third', label: 'Mini node (third width)', kind: 'device', group: 'Servers', uHeight: 1, colSpan: full / 3,
    statusLed: true, labelBox: { x: 0.14, w: 0.42 },
    elements: [{ kind: 'panel', fill: STEEL_LIGHT }, { kind: 'vents', x: 0.6, y: 0.3, w: 0.16, h: 0.4, cols: 5, rows: 2, fill: VENT }],
    ports: bank({ type: 'rj45', count: 1, x: 0.8, w: 0.14, prefix: 'eth' }) },
  { id: 'pi-quarter', label: 'Raspberry Pi / SBC (quarter)', kind: 'device', group: 'Servers', uHeight: 1, colSpan: full / 4,
    statusLed: true, labelBox: { x: 0.18, w: 0.5 },
    elements: [{ kind: 'panel', fill: '#2d3a2f' }],
    ports: bank({ type: 'rj45', count: 1, x: 0.74, w: 0.2, prefix: 'eth' }) },

  // ── Network ────────────────────────────────────────────────────────────────
  { id: 'switch-8', label: 'Switch 8 ports', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    statusLed: true, alwaysShowPorts: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: BLACK_BOX }, { kind: 'strip', x: 0.32, y: 0.16, w: 0.42, h: 0.68, fill: '#11161d' }],
    ports: [
      ...bank({ type: 'rj45', count: 8, x: 0.33, w: 0.4, prefix: '' }),
      ...bank({ type: 'sfp', count: 1, x: 0.79, w: 0.08, prefix: 'sfp' }),
    ] },
  { id: 'switch-16', label: 'Switch 16 ports + 2 SFP', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    statusLed: true, alwaysShowPorts: true, labelBox: LABEL_TIGHT,
    elements: [{ kind: 'panel', fill: BLACK_BOX }, { kind: 'strip', x: 0.22, y: 0.12, w: 0.55, h: 0.76, fill: '#11161d' }],
    ports: [
      ...bank({ type: 'rj45', count: 16, x: 0.23, w: 0.53, perRow: 8, prefix: '' }),
      ...bank({ type: 'sfp+', count: 2, x: 0.8, w: 0.12, prefix: 'sfp' }),
    ] },
  { id: 'switch-24', label: 'Switch 24 ports + 2 SFP', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    statusLed: true, alwaysShowPorts: true, labelBox: LABEL_TIGHT,
    elements: [{ kind: 'panel', fill: BLACK_BOX }, { kind: 'strip', x: 0.22, y: 0.12, w: 0.55, h: 0.76, fill: '#11161d' }],
    ports: [
      ...bank({ type: 'rj45', count: 24, x: 0.23, w: 0.53, perRow: 12, prefix: '' }),
      ...bank({ type: 'sfp+', count: 2, x: 0.8, w: 0.12, prefix: 'sfp' }),
    ] },
  { id: 'switch-48', label: 'Switch 48 ports + 4 SFP+', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    statusLed: true, alwaysShowPorts: true, labelBox: LABEL_TIGHT,
    elements: [{ kind: 'panel', fill: BLACK_BOX }, { kind: 'strip', x: 0.21, y: 0.12, w: 0.56, h: 0.76, fill: '#11161d' }],
    ports: [
      ...bank({ type: 'rj45', count: 48, x: 0.22, w: 0.54, perRow: 24, prefix: '' }),
      ...bank({ type: 'sfp+', count: 4, x: 0.79, w: 0.14, perRow: 2, prefix: 'sfp' }),
    ] },
  { id: 'router-1u', label: 'Router / firewall 1U', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: '#232a34' }, { kind: 'strip', x: 0.34, y: 0.16, w: 0.4, h: 0.68, fill: '#11161d' }],
    ports: [
      ...bank({ type: 'rj45', count: 6, x: 0.35, w: 0.38, prefix: 'lan' }),
      ...bank({ type: 'sfp+', count: 1, x: 0.79, w: 0.08, prefix: 'sfp' }),
    ] },
  { id: 'patch-24', label: 'Patch panel 24', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    alwaysShowPorts: true, labelBox: { x: 0.02, w: 0.16 },
    elements: [{ kind: 'panel', fill: '#3a3f47' }, { kind: 'strip', x: 0.2, y: 0.14, w: 0.78, h: 0.72, fill: '#22262c' }],
    ports: bank({ type: 'rj45', count: 24, x: 0.21, w: 0.76, prefix: '' }) },
  { id: 'patch-fiber-12', label: 'Fiber panel 12 (LC)', kind: 'device', group: 'Network', uHeight: 1, colSpan: full,
    alwaysShowPorts: true, labelBox: { x: 0.02, w: 0.16 },
    elements: [{ kind: 'panel', fill: '#3a3f47' }, { kind: 'strip', x: 0.2, y: 0.16, w: 0.6, h: 0.68, fill: '#22262c' }],
    ports: bank({ type: 'sfp', count: 12, x: 0.21, w: 0.58, prefix: 'lc' }) },

  // ── Storage ────────────────────────────────────────────────────────────────
  { id: 'nas-2u', label: 'NAS 2U — 8 bays', kind: 'device', group: 'Storage', uHeight: 2, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: '#262c35' }, { kind: 'bays', x: 0.32, y: 0.12, w: 0.42, h: 0.76, cols: 4, rows: 2, fill: BLACK_BOX }],
    ports: [
      ...bank({ type: 'rj45', count: 2, x: 0.79, w: 0.12, perRow: 1, prefix: 'eth' }),
      ...bank({ type: 'sfp+', count: 1, x: 0.93, w: 0.05, prefix: 'sfp' }),
    ] },
  { id: 'nas-desktop-2', label: 'Desktop NAS — 2 bays', kind: 'device', group: 'Storage', uHeight: NAS_U, colSpan: full / 6,
    statusLed: true, labelBox: { x: 0.26, w: 0.4, y: NAS_BAND },
    elements: [{ kind: 'panel', fill: '#262c35' }, nasBays(2, full / 6)],
    ports: nasPorts(bank({ type: 'rj45', count: 1, x: 0.7, w: 0.26, prefix: 'eth' })) },
  { id: 'nas-desktop-4', label: 'Desktop NAS — 4 bays', kind: 'device', group: 'Storage', uHeight: NAS_U, colSpan: full / 3,
    statusLed: true, labelBox: { x: 0.13, w: 0.42, y: NAS_BAND },
    elements: [{ kind: 'panel', fill: '#262c35' }, nasBays(4)],
    ports: nasPorts(bank({ type: 'rj45', count: 2, x: 0.6, w: 0.34, prefix: 'eth' })) },
  { id: 'nas-desktop-5', label: 'Desktop NAS — 5 bays', kind: 'device', group: 'Storage', uHeight: NAS_U, colSpan: full / 3,
    statusLed: true, labelBox: { x: 0.13, w: 0.42, y: NAS_BAND },
    elements: [{ kind: 'panel', fill: '#262c35' }, nasBays(5)],
    ports: nasPorts([
      ...bank({ type: 'rj45', count: 2, x: 0.58, w: 0.24, prefix: 'eth' }),
      ...bank({ type: 'sfp+', count: 1, x: 0.84, w: 0.12, prefix: 'sfp' }),
    ]) },

  // ── Power ──────────────────────────────────────────────────────────────────
  { id: 'ups-2u', label: 'UPS 2U', kind: 'device', group: 'Power', uHeight: 2, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [
      { kind: 'panel', fill: '#1f242c' },
      { kind: 'vents', x: 0.34, y: 0.22, w: 0.26, h: 0.56, cols: 10, rows: 3, fill: VENT },
      { kind: 'outlets', x: 0.64, y: 0.28, w: 0.32, h: 0.44, count: 4 },
    ],
    ports: [] },
  { id: 'pdu-1u', label: 'PDU 1U — 8 outlets', kind: 'device', group: 'Power', uHeight: 1, colSpan: full,
    statusLed: true, labelBox: LABEL_LEFT,
    elements: [{ kind: 'panel', fill: '#1f242c' }, { kind: 'outlets', x: 0.32, y: 0.22, w: 0.64, h: 0.56, count: 8 }],
    ports: [] },

  // ── Accessories ────────────────────────────────────────────────────────────
  { id: 'blank-1u', label: 'Blank panel 1U', kind: 'accessory', group: 'Accessories', uHeight: 1, colSpan: full,
    labelBox: { x: 0.04, w: 0.4 }, elements: [{ kind: 'panel', fill: '#30363d' }], ports: [] },
  { id: 'blank-2u', label: 'Blank panel 2U', kind: 'accessory', group: 'Accessories', uHeight: 2, colSpan: full,
    labelBox: { x: 0.04, w: 0.4 }, elements: [{ kind: 'panel', fill: '#30363d' }], ports: [] },
  { id: 'shelf-1u', label: 'Shelf 1U', kind: 'accessory', group: 'Accessories', uHeight: 1, colSpan: full,
    labelBox: { x: 0.04, w: 0.4 },
    elements: [{ kind: 'panel', fill: '#3a4048' }, { kind: 'strip', x: 0.46, y: 0.58, w: 0.5, h: 0.26, fill: '#242a31' }],
    ports: [] },
  { id: 'cable-manager-1u', label: 'Cable manager 1U', kind: 'accessory', group: 'Accessories', uHeight: 1, colSpan: full,
    labelBox: { x: 0.04, w: 0.3 },
    elements: [{ kind: 'panel', fill: '#2a3038' }, { kind: 'vents', x: 0.36, y: 0.24, w: 0.6, h: 0.52, cols: 8, rows: 1, fill: '#161b22' }],
    ports: [] },
]

const BY_ID = new Map(FACEPLATES.map(f => [f.id, f]))

export const getFaceplate = id => BY_ID.get(id) ?? FACEPLATES[0]
export const hasPortBay = id => getFaceplate(id).elements.some(el => el.kind === 'strip')
export const ACCESSORIES = FACEPLATES.filter(f => f.kind === 'accessory')

/** Fresh port list (with ids) from a template. */
export const seedPorts = id => getFaceplate(id).ports.map(p => ({ ...p, id: uid() }))

/** Plate proposed for a BaumLab device, from its scanned/typed device_type. */
const BY_TYPE = [
  [/patch/, 'patch-24'],
  [/pdu/, 'pdu-1u'],
  [/ups/, 'ups-2u'],
  [/router|firewall|gateway|udm|usg|ugw|opnsense|pfsense/, 'router-1u'],
  [/switch|usw|network-device/, 'switch-24'],
  [/nas|synology|truenas|unraid|qnap/, 'nas-2u'],
  [/raspberry|pi\b|sbc/, 'pi-quarter'],
  [/proxmox|hypervisor|esx/, 'server-2u-bays'],
  [/server/, 'server-1u-bays'],
  [/apple|mac|pc|desktop|computer|nuc/, 'sff-half'],
  [/ap\b|access.?point|uap|camera|iot/, 'mini-third'],
]
export function suggestFaceplate(deviceType) {
  const t = (deviceType || '').toLowerCase()
  for (const [re, id] of BY_TYPE) if (re.test(t)) return id
  return 'server-1u'
}

export function faceplateGroups() {
  const groups = []
  for (const plate of FACEPLATES) {
    const g = groups.find(x => x.group === plate.group)
    if (g) g.items.push(plate)
    else groups.push({ group: plate.group, items: [plate] })
  }
  return groups
}
