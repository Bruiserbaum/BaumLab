"""
System utilization: how much of the machine BaumLab is deployed on is in use, and by what.

Sources, all reachable from the API container without extra privileges:
  * /proc/stat, /proc/meminfo, /proc/loadavg, /proc/uptime — these are not namespaced, so in
    a container they describe the whole Docker host.
  * The Docker socket — per-container CPU, memory, network and disk I/O (`docker stats`), the
    engine's view of the host (`docker info`), and image / volume / build-cache sizes (`docker df`).
  * statvfs on the mounted folders — the host filesystems holding BaumLab's data.

Host-wide network traffic is NOT visible from a bridge-networked container (/proc/net/dev is
per network namespace), so network figures are per container. With `network_mode: host`
the API's interface list is the host's, and it is shown as such.

`sample()` runs every minute from the scheduler's thread pool, keeps the latest detail in
memory for the page and writes one SystemSample row for history and peaks.
"""
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import text
from sqlmodel import Session, select

from ..database import DATABASE_URL, engine
from ..models.system import SystemSample
from .config_service import CONFIG_PATH

PROC = "/proc"
DB_PATH = os.path.abspath(DATABASE_URL.removeprefix("sqlite:///")) if DATABASE_URL.startswith("sqlite") else None
DATA_DIR = os.path.abspath(os.getenv("BAUMLAB_DATA_DIR", "data"))
BACKUP_TMP = os.getenv("BACKUP_TMP_DIR", "/tmp/baumlab-backup")
STATS_THREADS = 8
STORAGE_CACHE_SECONDS = 10 * 60

_lock = threading.Lock()
_sample_lock = threading.Lock()          # one reading at a time (scheduler and page refreshes)
_latest: dict = {}                        # last sample(): full detail for the page
_prev_cpu: Optional[tuple] = None         # (total, idle) jiffies at the last sample
_prev_ctr: dict = {}                      # container id → (time, rx, tx, read, write)
_prev_if: dict = {}                       # interface → (time, rx, tx)
_storage: dict = {"at": 0.0, "data": None}
_storage_lock = threading.Lock()


# ── /proc (the Docker host's kernel) ───────────────────────────────────────────

def _read(name: str) -> str:
    try:
        with open(os.path.join(PROC, name)) as fh:
            return fh.read()
    except OSError:
        return ""


def _cpu_times() -> Optional[tuple]:
    line = _read("stat").split("\n", 1)[0].split()
    if not line or line[0] != "cpu":
        return None
    vals = [int(x) for x in line[1:9]]            # user nice system idle iowait irq softirq steal
    return sum(vals), vals[3] + vals[4]


def _cpu_pct(a: Optional[tuple], b: Optional[tuple]) -> Optional[float]:
    if not a or not b or b[0] <= a[0]:
        return None
    return round(100.0 * (1 - (b[1] - a[1]) / (b[0] - a[0])), 1)


def _meminfo() -> dict:
    out = {}
    for line in _read("meminfo").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[key] = int(parts[0]) * 1024
    return out


def _cpu_model() -> str:
    for line in _read("cpuinfo").splitlines():
        if line.lower().startswith(("model name", "hardware", "model\t")):
            return line.split(":", 1)[1].strip()
    return ""


def _interfaces() -> dict:
    out = {}
    for line in _read("net/dev").splitlines()[2:]:
        name, _, rest = line.partition(":")
        f = rest.split()
        if len(f) >= 9:
            out[name.strip()] = (int(f[0]), int(f[8]))
    return out


def host_memory() -> dict:
    m = _meminfo()
    total, avail = m.get("MemTotal", 0), m.get("MemAvailable", m.get("MemFree", 0))
    swap_total, swap_free = m.get("SwapTotal", 0), m.get("SwapFree", 0)
    return {"total": total, "available": avail, "used": max(0, total - avail),
            "cached": m.get("Cached", 0) + m.get("Buffers", 0),
            "swap_total": swap_total, "swap_used": max(0, swap_total - swap_free)}


