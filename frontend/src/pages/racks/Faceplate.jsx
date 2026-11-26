/**
 * Draws a device front panel from its template, as SVG.
 * Adapted from Homelable (https://github.com/Pouzor/homelable, frontend/src/rack/components/Faceplate.tsx).
 * MIT License, Copyright (c) 2026 Remy Jardinet.
 *
 * The status LED, name and socket artwork keep a fixed pixel size whatever the U
 * height, so plates of different heights line up instead of scaling apart.
 */
import React, { memo, useId } from 'react'
import { getFaceplate } from './faceplates'
import { STATUS_COLORS, U_PX } from './geometry'

const LED_X = 9
const LED_R = 3
const PORT_W = U_PX * 0.3
const ACCENT = '#1f6feb'
const OUTLINE = '#0d1117'
const RECESS = '#0b0e13'
const BEZEL = '#8b949e'

function portShape(type, scale = 1) {
  const w = PORT_W * scale
  return type === 'rj45' ? { w, h: w * 0.92 } : { w: w * 1.15, h: w * 0.62 }
}

/** RJ45 silhouette with the latch slot cut into the top, centred on (0,0). */
function rj45Path(w, h) {
  const left = -w / 2, top = -h / 2, nw = w * 0.4, nh = h * 0.4, sh = (w - nw) / 2
  return `M ${left} ${top + nh} h ${sh} v ${-nh} h ${nw} v ${nh} h ${sh} v ${h - nh} h ${-w} Z`
}

/** Dark or light ink, whichever reads on the plate (unless the user picked one). */
export function plateTextColor(fill, override) {
  if (override) return override
  const hex = (fill || '').replace('#', '')
  if (hex.length < 6) return '#e6edf3'
  const [r, g, b] = [0, 2, 4].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
  return lum > 0.55 ? '#0d1117' : '#e6edf3'
}

function drawElement(el, i, w, h, bayFill) {
  switch (el.kind) {
    case 'vents': {
      const cw = (el.w * w) / el.cols, ch = (el.h * h) / el.rows, cells = []
      for (let r = 0; r < el.rows; r++) for (let c = 0; c < el.cols; c++) {
        cells.push(<rect key={`${r}-${c}`} x={el.x * w + c * cw + cw * 0.15} y={el.y * h + r * ch + ch * 0.15}
          width={Math.max(1, cw * 0.7)} height={Math.max(1, ch * 0.7)} rx={1} fill={el.fill || '#141922'} />)
      }
      return <g key={i}>{cells}</g>
    }
    case 'bays': {
      const cw = (el.w * w) / el.cols, ch = (el.h * h) / el.rows
      const rx = Math.max(1.5, Math.min(cw, ch) * 0.14), cells = []
      for (let r = 0; r < el.rows; r++) for (let c = 0; c < el.cols; c++) {
        cells.push(<rect key={`${r}-${c}`} x={el.x * w + c * cw + 1} y={el.y * h + r * ch + 1}
          width={Math.max(2, cw - 2)} height={Math.max(2, ch - 2)} rx={rx}
          fill={el.fill || '#1b1f26'} stroke={OUTLINE} strokeWidth={0.5} />)
      }
      return <g key={i}>{cells}</g>
    }
    case 'strip':
      return <rect key={i} x={el.x * w} y={el.y * h} width={el.w * w} height={el.h * h} rx={2} fill={bayFill || el.fill} />
    case 'outlets': {
      const slotW = (el.w * w) / el.count
      const ow = Math.min(slotW * 0.72, el.h * h * 0.9)
      const oh = Math.min(el.h * h, ow * 0.85)
      const cy = el.y * h + (el.h * h) / 2
      const pw = Math.max(0.8, ow * 0.12), ph = Math.max(1, oh * 0.3)
      return (
        <g key={i}>
          {Array.from({ length: el.count }, (_, n) => {
            const cx = el.x * w + slotW * (n + 0.5)
            return (
              <g key={n}>
                <rect x={cx - ow / 2} y={cy - oh / 2} width={ow} height={oh} rx={1.5} fill={RECESS} stroke="#4b535e" strokeWidth={0.8} />
                {[-0.26, 0, 0.26].map(k => (
                  <rect key={k} x={cx + ow * k - pw / 2} y={cy - ph / 2} width={pw} height={ph} fill="#4b535e" />
                ))}
              </g>
            )
          })}
        </g>
      )
    }
    default:
      return null
  }
}

