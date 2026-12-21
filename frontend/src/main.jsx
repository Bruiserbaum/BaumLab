import React, { lazy, Suspense, useEffect, useState } from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Routes, Route, NavLink, useLocation } from 'react-router-dom'
import ErrorBoundary from './components/ErrorBoundary'
import { AuthProvider, useAuth } from './auth'
import LoginPage from './pages/LoginPage'
import HomePage from './pages/HomePage'
import StatusPage from './pages/StatusPage'
import './styles.css'


// Pages load on first visit, so the first screen doesn't wait for every page
const DevicesPage = lazy(() => import('./pages/DevicesPage'))
const MonitorsPage = lazy(() => import('./pages/MonitorsPage'))
const ServicesPage = lazy(() => import('./pages/ServicesPage'))
const VaultPage = lazy(() => import('./pages/VaultPage'))
const ToolsPage = lazy(() => import('./pages/ToolsPage'))
const ReposPage = lazy(() => import('./pages/ReposPage'))
const BackupsPage = lazy(() => import('./pages/backups/BackupsPage'))
const AlertsPage = lazy(() => import('./pages/AlertsPage'))
const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const CertificatesPage = lazy(() => import('./pages/CertificatesPage'))
const LaunchpadPage = lazy(() => import('./pages/LaunchpadPage'))
const TerminalPage = lazy(() => import('./pages/TerminalPage'))
const HealthPage = lazy(() => import('./pages/HealthPage'))
const NetworkMapPage = lazy(() => import('./pages/NetworkMapPage'))
const UsersPage = lazy(() => import('./pages/UsersPage'))
const SettingsPage = lazy(() => import('./pages/SettingsPage'))
const ExternalScanPage = lazy(() => import('./pages/ExternalScanPage'))
const DownloadsPage = lazy(() => import('./pages/DownloadsPage'))
const SystemPage = lazy(() => import('./pages/SystemPage'))
const TargetScanPage = lazy(() => import('./pages/TargetScanPage'))
const UniFiPage = lazy(() => import('./pages/UniFiPage'))
const VulnScanPage = lazy(() => import('./pages/VulnScanPage'))
const SyslogPage = lazy(() => import('./pages/SyslogPage'))
const PortainerPage = lazy(() => import('./pages/PortainerPage'))
const MailRelayPage = lazy(() => import('./pages/MailRelayPage'))
const RacksPage = lazy(() => import('./pages/racks/RacksPage'))
const StacksPage = lazy(() => import('./pages/StacksPage'))
const NmapPage = lazy(() => import('./pages/NmapPage'))

