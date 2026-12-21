import asyncio
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlmodel import Session, select
from datetime import datetime, timedelta

from .database import create_db_and_tables, migrate_db, engine, DATABASE_URL
from .models.monitor import MonitorTarget, MonitorResult
from .models.user import User
from .models.vuln_schedule import ScheduledVulnScan
from .services.monitor import run_check
from .services.auth import hash_password, username_from_token
from .routers import devices, monitors, scan, unifi, auth, users, settings, external_scan, status, advanced_scan, vuln_scan, services
from .routers import syslog as syslog_router, portainer as portainer_router, git_sync as git_sync_router
from .routers import vault as vault_router, updates as updates_router, tools as tools_router, repos as repos_router
from .routers import backups as backups_router, alerts as alerts_router, recovery_kits as recovery_kits_router
from .routers import certs as certs_router, dashboard as dashboard_router
from .routers import icons as icons_router, launchpad as launchpad_router, terminal as terminal_router
from .routers import system as system_router, mail_relay as mail_relay_router, racks as racks_router
from .routers import portainer_stacks as portainer_stacks_router, ssh_backups as ssh_backups_router, nmap as nmap_router
from .routers import downloads as downloads_router
from .services import git_sync, updater, repo_tracker, backup_schedule, alerts, certs, integrity, log_collector, openvas_setup
from .services import mail_relay
from .services import ssh_profiles, nmap_runner, housekeeping, sysinfo
from .services.syslog_listener import trim as trim_syslog
from .services.config_service import read_config, secure_existing_config
from .services.syslog_listener import start_syslog_listener
from .routers.portainer import _poll_all
from .routers.scan import _upsert_devices

from .services.permissions import block_read_only_writes

APP_VERSION = "1.24.0"  # bump this on every release (minor bump for every merged branch)

scheduler = AsyncIOScheduler()


def _monitor_transition(session: Session, target: MonitorTarget, result: dict, threshold: int, now: datetime) -> list[dict]:
    """Track consecutive failures per monitor; return alerts for down / recovered changes."""
    st = alerts.get_state(session, f"monitor:{target.id}")
    where = f"{target.host}:{target.port}" if target.port else target.host
    out = []
    if result["is_up"]:
        if st.state == "down":
            out.append(dict(event="monitor_down", severity="info", title=f"✅ {target.name} recovered",
                            message=f"{where} is responding again (down since {st.changed_at:%Y-%m-%d %H:%M} UTC).",
                            url=alerts.link("/monitors")))
        if st.state != "up":
            st.state, st.changed_at = "up", now
        st.count = 0
    else:
        st.count += 1
        if st.count >= threshold and st.state != "down":
            out.append(dict(event="monitor_down", severity="critical", title=f"🔴 {target.name} is down",
                            message=f"{where} ({target.protocol}) failed {st.count} checks in a row: "
                                    f"{result.get('error') or 'no response'}",
                            url=alerts.link("/monitors")))
            st.state, st.changed_at = "down", now
    session.add(st)
    return out


