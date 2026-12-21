// Backups access: the Backups grant shows routine work and hides restores, credentials and import.
// Same setup as the other browser checks in this folder (Playwright + a built frontend).
//   node tests/backups-access.cjs /tmp/baumlab-dist
const { chromium } = require('playwright'); const fs = require('fs'), path = require('path')
const dist = process.argv[2]
async function visit(browser, user, pathname) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } })
  const errors = []; page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(u => { localStorage.setItem('bl_token', 't'); localStorage.setItem('bl_user', JSON.stringify(u)) }, user)
  await page.route('http://app.test/**', async route => {
    const p = new URL(route.request().url()).pathname
    const json = b => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(b) })
    if (p.startsWith('/assets/')) { const f = path.join(dist, p); return fs.existsSync(f) ? route.fulfill({ path: f, contentType: p.endsWith('.js') ? 'application/javascript' : 'text/css' }) : route.fulfill({ status: 404, body: '' }) }
    if (p === '/api/auth/version') return json({ version: '0', built: null })
    if (p === '/api/auth/me') return json(user)
    if (p === '/api/backups/status') return json({ docker: true, rclone: 'rclone v1', tmp_dir_ok: true })
    if (p === '/api/backups/destinations') return json([{ id: 1, name: 'NAS', type: 'sftp', config: {}, used_by: 0, credential: null, credential_missing: false }])
    if (p.startsWith('/api/')) return json([])
    return route.fulfill({ status: 200, contentType: 'text/html', path: path.join(dist, 'index.html') })
  })
  await page.goto('http://app.test' + pathname)
  await page.waitForFunction(() => document.querySelector('main.content')?.textContent.includes('Backups'), null, { timeout: 15000 })
  const tabs = async () => page.evaluate(() => [...document.querySelectorAll('main.content button')].map(b => b.textContent.trim()).filter(t => ['Overview','Recovery kits','Jobs','Stacks','Machines','Destinations','History','Import'].includes(t)))
  const out = { errors }
  out.tabs = await tabs()
  out.sidebarBackups = await page.evaluate(() => [...document.querySelectorAll('nav.sidebar a')].some(a => a.textContent.trim() === 'Backups'))
  await page.goto('http://app.test/backups?tab=destinations'); await page.waitForTimeout(1200)
  await page.waitForFunction(() => document.querySelector('main.content')?.textContent.includes('NAS') || document.querySelector('main.content')?.textContent.includes('No destinations'), null, { timeout: 15000 }).catch(() => {})
  out.newDestination = await page.evaluate(() => [...document.querySelectorAll('button')].some(b => /New destination/.test(b.textContent)))
  out.destRowEdit = await page.evaluate(() => [...document.querySelectorAll('button')].some(b => b.textContent.trim() === '✎'))
  out.destCount = await page.evaluate(() => document.querySelector('main.content')?.textContent.includes('NAS'))
  await page.goto('http://app.test/backups?tab=kits'); await page.waitForTimeout(1200)
  out.passphraseCard = await page.evaluate(() => (document.querySelector('main.content')?.textContent || '').includes('Recovery passphrase'))
  await page.close()
  return out
}
;(async () => {
  const browser = await chromium.launch({ args: ['--no-sandbox'] })
  const grantOp = { id: 5, username: 'backup-op', is_admin: false, read_only: false, grants: ['backups'] }
  const plainOp = { id: 6, username: 'plain-op', is_admin: false, read_only: false, grants: [] }
  const g = await visit(browser, grantOp, '/backups')
  const p = await visit(browser, plainOp, '/backups')
  const admin = await visit(browser, { id: 1, username: 'admin', is_admin: true, read_only: false, grants: [] }, '/backups')
  await browser.close()
  console.log('grant:', JSON.stringify(g))
  console.log('plain operator:', JSON.stringify(p))
  console.log('admin:', JSON.stringify(admin))
  const ok = g.sidebarBackups && !g.tabs.includes('Import') && g.tabs.includes('Jobs') && !g.newDestination && !g.destRowEdit && !g.passphraseCard && g.destCount
    && !p.sidebarBackups && p.tabs.length === 0
    && admin.tabs.includes('Import') && admin.newDestination && admin.passphraseCard && g.errors.length === 0
  console.log(ok ? 'RESULT: backups grant shown correctly' : 'RESULT: MISMATCH')
  process.exit(ok ? 0 : 1)
})().catch(e => { console.error('TEST ERROR', e.message); process.exit(2) })
