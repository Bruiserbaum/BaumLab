// Terminal persistence check: opens a tab, leaves for another page, comes back. Passes if the session stayed open.
// Needs Playwright with Chromium installed (not a frontend dependency):
//   1. npx vite build --outDir /tmp/baumlab-dist        (from frontend/)
//   2. node tests/terminal-persist.cjs /tmp/baumlab-dist
// The API and the WebSocket are mocked, so no BaumLab server or SSH host is needed.
const { chromium } = require('playwright')
const fs = require('fs'), path = require('path')
const dist = process.argv[2]

const FAKE_WS = `
(() => {
  window.__ws = []
  class FakeWS {
    constructor(url) {
      this.url = url; this.readyState = 0; this.closeCalls = 0; this.binaryType = 'blob'
      this.sent = []; this.tick = 0
      window.__ws.push(this)
      setTimeout(() => {
        this.readyState = 1; this.onopen && this.onopen({})
        this.onmessage && this.onmessage({ data: JSON.stringify({ type: 'connected', host: 'pve' }) })
        this._timer = setInterval(() => {
          this.tick++
          const bytes = new TextEncoder().encode('tick ' + this.tick + '\\r\\n')
          this.onmessage && this.onmessage({ data: bytes.buffer })
        }, 200)
      }, 50)
    }
    send(d) { this.sent.push(d) }
    close() { this.closeCalls++; this.readyState = 3; clearInterval(this._timer); this.onclose && this.onclose({}) }
  }
  FakeWS.OPEN = 1
  window.WebSocket = FakeWS
})()`

const user = { id: 1, username: 'admin', is_admin: true }
const hosts = [{ id: 1, name: 'pve', address: '10.0.0.5', port: 22, username: 'root', has_secret: true,
                 auth_type: 'password', fingerprint: null, device_id: null, service_id: null, last_connected_at: null }]

;(async () => {
  const browser = await chromium.launch({ args: ['--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
  await page.addInitScript(FAKE_WS)
  await page.addInitScript(() => {
    localStorage.setItem('bl_token', 'test-token')
    localStorage.setItem('bl_user', JSON.stringify({ id: 1, username: 'admin', is_admin: true }))
  })
  await page.route('http://app.test/**', async route => {
    const url = new URL(route.request().url())
    const p = url.pathname
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (p.startsWith('/assets/')) {
      const file = path.join(dist, p)
      return fs.existsSync(file)
        ? route.fulfill({ path: file, contentType: p.endsWith('.js') ? 'application/javascript' : 'text/css' })
        : route.fulfill({ status: 404, body: '' })
    }
    if (p === '/api/auth/version') return json({ version: '0', built: null })
    if (p === '/api/auth/me') return json(user)
    if (p === '/api/terminal/hosts') return json(hosts)
    if (p === '/api/terminal/ticket') return json({ ticket: 't' })
    if (p.startsWith('/api/')) return json([])   // other pages: empty data is fine
    return route.fulfill({ status: 200, contentType: 'text/html', path: path.join(dist, 'index.html') })
  })

  const log = []
  const step = (m) => { log.push(m); console.log(m) }
  await page.goto('http://app.test/terminal')
  await page.getByTitle('Open a terminal tab').first().click()
  await page.waitForFunction(() => document.querySelector('.xterm-rows')?.textContent.includes('tick 3'), null, { timeout: 15000 })
  step('tab open, output flowing')

  // Leave the terminal for another page (in-app navigation, no reload)
  await page.getByRole('link', { name: 'Tools', exact: true }).click()
  await page.waitForTimeout(1500)
  const away = await page.evaluate(() => ({ count: window.__ws.length, closeCalls: window.__ws[0]?.closeCalls, tick: window.__ws[0]?.tick, state: window.__ws[0]?.readyState }))
  step(`while on Tools: sockets=${away.count} closeCalls=${away.closeCalls} tick=${away.tick} readyState=${away.state}`)

  await page.getByRole('link', { name: 'Terminal', exact: true }).click()
  await page.waitForTimeout(800)
  const back = await page.evaluate(() => ({
    count: window.__ws.length, closeCalls: window.__ws[0]?.closeCalls, tick: window.__ws[0]?.tick,
    rows: document.querySelector('.xterm-rows')?.textContent || '',
    tabVisible: document.querySelectorAll('.xterm').length >= 1,
  }))
  const lastTick = Number((back.rows.match(/tick (\d+)/g) || []).pop()?.split(' ')[1] || 0)
  step(`back on Terminal: sockets=${back.count} closeCalls=${back.closeCalls} tab=${back.tabVisible} xtermLastTick=${lastTick} serverTick=${back.tick}`)

  const ok = away.count === 1 && away.closeCalls === 0 && back.count === 1 && back.closeCalls === 0 && back.tabVisible && lastTick >= away.tick - 1
  step(ok ? 'RESULT: session survived navigation' : 'RESULT: session was closed by navigation')
  await browser.close()
  process.exit(ok ? 0 : 1)
})().catch(e => { console.error('TEST ERROR', e); process.exit(2) })