async def _run_monitor_checks():
    """Called by APScheduler every 30 s; runs only targets whose interval is due."""
    now = datetime.utcnow()
    pending_alerts = []
    threshold = alerts.monitor_failures()

    # 1. Which targets are due — a short read, no transaction left open
    with Session(engine) as session:
        due = []
        for target in session.exec(select(MonitorTarget).where(MonitorTarget.enabled == True)).all():  # noqa: E712
            last = session.exec(
                select(MonitorResult.checked_at)
                .where(MonitorResult.target_id == target.id)
                .order_by(MonitorResult.checked_at.desc())
                .limit(1)
            ).first()
            if last and (now - last).total_seconds() < target.interval_seconds:
                continue
            due.append(target)
        session.expunge_all()
    if not due:
        return

    # 2. Run the checks concurrently with NO database connection held. Holding one across these
    #    awaits kept a write lock open while other code on this event loop waited for it — a
    #    deadlock that surfaced as "database is locked" on the Docker page.
    sem = asyncio.Semaphore(20)

    async def check(t):
        async with sem:
            try:
                # Hard cap per check, so one stuck target can't stall the whole round
                return await asyncio.wait_for(run_check(t.protocol, t.host, t.port), 30)
            except asyncio.TimeoutError:
                return {"is_up": False, "error": "Check took longer than 30 s"}
            except Exception as e:     # a broken check must not drop the others' results
                return {"is_up": False, "error": f"check crashed: {e}"}

    results = await asyncio.gather(*(check(t) for t in due))

    # 3. One short write
    with Session(engine) as session:
        for target, result in zip(due, results):
            session.add(MonitorResult(
                target_id=target.id,
                checked_at=now,
                is_up=result["is_up"],
                latency_ms=result.get("latency_ms"),
                status_code=result.get("status_code"),
                error=result.get("error"),
            ))
            pending_alerts += _monitor_transition(session, target, result, threshold, now)
        session.commit()
    # Send after committing, off the event loop (delivery is blocking network I/O)
    for alert in pending_alerts:
        await asyncio.to_thread(alerts.notify, **alert)


def _run_scheduled_vuln_scans():
    """Run any vuln scans that are due based on their weekly/monthly frequency.
    Plain def on purpose: gvmd is a blocking socket, so APScheduler runs this in its thread pool."""
    svc = openvas_setup.service()
    if svc is None:
        return  # OpenVAS not configured (or still being set up)
    now = datetime.utcnow()
    with Session(engine) as session:
        schedules = session.exec(
            select(ScheduledVulnScan).where(ScheduledVulnScan.enabled == True)
        ).all()
        for s in schedules:
            if s.last_run_at is not None:
                elapsed_days = (now - s.last_run_at).total_seconds() / 86400
                threshold = 7 if s.frequency == "weekly" else 30
                if elapsed_days < threshold:
                    continue
            try:
                result = svc.create_and_start(
                    host_target=s.target,
                    scan_config_id=s.scan_config_id,
                    task_name=f"{s.name} (scheduled {now.strftime('%Y-%m-%d')})",
                )
                s.last_run_at = now
                s.last_task_id = result["task_id"]
                s.last_task_name = result["name"]
                session.add(s)
                print(f"Scheduled vuln scan '{s.name}' started: task {result['task_id']}")
            except Exception as e:
                print(f"Scheduled vuln scan '{s.name}' failed: {e}")
        session.commit()


def _seed_admin():
    """Create the initial admin user from env vars if no users exist yet."""
    # .strip() guards against invisible trailing whitespace from Portainer / .env files
    username = os.getenv("ADMIN_USERNAME", "admin").strip()
    password = os.getenv("ADMIN_PASSWORD", "").strip()
    if not password:
        print("WARNING: ADMIN_PASSWORD not set — skipping admin seed")
        return
    with Session(engine) as session:
        if session.exec(select(User)).first():
            return  # Users already exist, don't overwrite
        admin = User(
            username=username,
            hashed_password=hash_password(password),
            is_admin=True,
        )
        session.add(admin)
        session.commit()
        print(f"Admin user '{username}' created")


def _int_setting(value, default: int, low: int, high: int) -> int:
    """A number from config.yaml, clamped — a typo there must not stop the API from starting,
    and an interval of 0 would spin the scheduler."""
    try:
        return min(high, max(low, int(value)))
    except (TypeError, ValueError):
        print(f"WARNING: ignoring invalid setting {value!r}, using {default}")
        return default