function App() {
  const { token, user, logout, isAdmin, readOnly, canUse, authChecking } = useAuth()
  const [appVersion, setAppVersion] = useState('')
  const [apiBuilt, setApiBuilt] = useState(null)
  const [staleUi, setStaleUi] = useState(false)
  const [newVersion, setNewVersion] = useState('')

  useEffect(() => {
    fetch('/api/auth/version').then(r => r.ok ? r.json() : null).then(d => {
      if (!d) return
      setAppVersion(d.version)
      setApiBuilt(d.built)
      // Both images build within minutes of each other on a redeploy; a much older page means a cached bundle
      if (d.built && new Date(d.built) - new Date(__UI_BUILT__) > 30 * 60 * 1000) setStaleUi(true)
    })
  }, [])

  useEffect(() => {
    if (!token || !isAdmin) return
    fetch('/api/updates/status', { headers: { Authorization: `Bearer ${token}` } })
      .then(r => r.ok ? r.json() : null)
      .then(d => setNewVersion(d?.update_available ? d.latest : ''))
      .catch(() => {})
  }, [token, isAdmin])

  // Public routes — no login required
  if (window.location.pathname === '/status') return <StatusPage />
  // Home page decides for itself: full Launchpad when signed in, public tiles otherwise
  if (window.location.pathname === '/home') return <HomePage />

  // Wait for silent auth checks (OIDC callback / header auth) before deciding to show login
  if (authChecking) return null

  if (!token) return <LoginPage />

  return (
    <BrowserRouter>
      <div className="layout">
        <nav className="sidebar">
          <div className="logo">BaumLab</div>
          <NavLink to="/" end>Dashboard</NavLink>
          <NavLink to="/launchpad">Launchpad</NavLink>

          <div className="nav-section">Network</div>
          <NavLink to="/map">Network Map</NavLink>
          <NavLink to="/racks">Racks</NavLink>
          <NavLink to="/devices">Devices</NavLink>
          <NavLink to="/unifi">UniFi</NavLink>
          <NavLink to="/syslog">Syslog</NavLink>

          <div className="nav-section">Services</div>
          <NavLink to="/services">Services</NavLink>
          {isAdmin && <NavLink to="/vault">Vault</NavLink>}
          <NavLink to="/monitors">Monitors</NavLink>
          <a href="/status" target="_blank" rel="noreferrer" title="Public status page — opens in a new tab">Status page ↗</a>
          <NavLink to="/portainer">Docker</NavLink>
          {canUse('docker') && <NavLink to="/stacks">Stacks</NavLink>}
          {canUse('backups') && <NavLink to="/backups">Backups</NavLink>}
          {isAdmin && <NavLink to="/mail-relay">Mail relay</NavLink>}

          <div className="nav-section">Security</div>
          <NavLink to="/external-scan">External Scan</NavLink>
          <NavLink to="/target-scan">Target Scan</NavLink>
          <NavLink to="/vuln-scan">Vuln Scan</NavLink>
          {canUse('nmap') && <NavLink to="/nmap">Nmap</NavLink>}
          <NavLink to="/certificates">Certificates</NavLink>

          <div className="nav-section">Tools</div>
          {canUse('terminal') && <NavLink to="/terminal">Terminal</NavLink>}
          <NavLink to="/tools">Tools</NavLink>
          <NavLink to="/repos">Repositories</NavLink>
          <NavLink to="/downloads">Downloads</NavLink>

          <div className="nav-section" style={{ marginTop: 'auto' }}>Admin</div>
          {isAdmin && <NavLink to="/health">Health</NavLink>}
          {isAdmin && <NavLink to="/system">System</NavLink>}
          {isAdmin && <NavLink to="/alerts">Alerts</NavLink>}
          <NavLink to="/users">Users</NavLink>
          {isAdmin && <NavLink to="/settings">Settings</NavLink>}
          <div style={{ marginTop: 8, padding: '12px 16px', borderTop: '1px solid var(--border)' }}>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 6 }}>
              {user?.username}
              {isAdmin && <span style={{ marginLeft: 6, color: 'var(--green)', fontSize: 10 }}>ADMIN</span>}
              {readOnly && <span style={{ marginLeft: 6, color: 'var(--yellow)', fontSize: 10 }}>READ-ONLY</span>}
            </div>
            <button className="secondary" style={{ width: '100%', fontSize: 12 }} onClick={logout}>
              Sign Out
            </button>
            {appVersion && (
              <div style={{ fontSize: 10, color: 'var(--text-muted)', marginTop: 8, textAlign: 'center', opacity: 0.6 }}
                title={`API built ${apiBuilt ? new Date(apiBuilt).toLocaleString() : 'unknown'}\nPage built ${new Date(__UI_BUILT__).toLocaleString()}`}>
                v{appVersion}{apiBuilt && ` · ${new Date(apiBuilt).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} ${new Date(apiBuilt).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}`}
              </div>
            )}
            {staleUi && (
              <a href="#" onClick={e => { e.preventDefault(); window.location.reload() }}
                style={{ display: 'block', fontSize: 11, textAlign: 'center', marginTop: 4, color: 'var(--yellow)' }}>
                ↻ New build deployed — reload
              </a>
            )}
            {newVersion && (
              <NavLink to="/settings" style={{ fontSize: 11, textAlign: 'center', margin: '4px 0 0', padding: 4,
                color: 'var(--yellow)' }}>
                ↑ v{newVersion} available
              </NavLink>
            )}
          </div>
        </nav>
        <main className="content">
          <PageBoundary>
          <ReadOnlyFrame readOnly={readOnly}>
          <Suspense fallback={<p style={{ color: 'var(--text-muted)' }}>Loading…</p>}>
          <Routes>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/map" element={<NetworkMapPage />} />
            <Route path="/racks" element={<RacksPage />} />
            <Route path="/launchpad" element={<LaunchpadPage />} />
            <Route path="/certificates" element={<CertificatesPage />} />
            <Route path="/devices" element={<DevicesPage />} />
            <Route path="/services" element={<ServicesPage />} />
            <Route path="/vault" element={<VaultPage />} />
            <Route path="/tools" element={<ToolsPage />} />
            <Route path="/terminal" element={null} />   {/* rendered by KeptTerminal below */}
            <Route path="/health" element={<HealthPage />} />
            <Route path="/repos" element={<ReposPage />} />
            <Route path="/backups" element={<BackupsPage />} />
            <Route path="/alerts" element={<AlertsPage />} />
            <Route path="/monitors" element={<MonitorsPage />} />
            <Route path="/users" element={<UsersPage />} />
            <Route path="/external-scan" element={<ExternalScanPage />} />
            <Route path="/target-scan" element={<TargetScanPage />} />
            <Route path="/unifi" element={<UniFiPage />} />
            <Route path="/vuln-scan" element={<VulnScanPage />} />
            <Route path="/nmap" element={<NmapPage />} />
            <Route path="/syslog" element={<SyslogPage />} />
            <Route path="/portainer" element={<PortainerPage />} />
            <Route path="/stacks" element={<StacksPage />} />
            <Route path="/mail-relay" element={<MailRelayPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/downloads" element={<DownloadsPage />} />
            <Route path="/system" element={<SystemPage />} />
          </Routes>
          </Suspense>
          </ReadOnlyFrame>
          </PageBoundary>
          <KeptTerminal />
        </main>
      </div>
    </BrowserRouter>
  )
}

/**
 * The terminal is mounted once it has been opened and then only hidden when you go elsewhere.
 * Unmounting it would close every SSH session, so an update keeps running while you use other pages.
 */
function KeptTerminal() {
  const { pathname } = useLocation()
  const visible = pathname === '/terminal'
  const [opened, setOpened] = useState(false)
  useEffect(() => { if (visible) setOpened(true) }, [visible])
  if (!opened) return null
  return <ErrorBoundary resetKey={pathname}><Suspense fallback={null}><TerminalPage visible={visible} /></Suspense></ErrorBoundary>
}

/**
 * Read-only accounts can look at every page, but the page's controls are disabled (a disabled fieldset
 * covers buttons, inputs and selects; links still work). The Users page stays open so anyone can change
 * their own password. The server enforces this regardless: see backend services/permissions.py.
 */
function ReadOnlyFrame({ readOnly, children }) {
  const { pathname } = useLocation()
  const locked = readOnly && pathname !== '/users'
  return (
    <fieldset disabled={locked} style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
      {locked && <div className="card" style={{ marginBottom: 12, fontSize: 12, color: 'var(--text-muted)' }}>
        Read-only account: you can look around, but changes are turned off.</div>}
      {children}
    </fieldset>
  )
}

/** One page crashing shows an error in its place; navigating away clears it. */
function PageBoundary({ children }) {
  const { pathname } = useLocation()
  return <ErrorBoundary resetKey={pathname}>{children}</ErrorBoundary>
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <AuthProvider><App /></AuthProvider>
)
