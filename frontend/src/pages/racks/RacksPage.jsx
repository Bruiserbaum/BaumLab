/**
 * Racks: the physical view. Gear drawn to the U on 19"/10" racks, wearing front-panel
 * faceplates, patched port to port, with status lights fed by BaumLab's monitors.
 *
 * The rack view's design (12-column U grid, faceplate templates in unit coordinates,
 * port-to-port cables) follows Homelable's rack canvas — https://github.com/Pouzor/homelable
 * (MIT License, Copyright (c) 2026 Remy Jardinet).
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ReactFlow, { Background, Controls, ReactFlowProvider, useReactFlow } from 'reactflow'
import 'reactflow/dist/style.css'
import { useApi } from '../../auth'
import { CableLayer } from './CableLayer'
import { CablePanel } from './CablePanel'
import { Faceplate } from './Faceplate'
import { RackDeviceModal } from './RackDeviceModal'
import { RackNode } from './RackNode'
import { RackSettingsModal } from './RackSettingsModal'
import { ACCESSORIES, seedPorts } from './faceplates'
import { columnWidth, freeUnits, rackHeight, rackWidth, U_PX } from './geometry'
import { endDrag, startDrag } from './dnd'
import { exportRacksPng } from './exportPng'
import { notify, Toasts } from './notify'
import { useRackStore } from './store'

const nodeTypes = { rack: RackNode }
const AUTOSAVE_KEY = 'bl_rack_autosave'
const readAutosave = () => { try { return localStorage.getItem(AUTOSAVE_KEY) !== '0' } catch { return true } }

export default function RacksPage() {
  return (
    <ReactFlowProvider>
      <RacksInner />
      <Toasts />
    </ReactFlowProvider>
  )
}

function RacksInner() {
  const api = useApi()
  const racks = useRackStore(s => s.racks)
  const mounts = useRackStore(s => s.mounts)
  const cables = useRackStore(s => s.cables)
  const inventory = useRackStore(s => s.inventory)
  const loading = useRackStore(s => s.loading)
  const loadError = useRackStore(s => s.loadError)
  const editSeq = useRackStore(s => s.editSeq)
  const savedSeq = useRackStore(s => s.savedSeq)
  const cableMode = useRackStore(s => s.cableMode)
  const visibility = useRackStore(s => s.cableVisibility)
  const selectedCableId = useRackStore(s => s.selectedCableId)
  const selectedRackId = useRackStore(s => s.selectedRackId)
  const selectedMountId = useRackStore(s => s.selectedMountId)
  const draft = useRackStore(s => s.cableDraft)
  const dragging = useRackStore(s => s.cableDrag != null)
  const store = useRackStore.getState()

  const { fitView, screenToFlowPosition } = useReactFlow()
  const [autosave, setAutosave] = useState(readAutosave)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [importing, setImporting] = useState(false)
  const dirty = editSeq !== savedSeq

  // ── Load ───────────────────────────────────────────────────────────────────
  const loadInventory = useCallback(async () => {
    const r = await api('/api/racks/inventory')
    if (r.ok) useRackStore.getState().setInventory(await r.json())
  }, [api])
  const loadRef = useRef(loadInventory)
  loadRef.current = loadInventory

  useEffect(() => {
    let cancelled = false
    useRackStore.setState({ loading: true, mountEditor: null, rackEditor: null, cableMode: false, cableDraft: null, cableDrag: null })
    ;(async () => {
      try {
        const [layout] = await Promise.all([api('/api/racks'), loadInventory()])
        if (!layout.ok) throw new Error(`HTTP ${layout.status}`)
        const data = await layout.json()
        if (!cancelled) useRackStore.getState().setLayout(data)
      } catch (e) {
        if (!cancelled) useRackStore.getState().setLoadError(String(e.message || e))
      }
    })()
    // Status lights follow the monitors: refresh the inventory now and then
    const t = setInterval(() => loadRef.current(), 30000)
    return () => { cancelled = true; clearInterval(t) }
    // Once per visit: re-running on an auth re-render would reload over unsaved edits
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Fit the racks into view once per load
  const fitted = useRef(false)
  useEffect(() => {
    if (loading || fitted.current || !racks.length) return
    fitted.current = true
    requestAnimationFrame(() => fitView({ padding: 0.12 }))
  }, [loading, racks.length, fitView])

  // ── Save ───────────────────────────────────────────────────────────────────
  const save = useCallback(async ({ keepalive = false } = {}) => {
    const s = useRackStore.getState()
    const seq = s.editSeq
    setSaving(true)
    try {
      const r = await api('/api/racks', {
        method: 'PUT', keepalive,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ racks: s.racks, mounts: s.mounts, cables: s.cables }),
      })
      if (!r.ok) {
        const body = await r.json().catch(() => ({}))
        const detail = Array.isArray(body.detail) ? body.detail.map(d => d.msg).join('; ') : body.detail
        throw new Error(detail || `HTTP ${r.status}`)
      }
      useRackStore.getState().markSaved(seq)
      setSaveError('')
      loadInventory()
    } catch (e) {
      setSaveError(String(e.message || e))
    } finally {
      setSaving(false)
    }
  }, [api, loadInventory])

  useEffect(() => {
    if (!autosave || !dirty || loading || saveError) return
    const t = setTimeout(() => save(), 1500)
    return () => clearTimeout(t)
  }, [autosave, dirty, editSeq, loading, save, saveError])

  // Leaving with unsaved edits: warn on reload/close; save on in-app navigation when autosave is on
  const latest = useRef({ dirty, autosave, save })
  latest.current = { dirty, autosave, save }
  useEffect(() => {
    const onBeforeUnload = e => { if (latest.current.dirty) { e.preventDefault(); e.returnValue = '' } }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => {
      window.removeEventListener('beforeunload', onBeforeUnload)
      if (latest.current.dirty && latest.current.autosave) latest.current.save({ keepalive: true })
    }
  }, [])

  // ── Patch drag + keyboard ──────────────────────────────────────────────────
  useEffect(() => {
    if (!dragging) return
    const move = e => useRackStore.getState().dragTo(screenToFlowPosition({ x: e.clientX, y: e.clientY }))
    const up = () => useRackStore.getState().releaseOnNothing()
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    return () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
  }, [dragging, screenToFlowPosition])

  useEffect(() => {
    const onKey = e => {
      const tag = e.target?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable) return
      const s = useRackStore.getState()
      if (s.mountEditor || s.rackEditor) return
      if (s.selectedCableId && (e.key === 'Delete' || e.key === 'Backspace')) { e.preventDefault(); s.removeCable(s.selectedCableId) }
      else if (e.key === 'Escape') { s.cancelDraft(); s.clearSelection() }
      else if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); save() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [save])

  // ── Canvas ─────────────────────────────────────────────────────────────────
  const nodes = useMemo(() => racks.map(r => ({
    id: r.id, type: 'rack', position: { x: r.pos_x, y: r.pos_y }, data: {},
    draggable: !cableMode, selectable: false,
    style: { width: rackWidth(r), height: rackHeight(r) },
  })), [racks, cableMode])

  const onNodesChange = useCallback(changes => {
    for (const c of changes) {
      if (c.type === 'position' && c.position) useRackStore.getState().moveRack(c.id, c.position, false)
      if (c.type === 'position' && c.dragging === false) useRackStore.setState(s => ({ editSeq: s.editSeq + 1 }))
    }
  }, [])

  // ── Toolbar actions ────────────────────────────────────────────────────────
  const targetRack = selectedRackId || mounts.find(m => m.id === selectedMountId)?.rack_id || racks[0]?.id
  const addDevice = () => {
    if (!targetRack) { notify('Add a rack first'); return }
    store.openMountEditor({ mode: 'new', rackId: targetRack, at: { u_start: racks.find(r => r.id === targetRack).u_height, col_start: 0 } })
  }

  const importUnifi = async () => {
    setImporting(true)
    try {
      const r = await api('/api/racks/unifi-links')
      const body = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`)
      const { added, skipped } = useRackStore.getState().importLinks(body)
      if (added) notify(`Added ${added} cable${added > 1 ? 's' : ''} from UniFi${skipped ? ` (${skipped} link${skipped > 1 ? 's' : ''} skipped — one end isn’t racked or has no free port)` : ''}`, 'ok')
      else notify(body.length
        ? `Nothing new to add. UniFi reported ${body.length} wired link${body.length > 1 ? 's' : ''}; ${skipped ? `${skipped} have an end that isn’t racked, ` : ''}the rest are already cabled.`
        : 'UniFi did not report any wired links between known devices.', 'info')
    } catch (e) {
      notify(`UniFi import failed: ${e.message}`)
    } finally {
      setImporting(false)
    }
  }

  const exportPng = async () => {
    try {
      await exportRacksPng({ racks, mounts, cables, inventory, includeCables: visibility !== 'hidden' })
    } catch (e) {
      notify(`Export failed: ${e.message}`)
    }
  }

  const stats = useMemo(() => {
    const totalU = racks.reduce((n, r) => n + r.u_height, 0)
    const free = racks.reduce((n, r) => n + freeUnits(r, mounts), 0)
    const gear = mounts.filter(m => !ACCESSORIES.some(a => a.id === m.faceplate_id)).length
    return { totalU, free, gear }
  }, [racks, mounts])

  if (loadError) {
    return <div className="card" style={{ color: 'var(--red)' }}>Could not load the racks: {loadError}</div>
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: 'calc(100vh - 48px)', gap: 12 }}>
      <div className="toolbar" style={{ marginBottom: 0, flexWrap: 'wrap' }}>
        <h1 style={{ margin: 0, marginRight: 8 }}>Racks</h1>
        <button onClick={() => { const id = store.addRack(); store.openRackEditor(id) }}>+ Rack</button>
        <button className="secondary" onClick={addDevice}>+ Device</button>
        <span style={{ width: 1, height: 22, background: 'var(--border)', margin: '0 4px' }} />
        <button className={cableMode ? '' : 'secondary'} onClick={store.toggleCableMode}
          title="Drag from one port to another (or click both) to cable them">{cableMode ? 'Exit patching' : 'Patch'}</button>
        <select value={visibility} onChange={e => store.setCableVisibility(e.target.value)} title="When cables are drawn">
          <option value="hover">Cables on hover</option>
          <option value="always">Cables always</option>
          <option value="hidden">Cables hidden</option>
        </select>
        <button className="secondary" onClick={importUnifi} disabled={importing}
          title="Create cables for the wired links UniFi reports between racked devices">{importing ? 'Importing…' : 'Import UniFi links'}</button>
        <button className="secondary" onClick={exportPng} disabled={!racks.length}>PNG</button>
        <span style={{ flex: 1 }} />
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--text-muted)' }}>
          <input type="checkbox" checked={autosave} onChange={e => {
            setAutosave(e.target.checked)
            try { localStorage.setItem(AUTOSAVE_KEY, e.target.checked ? '1' : '0') } catch { /* private mode */ }
          }} /> Autosave
        </label>
        <span style={{ fontSize: 12, color: saveError ? 'var(--red)' : 'var(--text-muted)', maxWidth: 320 }} title={saveError}>
          {saveError ? `Not saved: ${saveError}` : saving ? 'Saving…' : dirty ? 'Unsaved changes' : 'Saved'}
        </span>
        <button onClick={() => save()} disabled={saving || (!dirty && !saveError)}>Save</button>
      </div>

      {cableMode && (
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: -4 }}>
          {draft ? 'Now click (or release on) the other port. Esc cancels.' : 'Patch mode: drag from one port to another, or click one port and then the other. Click a cable to edit it.'}
        </div>
      )}

      <div style={{ display: 'flex', flex: 1, gap: 12, minHeight: 0 }}>
        <Tray />
        <div style={{ flex: 1, background: '#0d1117', borderRadius: 8, border: '1px solid var(--border)', position: 'relative', minWidth: 0 }}>
          <ReactFlow nodes={nodes} edges={[]} nodeTypes={nodeTypes} onNodesChange={onNodesChange}
            onPaneClick={() => { store.clearSelection(); store.cancelDraft() }}
            minZoom={0.2} maxZoom={3} proOptions={{ hideAttribution: true }} nodesConnectable={false}
            elementsSelectable={false} deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null}>
            <Background color="#21262d" gap={24} />
            <Controls showInteractive={false} />
            <CableLayer />
          </ReactFlow>
          {!loading && racks.length === 0 && (
            <div style={{ position: 'absolute', inset: 0, zIndex: 10, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 12, pointerEvents: 'none' }}>
              <div style={{ color: 'var(--text-muted)', fontSize: 14 }}>No racks yet. Draw your gear to the U, patch it port to port.</div>
              <div style={{ display: 'flex', gap: 8, pointerEvents: 'auto' }}>
                <button onClick={() => { const id = store.addRack(); store.openRackEditor(id) }}>+ Add a rack</button>
                <button className="secondary" onClick={() => { loadSample(); requestAnimationFrame(() => fitView({ padding: 0.12 })) }}>Load a sample rack</button>
              </div>
            </div>
          )}
          {loading && <div style={{ position: 'absolute', top: 12, left: 12, color: 'var(--text-muted)', fontSize: 12 }}>Loading…</div>}
        </div>
        {selectedCableId && <CablePanel />}
      </div>

      <div style={{ display: 'flex', gap: 16, fontSize: 12, color: 'var(--text-muted)' }}>
        <span>{racks.length} rack{racks.length === 1 ? '' : 's'}</span>
        <span>{stats.gear} device{stats.gear === 1 ? '' : 's'} mounted</span>
        <span>{cables.length} cable{cables.length === 1 ? '' : 's'}</span>
        <span>{stats.free} / {stats.totalU} U free</span>
        <span style={{ flex: 1 }} />
        <span>Double-click a device or rack to edit it · drag to move · Ctrl+S saves</span>
      </div>

      <RackDeviceModal />
      <RackSettingsModal />
    </div>
  )
}