def _load() -> list[float]:
    try:
        return [float(x) for x in _read("loadavg").split()[:3]]
    except ValueError:
        return []


def _uptime() -> Optional[int]:
    try:
        return int(float(_read("uptime").split()[0]))
    except (ValueError, IndexError):
        return None


# ── Filesystems ────────────────────────────────────────────────────────────────

def filesystems() -> list[dict]:
    """Each distinct filesystem behind BaumLab's folders (several folders may share one)."""
    places = [("BaumLab data", DATA_DIR), ("Config", os.path.dirname(CONFIG_PATH)),
              ("Backup scratch", BACKUP_TMP), ("Container / Docker storage", "/")]
    seen: dict = {}
    for label, path in places:
        try:
            st, vfs = os.stat(path), os.statvfs(path)
        except OSError:
            continue
        if st.st_dev in seen:
            seen[st.st_dev]["used_by"].append(label)
            continue
        total = vfs.f_blocks * vfs.f_frsize
        free = vfs.f_bavail * vfs.f_frsize
        used = total - vfs.f_bfree * vfs.f_frsize
        seen[st.st_dev] = {"path": path, "used_by": [label], "total": total, "used": used, "free": free,
                           "pct": round(100.0 * used / total, 1) if total else None}
    return list(seen.values())


def _dir_size(path: str, limit_files: int = 200_000) -> Optional[int]:
    total, n = 0, 0
    try:
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
                n += 1
                if n > limit_files:
                    return total
    except OSError:
        return None
    return total


def db_size() -> Optional[int]:
    if not DB_PATH:
        return None
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.path.getsize(DB_PATH + suffix)
        except OSError:
            pass
    return total


# ── Docker ─────────────────────────────────────────────────────────────────────

def _docker():
    import docker
    return docker.from_env(timeout=30)


def _own_project(client) -> Optional[str]:
    try:
        return client.containers.get(socket.gethostname()).labels.get("com.docker.compose.project")
    except Exception:
        return None


def _container_stats(c) -> dict:
    """One `docker stats` reading. CPU is a share of the whole machine (100 % = every core busy)."""
    # Image name from the inspect data already loaded — c.image is another API call, and fails
    # when the image has since been removed
    out = {"id": c.id[:12], "name": c.name, "image": (c.attrs.get("Config") or {}).get("Image", ""),
           "project": c.labels.get("com.docker.compose.project"), "error": None}
    try:
        s = c.stats(stream=False)
    except Exception as e:
        out["error"] = str(e)[:200]
        return out
    cpu, pre = s.get("cpu_stats", {}), s.get("precpu_stats", {})
    d_cpu = cpu.get("cpu_usage", {}).get("total_usage", 0) - pre.get("cpu_usage", {}).get("total_usage", 0)
    d_sys = (cpu.get("system_cpu_usage") or 0) - (pre.get("system_cpu_usage") or 0)
    out["cpu_pct"] = round(100.0 * d_cpu / d_sys, 2) if d_sys > 0 and d_cpu >= 0 else None
    mem = s.get("memory_stats", {})
    st = mem.get("stats", {})
    # What `docker stats` shows: usage minus reclaimable page cache (cgroup v2 / v1 names)
    cache = st.get("inactive_file", st.get("total_inactive_file", 0))
    out["mem"] = max(0, mem.get("usage", 0) - cache) if mem.get("usage") is not None else None
    out["mem_limit"] = mem.get("limit")
    nets = s.get("networks") or {}
    out["net_rx"] = sum(n.get("rx_bytes", 0) for n in nets.values()) if nets else None
    out["net_tx"] = sum(n.get("tx_bytes", 0) for n in nets.values()) if nets else None
    rd = wr = 0
    for e in (s.get("blkio_stats", {}) or {}).get("io_service_bytes_recursive") or []:
        op = (e.get("op") or "").lower()
        rd += e.get("value", 0) if op == "read" else 0
        wr += e.get("value", 0) if op == "write" else 0
    out["disk_read"], out["disk_write"] = rd, wr
    out["pids"] = (s.get("pids_stats") or {}).get("current")
    return out


