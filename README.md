# BaumLab

A self-hosted home lab monitoring, mapping, and security dashboard. Discover everything on your network, watch service health in real time, scan for open ports and vulnerabilities, and pull live data from your UniFi controller — all in one dark-themed web UI.

![BaumLab screenshot](docs/screenshot.png)

---

## Features

### Network Discovery
- **nmap-based scanning** — ARP host discovery across one or more CIDR ranges
- **Automatic device classification** — heuristic typing by MAC vendor, open ports, and OS fingerprint (router, NAS, server, Raspberry Pi, Apple device, etc.)
- **Live scan log** — scrolling output streamed to the UI while a scan runs
- **Device management** — edit labels, device type, VLAN tag, and notes per device; delete stale entries

### Network Map
- **Interactive topology diagram** (ReactFlow) showing gateways → switches/APs → clients
- **VLAN colour coding** — up to 6 colours distinguish network segments at a glance
- **UniFi enrichment** — overlays UniFi client/device data (signal strength, model) onto discovered hosts

### Racks
- **Your rack, drawn to the U.** 19″ and 10″ racks, 1–48U, numbered from the bottom or the top, placed side by side on a canvas
- **Faceplates**: a catalog of front panels drawn as SVG: 1U/2U/4U servers, mini PCs, Raspberry Pis, 8/16/24/48-port switches, routers, copper and fibre patch panels, rack and desktop NAS, UPS, PDU, blanks, shelves and cable managers
- **Shared U slots**: a 12-column grid lets half, third, quarter and sixth-width gear share one U
- **Drag and drop**: drag discovered devices or accessories from the side tray into a rack. A drop snaps to the nearest free slot (green preview), and a drop with no room shows red. Drag gear to move it, within a rack or to another one.
- **Live status**: each device's light follows its monitors (any monitor down = red), or its last scan when it has none. It can also be pinned green, red or grey.
- **Patch mode**: drag from one port to another, or click both, to cable them. Copper and fibre/DAC are drawn differently, with colours, labels and notes. A patch panel port takes two cables (front and back).
- **Import UniFi links**: turns the wired links UniFi reports (which switch port each device is on, and device uplinks) into cables between racked devices. Re-running it only adds what's missing.
- **Ports**: per device, editable: label, RJ45/SFP/SFP+, and position (drag on an enlarged plate, with snapping and arrow-key nudging)
- **PNG export** of the whole layout, and **autosave** (or save by hand / Ctrl+S)
- The rack view's design follows [Homelable](https://github.com/Pouzor/homelable)'s rack canvas (MIT licence). The geometry and faceplate catalog are adapted from it.