// ── Left tray: accessories and BaumLab devices to drag in ────────────────────

function Tray() {
  const inventory = useRackStore(s => s.inventory)
  const [q, setQ] = useState('')
  const [showRacked, setShowRacked] = useState(false)
  const col = columnWidth({ width_standard: '19' })
  const list = inventory.filter(d => (showRacked || !d.racked.length) &&
    (!q.trim() || [d.label, d.ip, d.mac, d.vendor, d.device_type].some(v => v && String(v).toLowerCase().includes(q.trim().toLowerCase()))))

  return (
    <div className="card" style={{ width: 220, flexShrink: 0, margin: 0, padding: 10, display: 'flex', flexDirection: 'column', gap: 8, overflow: 'hidden' }}>
      <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.6px', color: 'var(--text-muted)' }}>Accessories</div>
      {ACCESSORIES.map(a => (
        <div key={a.id} draggable title={`Drag ${a.label} into a rack`}
          onDragStart={e => startDrag(e.dataTransfer, { kind: 'accessory', id: a.id })} onDragEnd={endDrag}
          style={{ cursor: 'grab' }}>
          <Faceplate faceplateId={a.id} label={a.label} ports={[]} width={col * 12 * 0.43} height={a.uHeight * U_PX * 0.75} />
        </div>
      ))}
      <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.6px', color: 'var(--text-muted)', marginTop: 6 }}>Devices</div>
      <input placeholder="Search…" value={q} onChange={e => setQ(e.target.value)} style={{ padding: '4px 8px' }} />
      <label style={{ fontSize: 11, color: 'var(--text-muted)', display: 'flex', gap: 4, alignItems: 'center' }}>
        <input type="checkbox" checked={showRacked} onChange={e => setShowRacked(e.target.checked)} /> Include racked devices
      </label>
      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {list.length === 0 && <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{inventory.length ? 'Nothing matches.' : 'No devices yet — run a scan on the Devices page.'}</div>}
        {list.map(d => (
          <div key={d.id} draggable title={`${d.label} · ${d.ip}${d.vendor ? ` · ${d.vendor}` : ''}\nDrag into a rack`}
            onDragStart={e => startDrag(e.dataTransfer, { kind: 'inventory', id: d.id })} onDragEnd={endDrag}
            style={{ display: 'flex', gap: 6, alignItems: 'center', padding: '5px 6px', fontSize: 12, borderRadius: 4, cursor: 'grab', opacity: d.racked.length ? 0.6 : 1 }}
            onMouseEnter={e => { e.currentTarget.style.background = 'var(--border)' }}
            onMouseLeave={e => { e.currentTarget.style.background = '' }}>
            <span style={{ width: 7, height: 7, borderRadius: '50%', flexShrink: 0, background: d.status === 'online' ? '#39d353' : '#f85149' }} />
            <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{d.label}</span>
            {d.racked.length > 0 && <span style={{ fontSize: 10, color: 'var(--text-muted)' }}>racked</span>}
          </div>
        ))}
      </div>
    </div>
  )
}