def _rate(key, now: float, values: tuple, store: dict) -> tuple:
    """Per-second rates from the change since the previous reading (None on the first)."""
    prev = store.get(key)
    store[key] = (now, *values)
    if not prev or now <= prev[0]:
        return tuple(None for _ in values)
    dt = now - prev[0]
    return tuple((round((v - p) / dt, 1) if v is not None and p is not None and v >= p else None)
                 for v, p in zip(values, prev[1:]))


def docker_snapshot() -> dict:
    try:
        client = _docker()
        info = client.info()
        project = _own_project(client)
        running = client.containers.list()
    except Exception as e:
        return {"error": f"Docker socket not available: {e}", "containers": [], "engine": None, "project": None}
    with ThreadPoolExecutor(max_workers=STATS_THREADS) as pool:
        rows = list(pool.map(_container_stats, running))
    now = time.monotonic()
    for r in rows:
        r["ours"] = bool(project) and r["project"] == project
        rates = _rate(r["id"], now, (r.get("net_rx"), r.get("net_tx"), r.get("disk_read"), r.get("disk_write")), _prev_ctr)
        r["net_rx_rate"], r["net_tx_rate"], r["disk_read_rate"], r["disk_write_rate"] = rates
    live = {r["id"] for r in rows}
    for k in [k for k in _prev_ctr if k not in live]:
        _prev_ctr.pop(k, None)
    rows.sort(key=lambda r: (not r["ours"], -(r.get("mem") or 0)))
    return {
        "error": None,
        "project": project,
        "engine": {"name": info.get("Name"), "os": info.get("OperatingSystem"), "kernel": info.get("KernelVersion"),
                   "cpus": info.get("NCPU"), "mem_total": info.get("MemTotal"), "driver": info.get("Driver"),
                   "root_dir": info.get("DockerRootDir"), "version": info.get("ServerVersion"),
                   "containers_running": info.get("ContainersRunning"), "containers_total": info.get("Containers"),
                   "images": info.get("Images")},
        "containers": rows,
    }


def _sum(rows: list, key: str) -> Optional[float]:
    vals = [r.get(key) for r in rows if r.get(key) is not None]
    return round(sum(vals), 2) if vals else None


# ── Sampling ───────────────────────────────────────────────────────────────────

def sample(store: bool = True) -> dict:
    """Take a reading of everything (≈1–3 s: docker stats waits for two CPU readings)."""
    with _sample_lock:
        return _sample(store)