@asynccontextmanager
async def lifespan(app: FastAPI):
    secure_existing_config()        # config.yaml holds credentials: owner-only
    for suffix in ("", "-wal", "-shm"):   # …as does the database
        try:
            os.chmod(DATABASE_URL.removeprefix("sqlite:///") + suffix, 0o600)
        except (OSError, ValueError):
            pass
    create_db_and_tables()
    migrate_db()
    ssh_profiles.seed()              # built-in machine-backup profiles (nginx, WordPress…)
    nmap_runner.recover_interrupted()  # scans cut off by a restart
    _seed_admin()
    scheduler.add_job(_run_monitor_checks, "interval", seconds=30, id="monitor_checks")
    # Check scheduled vuln scans every 6 hours
    scheduler.add_job(_run_scheduled_vuln_scans, "interval", hours=6, id="vuln_scan_scheduler")
    # Bundled OpenVAS: generate its admin password, connect, and track its startup (sync → thread pool)
    scheduler.add_job(openvas_setup.refresh, "interval", minutes=1, id="openvas_setup",
                      next_run_time=datetime.now() + timedelta(seconds=20))

    # Auto-scan if configured
    sc = read_config().get("scan", {})
    if sc.get("auto_scan") and sc.get("default_cidr"):
        interval_min = _int_setting(sc.get("auto_scan_interval_minutes", 60), 60, 5, 7 * 24 * 60)
        scheduler.add_job(
            _upsert_devices, "interval", minutes=interval_min,
            args=[sc["default_cidr"]], id="auto_scan",
        )
        print(f"Auto-scan enabled: {sc['default_cidr']} every {interval_min} min")

    # Syslog UDP listener
    syslog_transport = None
    cfg = read_config()
    syslog_cfg = cfg.get("syslog", {})
    if syslog_cfg.get("enabled", True):
        syslog_port = _int_setting(syslog_cfg.get("port", 514), 514, 1, 65535)
        try:
            syslog_transport, _ = await start_syslog_listener(engine, port=syslog_port)
        except Exception as e:
            print(f"WARNING: Could not start syslog listener on UDP :{syslog_port} — {e}")

    # Portainer polling (every 60 s by default, configurable)
    # Always register the job so new connections added after startup are picked up automatically
    poll_interval = _int_setting(cfg.get("portainer", {}).get("poll_interval_seconds", 60), 60, 15, 3600)
    scheduler.add_job(_poll_all, "interval", seconds=poll_interval, id="portainer_poll")
    print(f"Portainer polling enabled every {poll_interval}s")

    git_sync.init(scheduler)
    backup_schedule.init(scheduler)   # registers every enabled backup job / stack schedule
    # Alert when a backup misses its schedule (failures alert immediately from the run itself)
    scheduler.add_job(backup_schedule.check_stale_alerts, "interval", minutes=30, id="backup_stale_alerts",
                      next_run_time=datetime.now() + timedelta(minutes=5))
    # TLS certificate expiry, daily (sync job → runs in the scheduler's thread pool)
    scheduler.add_job(certs.check_all, "interval", hours=24, id="cert_check",
                      next_run_time=datetime.now() + timedelta(minutes=3))
    # Check GitHub for a newer release shortly after startup, then every 6 hours
    scheduler.add_job(updater.check_quietly, "interval", hours=6, id="update_check",
                      next_run_time=datetime.now() + timedelta(seconds=60))
    # Repository overview across GitHub / Gitea / Forgejo sources, hourly
    scheduler.add_job(repo_tracker.refresh_all, "interval", hours=1, id="repo_refresh",
                      next_run_time=datetime.now() + timedelta(seconds=90))

    # Self-maintenance: close out work a restart interrupted, keep links in sync, prune syslog
    integrity.startup_cleanup()
    scheduler.add_job(integrity.run_checks, "interval", minutes=15, id="integrity",
                      next_run_time=datetime.now() + timedelta(minutes=2))
    scheduler.add_job(trim_syslog, "interval", minutes=5, id="syslog_trim", args=[engine])
    # Retention for monitor results, alerts, terminal sessions, backup runs, utilization history
    scheduler.add_job(housekeeping.run, "interval", hours=1, id="housekeeping",
                      next_run_time=datetime.now() + timedelta(minutes=4), max_instances=1, coalesce=True)
    # System page: one utilization reading a minute (sync → thread pool)
    scheduler.add_job(sysinfo.sample_quietly, "interval", minutes=1, id="system_sample",
                      next_run_time=datetime.now() + timedelta(seconds=30), max_instances=1, coalesce=True)
    # BaumLab's own container logs (OpenVAS, ui, api) → Syslog
    log_collector.start()
    # Mail relay for LAN devices: SMTP listener (own thread), queue delivery, cleanup
    mail_relay.start()
    scheduler.add_job(mail_relay.deliver_due, "interval", seconds=30, id="mail_relay_deliver")
    scheduler.add_job(mail_relay.trim, "interval", hours=1, id="mail_relay_trim")

    scheduler.start()
    yield
    scheduler.shutdown()
    mail_relay.stop()
    if syslog_transport:
        syslog_transport.close()