/**
 * Props:
 *  faceplateId, label, status ('online'|'offline'|'unknown'), ports, width, height
 *  x/y           — position when nested inside another <svg> (PNG export)
 *  color / textColor / bayColor — per-mount overrides
 *  selected      — accent outline
 *  showPorts     — draw every socket; otherwise only `revealedPortIds` (cable ends) are drawn
 *  interactivePorts — sockets take the pointer (patch mode)
 *  patchedPorts  — Map(portId → cable colour) for the socket bezel
 *  draftPortId   — the socket a half-drawn patch starts from
 *  portScale     — enlarge sockets (port editor)
 */
export const Faceplate = memo(function Faceplate({
  faceplateId, label, status = 'unknown', ports = [], width, height, x, y,
  color, textColor, bayColor, selected, showPorts, revealedPortIds, interactivePorts,
  patchedPorts, draftPortId, portScale, onPortPointerDown, onPortPointerUp,
}) {
  const t = getFaceplate(faceplateId)
  const clipId = useId().replace(/:/g, '')
  const panel = t.elements.find(e => e.kind === 'panel')
  const fill = color || panel?.fill || '#2b323c'
  const ink = plateTextColor(fill, textColor)
  const labelX = t.labelBox.x * width
  const labelW = t.labelBox.w * width
  const bandY = (t.labelBox.y ?? 0.5) * height
  const fontSize = Math.max(8, Math.min(11, height * 0.42))

  return (
    <svg x={x} y={y} width={width} height={height} viewBox={`0 0 ${width} ${height}`} style={{ display: 'block', overflow: 'visible' }}>
      <defs>
        <clipPath id={clipId}><rect x={labelX} y={0} width={labelW} height={height} /></clipPath>
      </defs>
      <rect x={0.5} y={0.5} width={width - 1} height={height - 1} rx={2} fill={fill}
        stroke={selected ? ACCENT : OUTLINE} strokeWidth={selected ? 1.5 : 1} />
      {/* Mounting ears */}
      <rect x={1.5} y={height * 0.3} width={2.5} height={height * 0.4} rx={1} fill={OUTLINE} opacity={0.55} />
      <rect x={width - 4} y={height * 0.3} width={2.5} height={height * 0.4} rx={1} fill={OUTLINE} opacity={0.55} />

      {t.elements.map((el, i) => drawElement(el, i, width, height, bayColor))}

      {t.statusLed && <circle cx={LED_X} cy={bandY} r={LED_R} fill={STATUS_COLORS[status] || STATUS_COLORS.unknown} />}

      {labelW > 24 && height >= 14 && (
        <text x={labelX} y={bandY} clipPath={`url(#${clipId})`} fontSize={fontSize} fill={ink}
          dominantBaseline="central" fontFamily="Inter, system-ui, sans-serif">{label}</text>
      )}

      {ports.map(port => {
        if (!showPorts && !interactivePorts && !revealedPortIds?.has(port.id)) return null
        const patch = patchedPorts?.get(port.id)
        const isDraft = draftPortId === port.id
        const { w, h } = portShape(port.type, portScale)
        const stroke = isDraft ? ACCENT : patch || BEZEL
        const sw = isDraft ? 1.4 : 0.9
        return (
          <g key={port.id} transform={`translate(${port.x * width} ${port.y * height})`}
            style={{ cursor: interactivePorts ? 'crosshair' : undefined, pointerEvents: interactivePorts ? 'auto' : 'none' }}
            onPointerDown={interactivePorts ? e => { e.stopPropagation(); e.preventDefault(); onPortPointerDown?.(port.id) } : undefined}
            onPointerUp={interactivePorts ? e => { e.stopPropagation(); onPortPointerUp?.(port.id) } : undefined}>
            {interactivePorts && <circle r={Math.max(w, h) * 0.85} fill="transparent" />}
            {port.type === 'rj45' ? (
              <path d={rj45Path(w, h)} fill={RECESS} stroke={stroke} strokeWidth={sw} strokeLinejoin="round" />
            ) : (
              <>
                <rect x={-w / 2} y={-h / 2} width={w} height={h} rx={1} fill={RECESS} stroke={stroke} strokeWidth={sw} />
                <rect x={-w / 2 + w * 0.18} y={-h / 2 + h * 0.3} width={w * 0.64} height={Math.max(0.8, h * 0.22)} fill={stroke} opacity={0.65} />
              </>
            )}
            <title>{`${port.label || '(no label)'} · ${port.type}`}</title>
          </g>
        )
      })}
    </svg>
  )
})

/** Whether a mount draws all its sockets by default (patch-facing gear) or only when focused. */
export function platePortsAlwaysOn(mount) {
  if (mount.port_visibility === 'always') return true
  if (mount.port_visibility === 'hover') return false
  return !!getFaceplate(mount.faceplate_id).alwaysShowPorts
}