def _sample(store: bool) -> dict:
    global _prev_cpu
    cur = _cpu_times()
    with _lock:
        cpu = _cpu_pct(_prev_cpu, cur)
        _prev_cpu = cur
    if cpu is None:                         # first reading since start: measure over a second
        time.sleep(1)
        nxt = _cpu_times()
        cpu = _cpu_pct(cur, nxt)
        with _lock:
            _prev_cpu = nxt
    mem = host_memory()
    load = _load()
    dock = docker_snapshot()
    ours = [r for r in dock["containers"] if r.get("ours")]
    now = time.monotonic()
    ifaces = []
    for name, (rx, tx) in sorted(_interfaces().items()):
        rx_rate, tx_rate = _rate(name, now, (rx, tx), _prev_if)
        ifaces.append({"name": name, "rx": rx, "tx": tx, "rx_rate": rx_rate, "tx_rate": tx_rate})
    fs = filesystems()
    data_fs = next((f for f in fs if "BaumLab data" in f["used_by"]), None)
    snap = {
        "sampled_at": datetime.utcnow().isoformat(),
        "host": {"cpu_pct": cpu, "cpus": os.cpu_count(), "cpu_model": _cpu_model(), "load": load,
                 "uptime": _uptime(), "memory": mem},
        "docker": dock,
        "stack": {"cpu_pct": _sum(ours, "cpu_pct"), "mem": _sum(ours, "mem"), "containers": len(ours),
                  "net_rx_rate": _sum(ours, "net_rx_rate"), "net_tx_rate": _sum(ours, "net_tx_rate"),
                  "disk_read_rate": _sum(ours, "disk_read_rate"), "disk_write_rate": _sum(ours, "disk_write_rate")},
        "interfaces": ifaces,
        # More than lo + one NIC means /proc/net/dev is the host's (network_mode: host)
        "host_network_visible": len([i for i in ifaces if i["name"] != "lo"]) > 1,
        "filesystems": fs,
        "db_size": db_size(),
    }
    with _lock:
        _latest.clear()
        _latest.update(snap)
    if store:
        st = snap["stack"]
        row = SystemSample(cpu_pct=cpu, load1=load[0] if load else None, mem_used=mem["used"], mem_total=mem["total"],
                           swap_used=mem["swap_used"], stack_cpu_pct=st["cpu_pct"], stack_mem=st["mem"],
                           stack_net_rx=st["net_rx_rate"], stack_net_tx=st["net_tx_rate"],
                           stack_disk_read=st["disk_read_rate"], stack_disk_write=st["disk_write_rate"],
                           disk_used=data_fs["used"] if data_fs else None, disk_total=data_fs["total"] if data_fs else None,
                           db_size=snap["db_size"])
        with Session(engine) as s:
            s.add(row)
            s.commit()
    return snap


def sample_quietly():
    """Scheduler entry point — a failed reading is skipped, never raised."""
    try:
        sample()
    except Exception as e:
        print(f"System sampler: {e}")


def latest() -> dict:
    with _lock:
        return dict(_latest)


# ── History ────────────────────────────────────────────────────────────────────

_FIELDS = ["cpu_pct", "load1", "mem_used", "mem_total", "swap_used", "stack_cpu_pct", "stack_mem",
           "stack_net_rx", "stack_net_tx", "stack_disk_read", "stack_disk_write", "disk_used", "disk_total", "db_size"]


