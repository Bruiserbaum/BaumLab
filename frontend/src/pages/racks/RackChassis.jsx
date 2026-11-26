/**
 * The rack itself — frame, interior, rails, U numbers, slot lines and name — as SVG.
 * Used inside the canvas node and by the PNG export, so both look the same.
 */
import React from 'react'
import {
  FRAME_PAD_PX, HEADER_PX, INTERIOR_TOP_PX, NUMBER_GUTTER_PX, RAIL_PX, U_PX,
  chassisLeft, innerWidth, interiorLeft, rackHeight, rackStyle, rackWidth, uLabel,
} from './geometry'

export function RackChassis({ rack, selected, x, y }) {
  const st = rackStyle(rack)
  const w = rackWidth(rack), h = rackHeight(rack)
  const left = interiorLeft(rack), iw = innerWidth(rack), ih = rack.u_height * U_PX
  const cl = chassisLeft(rack)
  const holes = []
  for (let i = 0; i < rack.u_height * 3; i++) holes.push(i)

  return (
    <svg x={x} y={y} width={w} height={h} viewBox={`0 0 ${w} ${h}`} style={{ display: 'block', position: 'absolute', inset: 0, overflow: 'visible' }}>
      <rect x={cl + 1} y={1} width={w - cl - 2} height={h - 2} rx={6} fill={st.frame}
        stroke={selected ? '#1f6feb' : '#0d1117'} strokeWidth={2} />
      {st.enclosed && <rect x={cl + 4} y={4} width={w - cl - 8} height={h - 8} rx={4} fill="none" stroke="rgba(0,0,0,0.35)" strokeWidth={4} />}
      <rect x={left} y={INTERIOR_TOP_PX} width={iw} height={ih} fill={st.interior} />
      {[left - RAIL_PX, left + iw].map(rx => (
        <g key={rx}>
          <rect x={rx} y={INTERIOR_TOP_PX} width={RAIL_PX} height={ih} fill={st.rail} />
          {/* Three square cage-nut holes per U */}
          {holes.map(i => (
            <rect key={i} x={rx + RAIL_PX / 2 - 1.5} y={INTERIOR_TOP_PX + i * (U_PX / 3) + U_PX / 6 - 1.5}
              width={3} height={3} fill="rgba(0,0,0,0.5)" />
          ))}
        </g>
      ))}
      {Array.from({ length: rack.u_height }, (_, i) => {
        const u = rack.u_height - i
        const yy = INTERIOR_TOP_PX + i * U_PX
        return (
          <g key={u}>
            {i > 0 && <line x1={left} x2={left + iw} y1={yy} y2={yy} stroke="rgba(255,255,255,0.05)" />}
            {st.show_numbers && (
              <text x={NUMBER_GUTTER_PX - 4} y={yy + U_PX / 2} fontSize={9} fill="#8b949e" textAnchor="end"
                dominantBaseline="central" fontFamily="JetBrains Mono, ui-monospace, monospace">{uLabel(rack, u)}</text>
            )}
          </g>
        )
      })}
      <text x={cl + 12} y={FRAME_PAD_PX / 2 + 6 + HEADER_PX / 2 - 3} fontSize={12} fill="#e6edf3"
        dominantBaseline="central" fontFamily="Inter, system-ui, sans-serif">
        {rack.name}
        {rack.location ? <tspan fill="#8b949e">{` · ${rack.location}`}</tspan> : null}
        <tspan fill="#8b949e">{` · ${rack.u_height}U${rack.width_standard === '10' ? ' · 10"' : ''}`}</tspan>
      </text>
    </svg>
  )
}
