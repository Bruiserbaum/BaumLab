/**
 * PNG export of the whole rack layout.
 *
 * Everything on the canvas is SVG already (chassis, plates, cables), so the scene is
 * rendered once more into a single standalone <svg> with react-dom/server, drawn
 * onto a <canvas> at 2x and downloaded. No extra dependency.
 */
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { Faceplate, platePortsAlwaysOn } from './Faceplate'
import { RackChassis } from './RackChassis'
import { CableRun, resolveCables } from './CableLayer'
import { mountBox, patchedPortColors, rackHeight, rackWidth } from './geometry'
import { resolveStatus } from './store'

const PAD = 40
const CABLE_MARGIN = 100 // runs loop out to the right of their ports

export async function exportRacksPng({ racks, mounts, cables, inventory, includeCables }) {
  if (!racks.length) throw new Error('There are no racks to export')
  const minX = Math.min(...racks.map(r => r.pos_x)) - PAD
  const minY = Math.min(...racks.map(r => r.pos_y)) - PAD
  const maxX = Math.max(...racks.map(r => r.pos_x + rackWidth(r))) + PAD + (includeCables ? CABLE_MARGIN : 0)
  const maxY = Math.max(...racks.map(r => r.pos_y + rackHeight(r))) + PAD + (includeCables ? CABLE_MARGIN / 2 : 0)
  const width = Math.ceil(maxX - minX), height = Math.ceil(maxY - minY)

  const inventoryById = new Map(inventory.map(d => [d.id, d]))
  const drawn = includeCables ? cables : []
  const patched = patchedPortColors(drawn)
  const cableEnds = new Set(drawn.flatMap(c => [c.from_port_id, c.to_port_id]))

  const scene = (
    <svg xmlns="http://www.w3.org/2000/svg" width={width} height={height} viewBox={`${minX} ${minY} ${width} ${height}`}>
      <rect x={minX} y={minY} width={width} height={height} fill="#0d1117" />
      {racks.map(rack => (
        <g key={rack.id}>
          <RackChassis rack={rack} x={rack.pos_x} y={rack.pos_y} />
          {mounts.filter(m => m.rack_id === rack.id).map(m => {
            const box = mountBox(rack, m)
            return (
              <Faceplate key={m.id} x={rack.pos_x + box.x} y={rack.pos_y + box.y} width={box.width} height={box.height}
                faceplateId={m.faceplate_id} label={m.label} status={resolveStatus(m, inventoryById)} ports={m.ports}
                color={m.color} textColor={m.text_color} bayColor={m.bay_color}
                showPorts={platePortsAlwaysOn(m)} revealedPortIds={cableEnds} patchedPorts={patched} />
            )
          })}
        </g>
      ))}
      {resolveCables(racks, mounts, drawn).map(({ cable, from, to }) => (
        <CableRun key={cable.id} cable={cable} from={from} to={to} />
      ))}
    </svg>
  )

  const markup = renderToStaticMarkup(scene)
  const img = new Image()
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(markup)}`
  await img.decode()

  const scale = 2
  const canvas = document.createElement('canvas')
  canvas.width = width * scale
  canvas.height = height * scale
  const ctx = canvas.getContext('2d')
  ctx.scale(scale, scale)
  ctx.drawImage(img, 0, 0, width, height)

  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
  if (!blob) throw new Error('The browser could not create the image')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `baumlab-racks-${new Date().toISOString().slice(0, 10)}.png`
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