def history(hours: int, points: int = 240) -> dict:
    """Readings over the window, averaged into at most `points` buckets, plus each field's peak."""
    since = datetime.utcnow() - timedelta(hours=hours)
    with Session(engine) as s:
        rows = s.exec(select(SystemSample).where(SystemSample.at >= since).order_by(SystemSample.at)).all()
    peaks = {}
    for f in _FIELDS:
        vals = [(getattr(r, f), r.at) for r in rows if getattr(r, f) is not None]
        if vals:
            v, at = max(vals, key=lambda x: x[0])
            peaks[f] = {"value": v, "at": at.isoformat()}
    size = max(1, -(-len(rows) // points))          # ceil
    series = []
    for i in range(0, len(rows), size):
        chunk = rows[i:i + size]
        pt = {"at": chunk[len(chunk) // 2].at.isoformat()}
        for f in _FIELDS:
            vals = [getattr(r, f) for r in chunk if getattr(r, f) is not None]
            pt[f] = round(sum(vals) / len(vals), 2) if vals else None
        series.append(pt)
    return {"hours": hours, "samples": len(rows), "points": series, "peaks": peaks,
            "first_at": rows[0].at.isoformat() if rows else None}


# ── Storage breakdown (slower: cached) ─────────────────────────────────────────

_TABLE_LABELS = {
    "syslogmessage": "Syslog (network, container and audit logs)",
    "monitorresult": "Monitor check history",
    "systemsample": "System utilization history",
    "backuprun": "Backup run logs",
    "nmapscan": "Nmap scan results",
    "alertlog": "Alert history",
    "relaymessage": "Mail relay log",
    "containersnapshot": "Docker container snapshots",
}


def _tables() -> tuple[list, dict]:
    out, pragma = [], {}
    with engine.connect() as conn:
        for key in ("page_size", "page_count", "freelist_count"):
            pragma[key] = conn.execute(text(f"PRAGMA {key}")).scalar()
        names = [r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))]
        sizes = {}
        try:   # dbstat is compiled into most SQLite builds; it walks every page, so this is cached
            for name, size in conn.execute(text("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")):
                sizes[name] = size
        except Exception:
            pass
        for name in names:
            if name.startswith("sqlite_"):
                continue
            rows = conn.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar()
            idx = sum(v for k, v in sizes.items() if k.startswith(f"ix_{name}_") or k.startswith(f"sqlite_autoindex_{name}"))
            out.append({"table": name, "label": _TABLE_LABELS.get(name, name), "rows": rows,
                        "bytes": (sizes.get(name, 0) + idx) if sizes else None})
    out.sort(key=lambda t: (-(t["bytes"] or 0), -t["rows"]))
    return out, pragma


def _docker_df() -> dict:
    try:
        df = _docker().df()
    except Exception as e:
        return {"error": str(e)[:200]}
    images = df.get("Images") or []
    vols = df.get("Volumes") or []
    ctrs = df.get("Containers") or []
    cache = df.get("BuildCache") or []
    volumes = sorted(({"name": v.get("Name"), "size": (v.get("UsageData") or {}).get("Size"),
                       "ref": (v.get("UsageData") or {}).get("RefCount")} for v in vols),
                     key=lambda v: -(v["size"] or 0))
    return {"error": None,
            "images": {"count": len(images), "size": df.get("LayersSize") or sum(i.get("Size", 0) for i in images)},
            "containers": {"count": len(ctrs), "size": sum(c.get("SizeRw") or 0 for c in ctrs)},
            "volumes": {"count": len(vols), "size": sum(max(0, v["size"] or 0) for v in volumes), "top": volumes[:15]},
            "build_cache": {"count": len(cache), "size": sum(c.get("Size", 0) for c in cache),
                            "reclaimable": sum(c.get("Size", 0) for c in cache if not c.get("InUse"))}}


def storage(refresh: bool = False) -> dict:
    with _storage_lock:
        if not refresh and _storage["data"] and time.time() - _storage["at"] < STORAGE_CACHE_SECONDS:
            return _storage["data"]
        tables, pragma = _tables()
        page = pragma.get("page_size") or 0
        folders = []
        for label, path in [("Icons", os.path.join(DATA_DIR, "icons")), ("Mail relay copies", os.path.join(DATA_DIR, "mail-relay")),
                            ("Backup scratch", BACKUP_TMP), ("Whole data folder", DATA_DIR)]:
            if os.path.isdir(path):
                folders.append({"label": label, "path": path, "size": _dir_size(path)})
        data = {"checked_at": datetime.utcnow().isoformat(),
                "database": {"path": DB_PATH, "size": db_size(),
                             "reclaimable": (pragma.get("freelist_count") or 0) * page, "tables": tables},
                "folders": folders,
                "docker": _docker_df()}
        _storage.update(at=time.time(), data=data)
        return data


def compact() -> dict:
    """VACUUM: give the database file's free pages back to the disk. Needs about the database's
    size in free space while it runs, and holds the write lock throughout (other writes wait)."""
    before = db_size() or 0
    if not DB_PATH:
        raise RuntimeError("Only an SQLite database can be compacted")
    vfs = os.statvfs(os.path.dirname(DB_PATH))
    free = vfs.f_bavail * vfs.f_frsize
    if before and free < before * 1.1:
        raise RuntimeError(f"Not enough free disk: compacting needs about {before:,} bytes free, {free:,} available")
    # VACUUM can't run inside a transaction
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    after = db_size() or 0
    with _storage_lock:
        _storage["data"] = None
    return {"before": before, "after": after, "freed": max(0, before - after)}
