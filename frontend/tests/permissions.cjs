// Access check: which sidebar links and page controls each kind of account sees.
// Needs Playwright with Chromium installed (not a frontend dependency):
//   1. npx vite build --outDir /tmp/baumlab-dist   (from frontend/)
//   2. node tests/permissions.cjs /tmp/baumlab-dist
const { chromium } = require('playwright')
const fs = require('fs'), path = require('path')
const dist = process.argv[2]

async function visit(browser, user, pathname) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
  await page.addInitScript(u => {
    localStorage.setItem('bl_token', 'test-token')
    localStorage.setItem('bl_user', JSON.stringify(u))
  }, user)
  await page.route('http://app.test/**', async route => {
    const p = new URL(route.request().url()).pathname
    const json = body => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (p.startsWith('/assets/')) {
      const file = path.join(dist, p)
      return fs.existsSync(file) ? route.fulfill({ path: file, contentType: p.endsWith('.js') ? 'application/javascript' : 'text/css' })
                                 : route.fulfill({ status: 404, body: '' })
    }
    if (p === '/api/auth/version') return json({ version: '0', built: null })
    if (p === '/api/auth/me') return json(user)
    if (p === '/api/users/grantable') return json([{ key: 'terminal', label: 'Terminal' }, { key: 'docker', label: 'Docker' }, { key: 'nmap', label: 'Nmap' }])
    if (p.startsWith('/api/')) return json([])
    return route.fulfill({ status: 200, contentType: 'text/html', path: path.join(dist, 'index.html') })
  })
  await page.goto('http://app.test' + pathname)
  await page.waitForSelector('nav.sidebar')
  await page.waitForFunction(() => document.querySelector('main.content')?.textContent.length > 40, null, { timeout: 15000 })
  await page.waitForTimeout(800)
  const info = await page.evaluate(() => {
    const links = [...document.querySelectorAll('nav.sidebar a')].map(a => a.textContent.trim())
    const addBtn = [...document.querySelectorAll('button')].find(b => /Add Monitor/.test(b.textContent))
    const banner = (document.querySelector('main.content')?.textContent || '').includes('Read-only account')
    return { links, addMonitorDisabled: addBtn ? addBtn.matches(':disabled') : null, banner }
  })
  await page.close()
  return info
}

;(async () => {
  const browser = await chromium.launch({ args: ['--no-sandbox'] })
  const readOnly = { id: 3, username: 'viewer', is_admin: false, read_only: true, grants: [] }
  const grantedOp = { id: 4, username: 'ops', is_admin: false, read_only: false, grants: ['terminal'] }
  const r = await visit(browser, readOnly, '/monitors')
  const g = await visit(browser, grantedOp, '/monitors')
  await browser.close()
  const show = (label, ...xs) => console.log(label, xs.map(x => JSON.stringify(x)).join(' '))
  show('read-only sidebar:', r.links)
  show('read-only add button disabled:', r.addMonitorDisabled, 'banner:', r.banner)
  show('operator+terminal sidebar:', g.links)
  show('operator add button disabled:', g.addMonitorDisabled, 'banner:', g.banner)
  const ok = !r.links.includes('Terminal') && !r.links.includes('Stacks') && !r.links.includes('Nmap')
    && r.addMonitorDisabled === true && r.banner === true
    && g.links.includes('Terminal') && !g.links.includes('Nmap') && g.addMonitorDisabled === false && g.banner === false
  console.log(ok ? 'RESULT: permissions shown correctly' : 'RESULT: MISMATCH')
  process.exit(ok ? 0 : 1)
})().catch(e => { console.error('TEST ERROR', e); process.exit(2) })