app = FastAPI(title="BaumLab API", version="0.1.0", lifespan=lifespan)

# The UI reaches the API through its own nginx (same origin), so CORS only matters for other
# pages reading BaumLab — e.g. a dashboard embedding the public status. Allow read-only GETs
# from anywhere, and nothing that carries a login or changes state. CORS_ORIGINS (comma-
# separated) widens it to full access for trusted origins only.
_cors = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors or ["*"],
    allow_methods=["*"] if _cors else ["GET"],
    allow_headers=["*"] if _cors else [],
)

@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    """422s carry `detail` as one readable string, like every other error. The pages show
    `detail` as text; FastAPI's default list of objects made React throw and blank the page."""
    errors, parts = [], []
    for e in exc.errors():
        loc = [str(x) for x in e.get("loc", ()) if x not in ("body", "query", "path")]
        msg = str(e.get("msg", "Invalid value")).removeprefix("Value error, ")
        errors.append({"loc": loc, "msg": msg, "type": e.get("type")})
        parts.append(f"{'.'.join(loc)}: {msg}" if loc else msg)
    return JSONResponse(status_code=422, content={"detail": "; ".join(parts) or "Invalid request", "errors": errors})


@app.exception_handler(Exception)
async def _unhandled_error(request: Request, exc: Exception):
    """A bug answers with JSON the pages can show, not a bare text/plain 500. The traceback
    still goes to the API log (Starlette re-raises after this response)."""
    return JSONResponse(status_code=500, content={
        "detail": f"Internal error ({type(exc).__name__}) — the API container log has the details"})


# Calculators on the Tools page POST but change nothing, and the terminal's HTTP fallback posts every
# keystroke — keep them out of the activity log (opening a terminal session is still logged)
_AUDIT_SKIP = ("/api/tools/", "/api/terminal/relay/")


@app.middleware("http")
async def audit_changes(request: Request, call_next):
    """Every change made through the API (anything but GET) → Syslog 'BaumLab activity', with who made it."""
    response = await call_next(request)
    path = request.url.path
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and not path.startswith(_AUDIT_SKIP):
        auth_header = request.headers.get("authorization", "")
        who = username_from_token(auth_header[7:]) if auth_header.lower().startswith("bearer ") else None
        ip = (request.headers.get("x-real-ip") or (request.client.host if request.client else "")).strip()
        log_collector.audit(who or "anonymous", request.method, path, response.status_code, ip)
    return response

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(devices.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(monitors.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(services.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(scan.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(unifi.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(settings.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(external_scan.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(status.router)
app.include_router(advanced_scan.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(vuln_scan.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(syslog_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(portainer_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(git_sync_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(vault_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(updates_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(tools_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(repos_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(backups_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(recovery_kits_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(alerts_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(certs_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(dashboard_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(icons_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(launchpad_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(launchpad_router.public_router)
app.include_router(terminal_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(terminal_router.ws_router)
app.include_router(system_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(mail_relay_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(racks_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(portainer_stacks_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(ssh_backups_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(nmap_router.router, dependencies=[Depends(block_read_only_writes)])
app.include_router(downloads_router.router, dependencies=[Depends(block_read_only_writes)])


@app.get("/api/health")
def health():
    return {"status": "ok"}