// ── Sample rack ──────────────────────────────────────────────────────────────

/** u_start is the BOTTOM U of each piece. A small, believable homelab rack to explore the view with. Saved like any other once edited. */
function loadSample() {
  const s = useRackStore.getState()
  const rackId = s.addRack()
  s.updateRack(rackId, { name: 'Sample rack', location: 'Closet', u_height: 18 })
  const add = (faceplate_id, label, u_start, extra = {}) =>
    useRackStore.getState().addMount(rackId, { u_start, col_start: extra.col_start ?? 0 },
      { faceplate_id, label, status: extra.status || 'online', ports: seedPorts(faceplate_id), ...extra })
  const patch = add('patch-24', 'Patch panel', 18, { status: 'unknown' })
  const sw = add('switch-24', 'Core switch', 17)
  add('cable-manager-1u', 'Cable manager', 16, { status: 'unknown' })
  const fw = add('router-1u', 'Firewall', 15)
  add('blank-1u', 'Blank panel', 14, { status: 'unknown' })
  const pve1 = add('server-2u-bays', 'pve-01', 12)
  const pve2 = add('server-1u-bays', 'pve-02', 11)
  const nas = add('nas-2u', 'nas', 9)
  add('shelf-1u', 'Shelf', 4, { status: 'unknown' })
  const pi1 = add('pi-quarter', 'pi-dns', 5, { col_start: 0 })
  const pi2 = add('pi-quarter', 'pi-ha', 5, { col_start: 3 })
  add('ups-2u', 'UPS', 2)
  add('pdu-1u', 'PDU', 1)

  const st = useRackStore.getState()
  const port = (id, i) => ({ mountId: id, portId: st.mounts.find(m => m.id === id).ports[i].id })
  const links = [
    [port(fw, 0), port(sw, 0)], [port(pve1, 0), port(sw, 1)], [port(pve2, 0), port(sw, 2)],
    [port(nas, 0), port(sw, 3)], [port(pi1, 0), port(sw, 4)], [port(pi2, 0), port(sw, 5)],
    [port(patch, 0), port(sw, 12)], [port(patch, 1), port(sw, 13)],
  ]
  for (const [a, b] of links) st.connect(a, b)
  useRackStore.getState().setCableVisibility('always')
}