### Service Inventory
- **Track every self-hosted service** — host, platform (Docker/VM/LXC/bare metal), IP, port, protocol, VLAN, access URL, notes
- **Access flags** — behind reverse proxy, behind SSO (Authentik), internet-facing; highlights public services without SSO
- **Group by** category, host, VLAN, platform, or access type, with search
- **Device & monitor linking** — IP suggestions (and VLAN auto-fill) from discovered devices; link a monitor to show live up/down
- **Discovery** — suggests services from running Docker containers (via Portainer) and device port scans; review, edit and add in bulk
- **Linked pieces**: creating a service can also create its health monitor and a vault entry for its login. **SSH services** (protocol `ssh`, or any `tcp` service on port 22) are added to the Terminal using that login.
- **Docker containers**: link a service to its container (Platform: docker). The service shows the live container state, and clicking it gives start / stop / restart and logs through Portainer. The Docker page shows each container's service, with **+ Service** to add unlinked ones.
- **Stacks** (admin): every Portainer stack across all your Portainer connections, with:
  - its environment, source (Git branch/tag or Portainer's web editor) and running containers
  - its **environment variables** (hidden until shown, copy one or copy all as `.env`) and its compose file
  - **Redeploy**: Git stacks re-pull their branch or tag, and web-editor stacks re-apply their compose file. Pulling the latest images is optional. The stack's environment variables are always kept, and BaumLab's own stack can be redeployed safely.
- **Lifecycle status** — active / planned / decommissioned (with date), so retired services stay in the history
- **Credentials pointer** — link each service to its Vaultwarden item (BaumLab never stores the secret)
- **Export to PDF** — printer-friendly inventory with check-off boxes for auditing what you actually have running
- **Git sync (Forgejo / Gitea)** — commits `README.md`, `services.yaml` and per-host pages to an infra repo; every add/change/decommission becomes a descriptive commit (edits within 30 s are batched)

### Service Monitors
- **Continuous health checks** — ICMP ping, raw TCP connect, HTTP/HTTPS status checks
- **Per-target intervals** — configure each monitor independently (seconds granularity)
- **Live results** — latency, status code, up/down history
- **Overall status roll-up** — Operational / Degraded / Outage / Unknown
- **Public status page** (`/status`, linked from the sidebar and the Monitors page) — unauthenticated read-only view embeddable in dashboards (e.g. BaumDash Status tab). Lists each monitor with its checked port, its **external port** (router forward / reverse proxy, set on the monitor) and, for Docker services, the **container port** it is published from. Monitors can be hidden from it individually; hosts and failure reasons are never shown.

### Port Scanning
- **Quick scan** — common, top-100, or top-1000 port presets
- **Deep scan** — nmap NSE scripts extract SSL certificates, TLS cipher suites, HTTP server headers and page titles, SMB security negotiation details
- **Per-device on-demand** — trigger a port scan from the Devices page for any host

### Nmap (admin)
- **Scan types**:
  - discovery: host discovery sweep, traceroute
  - ports: quick ports, top 1000 + versions, all 65535 TCP ports, top UDP ports
  - deeper looks: services with default scripts, OS detection, TLS / certificate audit, web servers, Windows / SMB
  - security: known-vulnerability scripts, firewall (ACK) check
  - custom
- **Options**: ports, speed (T2–T5), assume hosts are up (`-Pn`), and advanced nmap options. Advanced options that write or read files or pick random internet targets are refused, as is the `dos` script category. A preview shows the exact command.
- **Live output** while the scan runs, and a **Stop** button
- **Results**: hosts with hostnames, MAC/vendor, OS guesses, ports with versions and script output, and traceroute hops
- **Changes since the last run** of the same scan: new or vanished hosts, ports opened or closed, service versions changed
- **Add to Devices**: discovered hosts go straight onto the Devices page
- **History** of the last 200 scans, with the raw nmap XML to download

### External Scanning
- **Public IP detection** — fetch the server's external IP
- **Port probe** — socket-based scan of 20 common ports (FTP, SSH, HTTP, HTTPS, RDP, VNC, MySQL, etc.) against any external host
- **DNS lookup** — resolve any domain to all IPv4 and IPv6 addresses

### Vulnerability Scanning (OpenVAS)
- **Greenbone Community Edition** bundled as a Docker service — no separate install
- **Scan task management** — create, launch, monitor progress, view results, delete tasks
- **CVSS-rated findings** — colour-coded severity badges (Critical / High / Medium / Low / Log)
- **Scan configuration picker** — choose from all configs available in your OpenVAS instance
- **Sets itself up**: BaumLab generates the bundled scanner's admin password, sets it inside the container, stores it encrypted and connects over the private Unix socket — no ports or credentials to configure. Settings → OpenVAS shows live progress (Starting → Loading feeds → Ready) and the latest gvmd activity.
- A remote GVM server can be used instead (TLS/TCP with your own credentials)

### Mail Relay
- **One address for every device's alert email**: NAS, Proxmox, UPS, printers, cameras, Uptime Kuma, Home Assistant and anything else that wants an SMTP server send to BaumLab (port `2525`, or set `SMTP_RELAY_PORT`, e.g. `25`), no encryption, and BaumLab passes the mail on through one account: Gmail, Microsoft 365, iCloud, Fastmail, SendGrid, Mailgun, Amazon SES, Brevo or your own server. Its password can come from the vault.
- **Your choice of name and sender**: a relay name (point a local DNS record such as `smtp.home.lan` at BaumLab) and the address mail goes out as, either fixed (`alerts@example.com`) or keeping each device's name (`{local}@example.com`), with a display-name pattern and the device's own address as Reply-To. Optionally deliver everything to one inbox, whatever recipients a device gives.
- **Only your network**: private ranges by default, editable; optional per-device logins.
- **Nothing lost**: each message is stored before the device is told it's accepted, then retried with backoff for up to 2 days if the upstream is down. Alerts fire when the upstream becomes unreachable or a message is given up on.
- **See what happened**: a log of every message (sender, recipients, the address it went out as, device, tries, the exact error) and every refused attempt with the reason, plus a test send, retry and `.eml` download. BaumLab's own alert email can use it too: host `127.0.0.1`, port `2525`, security None.

### UniFi Integration
- **Clients** — connected WiFi and LAN clients with IP, MAC, VLAN, signal strength (dBm), TX/RX bytes
- **Devices** — APs, switches, gateways with model, uptime, CPU, memory
- **Networks** — configured VLANs and network segments
- **Switch port stats** — per-port traffic on managed switches
- Supports both **classic UniFi Controller** and **UniFi Dream Machine / UDM Pro** (API key or username/password auth)

### Authentication & Users
- **JWT login** with configurable token expiry. Changing a password ends every session of that account; **Sign out everywhere** (Users page) does the same on demand. Changing your own password asks for the current one.
- **TOTP two-factor authentication** — QR code setup, per-user enable/disable
- **Role-based access** — admin and standard user roles
- **User management** — create, edit, delete users (admin only); each user manages their own MFA
- Auto-creates an initial admin account on first startup

### Settings
- **UniFi** — URL, credentials, site, controller type, SSL verification; test connection button
- **Scan** — default CIDR ranges, auto-scan toggle and interval
- **OpenVAS** — bundled container (automatic, with a live status panel) or a remote GVM server (host/port, credentials, test button)
- **Git Sync** — Forgejo / Gitea repo URL, token, branch, folder, auto-sync toggle; test connection button
- **Repository Sources** — Git hosts listed on the Repositories page
- **Updates** — check GitHub for new releases and apply them through Portainer (see [Updates](#updates))

### Backups (merged from BaumLabBackup)
- **Recovery kits** — everything needed to rebuild a Docker service from nothing, on any host Portainer manages (no agent needed):
  - the compose definition (Portainer's stack file, or one reconstructed from the containers' settings), with exact image versions
  - the environment and container settings
  - every volume and bind mount (media folders can be excluded), copied live or with the service briefly stopped
  - **the whole kit is encrypted** (AES-256-GCM) with a **recovery passphrase** you keep outside BaumLab, because the data and database dumps hold secrets too. A small `open-kit.py` is stored next to the kits, so they can be opened without BaumLab. Kits made before 1.23 are not encrypted: they're marked in the list and can still be restored
  - live dumps of Postgres, MySQL / MariaDB and MongoDB containers, using the credentials already in their environment
  - a `RESTORE.md` with step-by-step manual rebuild instructions for that service
  - **one-click restore** to any Portainer environment: recreate volumes and folders, copy the data back, deploy the stack with its environment, and load the databases from their dumps while the rest of the stack is stopped. An import that isn't complete fails the restore and leaves the other containers stopped
  - **Hardened**: dumps are retried and checked for their end marker; if one still fails, the service is stopped and its files copied cold instead, then started again (databases first) and watched until it's running and healthy — with a critical alert if it doesn't come back. Every copy is re-read to catch truncation, scratch space is checked before and during the run, the packed kit is re-read before upload, the uploaded size is confirmed at the destination, and old kits are only pruned after a complete one is stored
  - **Weekly verification** (and a Verify button): the newest kit is downloaded and checked end to end — archive integrity, every data copy and dump, the compose file, and that the current passphrase still opens its secrets
- **BaumLab's own recovery kit**: BaumLab itself (database, vault, settings, icons and the stack's keys), encrypted with the recovery passphrase, on a schedule to any destination. Each kit is opened again and checked before upload, and the newest is checked weekly. It is restored with a script, so it needs no running BaumLab, and any kit can be deployed as a paused **test copy** on another Docker host with one click: see [Recovering BaumLab](#recovering-baumlab)
- **UniFi console** (Dream Machine, Cloud Gateway, Cloud Key or self-hosted): BaumLab asks the Network application for a fresh settings backup (`.unf`) over the connection from Settings → UniFi, checks it, encrypts it with the recovery passphrase and stores it on a schedule. Nothing on the console is changed and it needs no SSH. **Download .unf** gives the decrypted file to upload to a replacement console; `RESTORE-UNIFI.md` and `open-kit.py` next to the backups do the same without BaumLab. It needs an API key or local account of a full admin, and covers the Network application only, not console accounts, Protect or other apps
- **Container jobs**: archive Docker volumes and bind mounts, optional PostgreSQL / MySQL dump, optionally stop containers for a consistent copy (restarted before the upload), cron schedules and retention
- **Stack backups** for disaster recovery: a compose project's named volumes, its environment (encrypted) and the repo it deploys from
- **Machine backups over SSH**, for machines with no Docker or Portainer (a dedicated nginx proxy, a Pi, a VPS):
  - it uses a host from the Terminal page, so the login stays in the vault and the host key stays pinned
  - the chosen folders are archived on the machine with `tar` and streamed back, so nothing needs installing there
  - sudo reads root-owned files: passwordless if allowed, otherwise with the SSH password
  - **Service profiles** describe what runs on a machine: its paths, files to leave out, database dumps, commands to stop and start it around the copy, and what to run after a restore. A backup stacks as many as the box runs (e.g. nginx + WordPress), plus its own extra paths.
    - Built-in profiles: nginx, Nginx Proxy Manager (Docker Compose, or installed without Docker), WordPress (database dump using the login in `wp-config.php`), Apache, Caddy, Traefik, Let's Encrypt, Docker Compose app, MySQL/MariaDB, PostgreSQL, Pi-hole, WireGuard, all of /etc. They're kept up to date by BaumLab; duplicate one to change it.
    - Your own profiles can use `{{variables}}`, such as a site folder or a database password. Secret ones are stored encrypted and shown as `<name>` in logs. Profiles can be exported and imported as JSON files.
    - Backups link to their profiles, so improving a profile improves every backup that uses it. Order: dumps first, then before-commands, the copy, and after-commands in reverse.
  - **Find my proxy** looks on the machine for nginx or Nginx Proxy Manager, however it was installed, and fills in what to back up. It changes nothing there and sends back only paths and names
  - **Check paths** confirms each path exists and shows its size before you save. A path that is a link is backed up together with what it points to
  - **Encrypted** with the recovery passphrase before upload (on for new backups; edit older ones to turn it on), opened again to check, and stored next to `open-kit.py`, which opens it without BaumLab. Each archive has a `RESTORE.md` for restoring by hand
  - **Check contents** downloads the newest archive, reads it through, and for Nginx Proxy Manager reports the database, proxy hosts and certificates in it
  - optional commands run before and after (e.g. stop / start a service)
  - optionally saves system info (OS, installed packages, enabled services, crontab, network, disks) for rebuilding the box
  - restore goes into a side folder to compare against, or back over the originals, on the same machine or on a new one that replaces it: see [Rebuilding the reverse proxy](#rebuilding-the-reverse-proxy)
- **Destinations**: Backblaze B2, SMB / NAS, SFTP, local folder (via rclone; credentials stay encrypted and are only handed to rclone while it runs). Passwords and keys can live in the **vault** instead: the destination links to a vault entry, the secret is read only while rclone runs, each use is audited, and an existing destination's password can be moved into the vault with one click. SFTP can use a private key stored in the vault. Backblaze B2 needs only the Key ID and Application key: the bucket is picked from a list of the buckets that key can reach, with an optional folder inside it, and Test names a rejected key, a bucket the key can't see, or a missing permission (such as deleteFiles for retention).
- **Vault backup**: the whole vault, encrypted with the recovery passphrase, on a schedule to any destination (plus an on-demand encrypted download). Readable without BaumLab with the included `decrypt-secrets.py`; restores into BaumLab (existing entries are left alone)
- **Restore**: pick an archive and restore volumes and/or the database. For stacks: restore volumes and view the saved `.env` to redeploy in Portainer
- **Coverage**: every service shows whether it is protected and whether the last backup is fresh. Manual records cover backups made elsewhere (Unraid, Proxmox, NAS snapshots)
- **Import** an existing BaumLabBackup database (destinations, jobs, stacks)

### Terminal
- **Browser SSH** to your machines with **multiple tabs** (xterm.js): colours, resizing, clickable links, reconnect without losing scrollback
- **Hosts** can be picked from discovered devices and linked to services. Passwords and private keys are stored in the **vault**, decrypted only while connecting, and every use is audited.
- **Host keys pinned on first connect**: if a host's key changes, BaumLab refuses to connect (before sending any credentials) until you confirm
- Admin-only, locked with the vault; session log of who connected where and when; idle sessions close after an hour
- **Works behind any proxy**: if a WebSocket can't get through, the terminal switches to HTTP streaming on its own (and remembers that for this browser). WebSockets are still a little snappier, so if you can:
- Behind Nginx Proxy Manager, turn on **Websockets Support** for the BaumLab proxy host. If the host has its own `location / { … }` block in the Advanced tab (as the Authentik forward-auth setup does), that toggle no longer applies. Add these lines inside that block, next to `proxy_pass`:
  ```nginx
  proxy_http_version 1.1;
  proxy_set_header Upgrade $http_upgrade;
  proxy_set_header Connection $http_connection;
  proxy_read_timeout 3700s;   # keep quiet terminal sessions open (the default is 60 s)
  proxy_send_timeout 3700s;
  ```

### Files (SSH file explorer)
- **Browse any Terminal host's files**: pick a machine, click through its folders or type a path. You see exactly what that SSH login can see (no sudo).
- **Download** a file, or **upload** files into the open folder with the button or by dragging them in (up to 2 GB each). Uploads appear under their real name only once complete, and replacing a file asks first and keeps its permissions.
- There is no delete, rename or edit. Admin-only, locked with the vault, same pinned host keys as the Terminal. Every download and upload is written to the Syslog activity log with its path and who did it.
- The machine must offer **SFTP** (most do). A proxy in front of BaumLab may have a lower upload limit of its own (`client_max_body_size` in nginx).

### Launchpad
- **Links page built from the Services inventory**: tiles grouped by category with icons and live up/down dots, so it never drifts from what you actually run. Hidden or decommissioned services drop off automatically.
- **Bookmarks** for links that aren't services (router UI, cloud consoles, docs)
- **Icon library**: search [Dashboard Icons](https://github.com/homarr-labs/dashboard-icons) (about 2,000 home lab app icons, searchable by alias) or upload your own. Icons you pick are stored in BaumLab, so they work offline. **Auto-assign** matches icons to everything by name.
- **Import from Heimdall**: reads Heimdall's links and icons straight from its container, then attaches them to matching services, creates services or adds bookmarks (review before import)
- **Drag-and-drop layout**: reorder tiles, move them between groups, reorder groups
- **Home page** at `/home`: a full-screen start page. Signed in, you see every tile. Visitors who aren't signed in see only tiles you mark 🌐 public (off by default). Behind Authentik, the proxy must let `/home`, `/assets`, `/api/launchpad/public` and `/api/icons/file` through for that.
- **Export / import** the whole Launchpad (icons, layout and public flags included) as one JSON file
- Search with `/`; Enter opens the first match

### Dashboard
- **Home page** with tiles for monitors, services, backups, certificates, devices, Docker and BaumLab version, each linking to its section
- **Needs attention**: monitors down, failing or stale backups, expiring certificates, public services without SSO, crash-looping containers, available updates
- New devices this week and recent alerts

### Certificates
- **TLS expiry tracking** for every service with an `https://` URL or https protocol, plus hosts you add
- Issuer, covered names, expiry date, trusted vs self-signed; checked daily or on demand
- Alerts at 21 days, 7 days and on expiry

### Health (self-maintenance)
- **Background consistency checks** every 15 minutes (and on demand, Admin → Health). These keep linked pieces in sync and repair what's safe automatically: SSH services ↔ Terminal hosts, links to deleted vault entries / monitors / services, Docker services ↔ containers, backup job service lists, missing icons, and backup schedules that dropped out of the scheduler.
- **Reports what needs a decision**, with one alert per problem: a vanished container, a Terminal host without a login, an unreachable OpenVAS, stale Portainer data, failing Git sync, a locked vault, a missing Docker socket.
- **Restart clean-up**: backup runs and terminal sessions interrupted by a restart are closed out at start-up instead of showing "running" forever.
- **BaumLab's own logs in Syslog**: container output (api, ui, OpenVAS, or any containers you pick) is collected through the Docker socket and filed under each container's name, with a severity guessed from the text. Resumes from the last saved line after a redeploy. Container logs and network syslog have separate retention limits.
- **Activity log**: every change made through BaumLab (adding a Portainer connection, saving settings, starting a container…) is recorded in Syslog under *BaumLab activity*, with who did it, from which address, and whether it worked. Sign-ins are recorded too: successes, failures with the username tried, and lockouts.
- **Network syslog is written in batches** through the same bounded queue as container logs, so a chatty device can't swamp the database (lines beyond the queue are counted as dropped on the Health page).
- **Docker log rotation**: each BaumLab container keeps at most 3 × 10 MB of output (`logging:` in docker-compose.yml); without it Docker keeps container output forever.
- **Retention and export**: Syslog keeps 7 days by default (adjustable on the Health page, plus per-source row limits). **⬇ Download log** saves the last 10 minutes, hour, day or week, with the current filters, as a plain-text file for troubleshooting.
- **Why a monitor is down**: each failed check records a reason (refused, timed out, can't resolve), shown on the Monitors page and as the status tooltip on Services. An HTTP check that hits an HTTPS port (or the reverse) is flagged with the protocol to switch to.

### System (admin)
- **Can this machine handle it?** Memory, CPU, data-disk and load verdicts judged over the last hour, day or week: peak memory against the total, average CPU, free space with a days-until-full estimate from the disk's growth, and the 15-minute load against the core count.
- **History charts** (a reading every minute, kept 7 days): CPU and memory of the whole machine against BaumLab's share, BaumLab's network and disk traffic, data-disk use and database size.
- **Containers**: CPU, memory (and limit), network and disk rates and processes for each BaumLab container, or every container on the Docker host.
- **Disks and storage**: the filesystems behind the data, config and backup folders and Docker's storage; database size by table, with **Compact** to give deleted rows' space back to the disk; data folders; Docker images, volumes and build cache.
- **History kept**: how many days of monitor results, alerts, terminal sessions, backup runs and utilization readings to keep. Older rows are removed hourly in small batches.
- Machine figures come from the Docker host's `/proc` and the Docker socket. With bridge networking only BaumLab's own traffic is visible, not the host's other interfaces.

### Alerts
- **Channels**: ntfy, Discord, email (SMTP), generic JSON webhook (Gotify, Home Assistant, …), each with a minimum severity and a test button
- **Events**: monitor down / recovered (after N failed checks in a row), backup failed or finished with warnings, backup stale, new device (unknown MAC), BaumLab update available
- Fires on changes, not on every check; every alert is kept in a history with per-channel delivery results

### Repositories
- **One view across Git hosts** — GitHub, GitHub Enterprise, Gitea and Forgejo sources (Settings → Repository Sources, read-only token)
- Description, language, last activity and latest release per repo; group by source, owner or language; hide forks / archived
- Refreshed hourly and on demand

### Tools
- **Secret keys** — hex-32, base64url, JWT hex-48, database passwords (compose-safe), alphanumeric keys, UUIDs; generated in the browser
- **Vaultwarden admin token** — Argon2id PHC string (OWASP preset) plus the login password, with a docker-compose-escaped variant
- **htpasswd (bcrypt)**, **WireGuard keypairs**, **subnet calculator**, **base64 / JWT decoder**
- **Save to Vault** — store any generated key in the vault with its purpose

### Credential Vault
- **Encrypted password store** linked to services: reveal, copy, generate, encrypted notes
- **Admin-only with audit log**; locks itself if the deployment isn't safe for secrets (see [Credential Vault](#credential-vault))

---

## Stack

| Layer | Tech |
|-------|------|
| API | FastAPI + SQLModel (SQLite) |
| Scheduler | APScheduler |
| Discovery | python-nmap + mac-vendor-lookup |
| Monitoring | icmplib + httpx |
| Vuln scanning | Greenbone OpenVAS (GMP protocol) |
| Frontend | React 18 + Vite + ReactFlow + Zustand |
| Auth | JWT + pyotp (TOTP 2FA) |
| Deploy | Docker + Compose |

---

## Quick Start

```bash
git clone https://github.com/Bruiserbaum/BaumLab.git
cd BaumLab

# Set required environment variables
cp .env.example .env
# Edit .env — set SECRET_KEY and ADMIN_PASSWORD

# Copy and edit config
cp config/config.yaml.example config/config.yaml
# Edit config.yaml — set your scan ranges and (optionally) UniFi credentials

docker compose up -d
```

| Service | URL |
|---------|-----|
| Dashboard | http://localhost:3100 |
| API docs | http://localhost:8100/docs |

> **First run:** OpenVAS takes 15–60 minutes to sync its vulnerability feed before scans can run. Settings → OpenVAS shows the progress.

---

## Configuration

### Environment Variables (`.env`)

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | — | **Required.** Signs login tokens and encrypts stored credentials — generate with `openssl rand -hex 32`. If it is unset, the default or under 16 characters, tokens are signed with a generated key (`data/.token_signing_key`) so they can't be forged, but credentials stay encrypted with the weak key and the vault stays locked |
| `ADMIN_USERNAME` | `admin` | Initial admin username |
| `ADMIN_PASSWORD` | — | **Required.** Initial admin password |
| `TOKEN_EXPIRE_HOURS` | `8` | JWT token lifetime |
| `API_PORT` | `8100` | API container port |
| `UI_PORT` | `3100` | Frontend container port |
| `OPENVAS_ADMIN_USERNAME` | `admin` | OpenVAS admin user (optional) |
| `OPENVAS_ADMIN_PASSWORD` | `changeme` | Optional first-boot password only — BaumLab replaces it with a generated one |
| `OIDC_ENABLED` | `false` | Set to `true` to enable Authentik SSO login |
| `OIDC_ISSUER` | — | Authentik provider URL — `https://auth.yourdomain.com/application/o/<app-slug>/` |
| `OIDC_CLIENT_ID` | — | OAuth2 client ID from Authentik |
| `OIDC_CLIENT_SECRET` | — | OAuth2 client secret from Authentik |
| `OIDC_REDIRECT_URI` | — | Full callback URL — `http://your-server:8100/api/auth/oidc/callback` |
| `OIDC_FRONTEND_URL` | *(empty)* | Only needed when API and frontend are on different ports with no shared proxy |
| `AUTHENTIK_HEADER_AUTH` | `false` | Log in from NPM forward-auth headers |
| `AUTHENTIK_PROXY_SECRET` | — | Shared secret NPM must send as `X-BaumLab-Proxy-Secret`; **required with header auth** |
| `SSO_ALLOWED_GROUP` | *(empty)* | Authentik group allowed to sign in to BaumLab through SSO. Empty: everyone Authentik lets through |
| `SSO_ADMIN_GROUP` | *(empty)* | Authentik group whose members are BaumLab admins. Empty: roles are set on the Users page |
| `VAULT_KEY` | *(SECRET_KEY)* | Credential vault encryption key — back it up |
| `TZ` | `UTC` | Time zone for backup schedules, e.g. `America/New_York` |
| `CORS_ORIGINS` | *(empty)* | Other origins (comma-separated) allowed full API access from a browser. Empty: other sites may only make plain GETs, such as reading the public status |

### Security notes

- **Sign-in throttling**: after 10 failed passwords for one username, or 20 from one address, within 15 minutes, further attempts get *429 Too Many Requests* until the window passes (5 wrong codes for 2FA). It is in memory, so restarting the API clears it. Behind a reverse proxy the client address comes from `X-Forwarded-For`.
- `config.yaml` and the database are written owner-only (`0600`); `config.yaml` is replaced atomically so a crash can't truncate it. 2FA secrets are stored encrypted.
- Scan targets and port lists are validated before nmap sees them; monitors only accept an IP address or hostname.

### `config/config.yaml`

```yaml
scan:
  default_ranges:
    - "192.168.1.0/24"
  auto_interval_minutes: 60

unifi:
  url: "https://192.168.1.1"   # Leave blank to disable
  username: "admin"
  password: "changeme"
  site: "default"
  verify_ssl: false
  controller_type: "udm"        # "classic" or "udm"

monitor:
  default_interval_seconds: 60
```

All UniFi and OpenVAS settings can also be changed at runtime from the Settings page without editing files.

---

## Authentik SSO (Optional)

BaumLab supports OIDC login via Authentik. When enabled, a **Login with Authentik** button appears on the login page alongside the standard username/password form. Both methods coexist — existing local accounts are unaffected.

### Setup

1. In Authentik, create an **OAuth2/OpenID Provider** and an **Application** for it.
2. Set the redirect URI to: `http://your-server:8100/api/auth/oidc/callback`
   (or `https://baumlab.yourdomain.com/api/auth/oidc/callback` if behind a reverse proxy)
3. Set the OIDC env vars in `.env` (or the Portainer stack's environment), with `OIDC_ENABLED=true`.
4. Rebuild and restart: `docker compose up -d --build`

First-time SSO users get a local account created automatically. OIDC users cannot log in with a password — their account is linked to the Authentik subject ID.

### Who gets in, and who is an admin

A new account created by an Authentik sign-in is a **standard user**. BaumLab admins control Docker, the vault and SSH, so admin rights have to be given on purpose:

- Set `SSO_ADMIN_GROUP` to an Authentik group name. SSO accounts in it are admins and all others are not, checked at every sign-in. Or leave it empty and set roles on the Users page.
- Set `SSO_ALLOWED_GROUP` to refuse everyone outside that group (admins in `SSO_ADMIN_GROUP` are always let in).
- Accounts with a BaumLab password, such as the initial admin, are never changed by these groups.
- Removing someone from a group takes effect at their next sign-in. To cut access at once, use the Users page.
- Accounts created before 1.23 were all made admins and stay that way until `SSO_ADMIN_GROUP` is set. Check the Users page.

### Forward-auth header login (NPM)

With `AUTHENTIK_HEADER_AUTH=true`, BaumLab logs users in from the `X-authentik-username` header that NPM adds after Authentik approves the request. BaumLab cannot tell that header apart from one a client sends itself to ports 3100/8100, so **also set `AUTHENTIK_PROXY_SECRET`** and have NPM send it. In the proxy host's Advanced config, add this inside the same `location` block that sets `X-authentik-username`:

```nginx
proxy_set_header X-BaumLab-Proxy-Secret "<value of AUTHENTIK_PROXY_SECRET>";
```

Header logins without the matching secret are rejected. The credential vault stays locked while header auth is on without a secret.

---

## Credential Vault

Admins can store passwords per service on the **Vault** page.

- Passwords and notes are encrypted (Fernet / AES) with a key derived from `VAULT_KEY`, or from `SECRET_KEY` if `VAULT_KEY` is unset. The key only exists in the container environment, so a copy of `data/` or `config/` alone reveals nothing.
- **Back up the key.** If it changes or is lost, stored passwords cannot be recovered.
- Admin-only. Each reveal, copy, create, update and delete is written to an audit log, and revealed passwords hide again after 30 s.
- Never included in Git sync or PDF exports.
- Locks itself when it isn't safe to use: when `SECRET_KEY` is still the default (login tokens could be forged), or when header auth is on without `AUTHENTIK_PROXY_SECRET`.

---

## Backups

The api container mounts `/var/run/docker.sock` so it can stop and start containers, dump databases and archive volumes. That gives BaumLab root-equivalent control of the Docker host, as the Portainer API key it can store already does, so keep it behind Authentik and set `AUTHENTIK_PROXY_SECRET`. Volumes are archived by short-lived `alpine` containers. `/tmp/baumlab-backup` is the scratch folder and must be mounted at the same path on the host and in the container (see `docker-compose.yml`).

**Moving from BaumLabBackup:**
1. Run `docker cp baumlabbackup:/data/baumlabbackup.db .`
2. In Backups → Import, upload that file along with BaumLabBackup's `SECRET_KEY`.
3. Stop BaumLabBackup, then enable the imported jobs. They are imported disabled so nothing runs twice.

Existing archives stay restorable.

---

## Recovering BaumLab

**Set it up:** Backups → Recovery kits → **BaumLab itself**. Pick a destination that isn't on BaumLab's own machine and press Save. Keep two things outside BaumLab: the **recovery passphrase** and the **login for that destination**.

**Restore** on any Linux machine with Docker and Git. Download the newest `baumlab_….tar.gz.enc` from the destination, then:

```bash
git clone https://github.com/Bruiserbaum/BaumLab.git /opt/baumlab
sudo /opt/baumlab/restore.sh /path/to/baumlab_DATE.tar.gz.enc
```

It asks for the passphrase, puts the data, settings and `.env` in place, switches to the version the kit was made with (when known) and starts BaumLab. Sign in with your usual BaumLab username and password.

| Option | What it does |
|--------|--------------|
| `--paused` | Try a kit while the real BaumLab keeps running, on another machine. The copy runs no backups, checks, alerts or syncs, and doesn't start OpenVAS. To turn it into the real one, remove `BAUMLAB_PAUSED` from `.env` and run `docker compose -p baumlab up -d` |
| `--files-only` | Put the files in place without starting anything, and show what to enter to deploy it as a Portainer Git stack |
| `--data`, `--config` | Use other folders than before |
| `--replace` | Rename existing BaumLab files instead of refusing to touch them |
| `--latest` | Use the clone's version rather than the kit's |

**Test copy from inside BaumLab:** under *Kits and how to restore*, press **Deploy test copy** next to a kit and pick another Docker host that Portainer manages. BaumLab copies the kit there and Portainer builds it from Git (`docker-compose.test.yml`). The copy:

- is always paused, and has no Docker socket, OpenVAS, syslog or mail relay port
- takes your BaumLab username and password; Authentik sign-in is off in it
- holds every credential BaumLab has, and its Terminal, Files and Docker pages reach your real machines: a command, an upload or a stopped container there is real. Use **Remove** when you're done: it deletes the copy's volumes too

**Not in the kit:** Syslog lines, the mail relay's stored messages, and OpenVAS's data. OpenVAS downloads its feeds again and BaumLab sets its password again, but its scan tasks and results are lost.

Run `restore.sh` from the repository, never a copy found next to the kits: it asks for the passphrase.

---

## Rebuilding the reverse proxy

For a proxy on its own machine (nginx, or Nginx Proxy Manager installed without Docker), backed up under Backups → Machines.

1. Set up the new machine with a temporary address, and install the same proxy software the same way. The backup's `system/` folder lists the old versions.
2. Add it as an SSH host on the Terminal page.
3. Backups → Machines → **Restore**: choose the new machine under *Restore onto*, then *Back where they came from*. The files go in and the proxy restarts.
4. Test it before anything points at it. This asks the new proxy for one of your sites without touching DNS:
   ```sh
   curl -I --resolve app.example.com:443:NEW_IP https://app.example.com
   ```
5. If the old proxy is gone, give the new machine its address. If this was only a test, turn the new machine off: two copies would both try to renew the certificates.

While the proxy is down, open BaumLab by its own address and port.

**As a Docker container:** for Nginx Proxy Manager, **Deploy as Docker** next to the backup runs it as the official container, in the version that was backed up, on any Docker host Portainer manages. No machine needs setting up first. It uses ports 8080, 8443 and 8181 unless you change them, so it can run as a test while the real proxy keeps all traffic:

- Test a site with `curl -I --resolve app.example.com:8443:HOST_IP https://app.example.com:8443`
- To replace a proxy that died, use ports 80, 443 and 81, and point your router's port forwards and local DNS at that host
- It holds the certificates' private keys and would also try to renew the certificates, so press **Remove** when a test is done. That deletes its volumes too
- It works for Nginx Proxy Manager with or without Docker, with SQLite or a MariaDB container (which is then started next to it). Backups of plain nginx can't be deployed this way

---

## Updates

BaumLab checks the GitHub repo's `vX.Y.Z` tags every 6 hours and shows **↑ vX.Y.Z available** in the sidebar. Admins can apply the update from **Settings → Updates**:

1. Deploy BaumLab in Portainer as a **Git repository stack**. Set `BAUMLAB_DATA_PATH` and `BAUMLAB_CONFIG_PATH` to absolute host paths in the stack's environment variables. Stacks started with `docker compose` on the host show as "created outside of Portainer" and can't be redeployed this way.
2. Add that Portainer instance on the **Docker** page (URL + API key).
3. In Settings → Updates, pick the connection and the BaumLab stack, then click **Apply Update**.

BaumLab asks Portainer to redeploy the stack at the new tag. Portainer pulls it, rebuilds the images (`pull_policy: build`) and restarts the containers, and the page reloads once the new version answers. The stack's environment variables are sent back unchanged. The stack's Git reference is switched to the release tag (e.g. `refs/tags/v1.5.0`). OpenVAS's image is not re-pulled. Forks can point the check at their own repo.

---

## Network Scanning Notes

For ARP-based discovery and raw ICMP ping, the API container needs elevated network capabilities. These are already set in `docker-compose.yml`:

```yaml
cap_add:
  - NET_ADMIN
  - NET_RAW
```

For full ARP scanning on Linux hosts, switch the API to host networking:

```yaml
network_mode: host
```

Then restart: `docker compose up -d api`

> `network_mode: host` is Linux-only. On Windows/Mac, scanning is limited to what the bridge network can reach.

---

## API

Full interactive docs available at `http://localhost:8100/docs` when running.

| Endpoint group | Description |
|---------------|-------------|
| `POST /api/auth/login` | Authenticate (returns token or MFA challenge) |
| `GET /api/devices` | List all discovered devices |
| `POST /api/scan/network` | Start a background network discovery scan |
| `POST /api/scan/ports/{id}` | Deep port scan a specific device |
| `GET /api/monitors` | List service monitors |
| `GET /api/status/public` | Public monitor status (no auth) |
| `GET /api/downloads` | Latest BaumLab Suite and app installers from GitHub |
| `POST /api/advanced-scan/start` | Advanced NSE port scan |
| `GET /api/external-scan/ip` | Get server's public IP |
| `POST /api/external-scan/ports` | Probe external ports |
| `GET /api/unifi/clients` | UniFi connected clients |
| `GET /api/unifi/devices` | UniFi network devices |
| `GET /api/vuln-scan/tasks` | List OpenVAS scan tasks |
| `POST /api/vuln-scan/start` | Launch a vulnerability scan |
| `POST /api/files/sessions` | Open a file explorer connection to an SSH host (admin) |
| `GET /api/settings` | Get current settings (admin) |
| `GET /api/users` | User management (admin) |

---

## BaumLab Suite
**[Download BaumLab Suite](https://github.com/Bruiserbaum/BaumLab/releases/latest)** — a single Windows installer that installs and keeps all BaumLab apps up to date.
BaumLab Suite checks GitHub for the latest release of each app, detects what you already have installed via the Windows registry, and silently installs or updates your selection — no wizard windows, no manual downloads.
### Apps included
| App | Description |
|-----|-------------|
| [BaumDash](https://github.com/Bruiserbaum/BaumDash) | Ultrawide desktop dashboard — audio mixer, media controls, Discord voice, system stats |
| [BaumLaunch](https://github.com/Bruiserbaum/BaumLaunch) | WinGet GUI package manager with system tray updater and curated app catalog |
| [BaumAdminTool](https://github.com/Bruiserbaum/BaumAdminTool) | Windows admin utility — system overview, process monitor, RoboCopy backup, event logs |
| [BaumSecure](https://github.com/Bruiserbaum/BaumSecure) | Homelab security analyzer — scans your external attack surface and flags misconfigurations |
| [BaumScriptCodex](https://github.com/Bruiserbaum/BaumScriptCodex) | Script library for IT admins — store, search, tag, and copy PowerShell/Bash/Batch scripts |
| [BaumKeyGenerator](https://github.com/Bruiserbaum/BaumKeyGenerator) | Secret key generator — hex, base64, JWT, database passwords, Vaultwarden Argon2 tokens |
### How it works
1. Launch BaumLab Suite — it queries the GitHub releases API for each app in parallel
2. Installed versions are detected from the Windows registry (Inno Setup uninstall entries)
3. Apps with available updates are highlighted in amber
4. Check the apps you want, then click **Install / Update Selected**
5. Each installer runs silently in the background — progress and status shown in real time
**Requirements:** Windows 10 21H1 or later, x64. No .NET runtime required (self-contained).
Source: [BaumLabSuite/](BaumLabSuite/)

Inside BaumLab, **Tools → Downloads** lists the latest Suite installer and each app's installer, version, release date and release notes, read live from GitHub (cached 15 minutes).
---
## Related Projects
- [BaumLab Suite](https://github.com/Bruiserbaum/BaumLab/releases/latest) — One-click installer and updater for all BaumLab apps (this repo)
- [BaumDash](https://github.com/Bruiserbaum/BaumDash) — Desktop dashboard with audio mixer, Discord, media controls, and a Status tab that can embed the BaumLab public status page
- [BaumLaunch](https://github.com/Bruiserbaum/BaumLaunch) — WinGet-based GUI package manager for Windows
- [BaumAdminTool](https://github.com/Bruiserbaum/BaumAdminTool) — Portable dark-theme Windows admin utility
- [BaumDocker](https://github.com/Bruiserbaum/BaumDocker) — Home lab Docker stack collection
- [BaumSecure](https://github.com/Bruiserbaum/BaumSecure) — Windows home lab security analyzer
- [BaumScriptCodex](https://github.com/Bruiserbaum/BaumScriptCodex) — Script library for IT admins
- [BaumKeyGenerator](https://github.com/Bruiserbaum/BaumKeyGenerator) — Secret key and token generator---

## License and Project Status

This repository is a personal project shared publicly for learning, reference, portfolio, and experimentation purposes.

Development may include AI-assisted ideation, drafting, refactoring, or code generation. All code and content published here were reviewed, selected, and curated before release.

This project is licensed under the Apache License 2.0. See the LICENSE file for details.

Unless explicitly stated otherwise, this repository is provided as-is, without warranty, support obligation, or guarantee of suitability for production use.

Any third-party libraries, assets, icons, fonts, models, or dependencies used by this project remain subject to their own licenses and terms.