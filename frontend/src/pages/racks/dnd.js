/**
 * HTML5 drag payloads for the rack view: inventory devices and accessories from the
 * tray, and mounts moved between slots/racks.
 *
 * `dragover` cannot read dataTransfer contents (only its types), so the payload of
 * the drag in flight is also kept here for the drop preview.
 */
const MIME = 'application/x-baumlab-rack'
let current = null

/** payload: {kind:'inventory', id} | {kind:'accessory', id: faceplateId} | {kind:'mount', id} */
export function startDrag(dataTransfer, payload) {
  current = payload
  dataTransfer.setData(MIME, JSON.stringify(payload))
  dataTransfer.setData('text/plain', payload.kind)
  dataTransfer.effectAllowed = 'move'
}

export const currentDrag = () => current
export const endDrag = () => { current = null }

export function readDrop(dataTransfer) {
  try { return JSON.parse(dataTransfer.getData(MIME)) } catch { return current }
}
