"""
The reverse proxy as a Docker container, deployed from a machine backup of Nginx Proxy Manager through
Portainer: to check that a backup works, or to stand in for a proxy that died.

Nginx Proxy Manager keeps everything in two folders, and its official image expects the same two. So any backup
of it can run in a container, whether it came from Docker or not: the folders go into volumes, and the image of
the version that was backed up starts on them. When it used a separate MariaDB, that server's files go into a
third volume, and a database container starts on those. The live proxy isn't contacted.

The volumes hold the certificates' private keys, so a failed deployment takes them away again, and removing
the copy removes them too.
"""
import io
import os
import re
import secrets
import shutil
import tarfile
import time
from datetime import datetime
from typing import Optional

import yaml
from sqlmodel import Session

from ..database import engine
from ..models.backup import BackupDestination, SshBackup
from . import backup_docker as dk
from . import backup_storage as st
from . import recovery_crypto as rc
from .backup_engine import _Run, _claim, _release, _stamp
from .baumlab_test_copy import _host
from .config_service import read_config, write_config
from .portainer_docker import HELPER_IMAGE, PortainerDocker
from .recovery_kits import MIN_FREE, _ensure_space, _open_kit, tar_problem
from .ssh_backup import KIND

STACK = "baumlab-proxy-copy"
IMAGE = "jc21/nginx-proxy-manager"
VOLUMES = {"data": f"{STACK}-data", "letsencrypt": f"{STACK}-letsencrypt", "db": f"{STACK}-db"}
LABEL = "baumlab.proxy-copy"
DB_IMAGE = "jc21/mariadb-aria:latest"      # what Nginx Proxy Manager's own instructions use
DB_USER = "baumlab_copy"
START_TIMEOUT = 180                      # the first start installs certbot plugins
VERSION = re.compile(r"^\d+\.\d+\.\d+$")



def _compose(version: str, ports: dict, db: Optional[dict]) -> str:
    """The stack file. db: {image, name, password} when the settings are in MariaDB rather than SQLite."""
    env = {"DISABLE_IPV6": "true"}
    services = {"proxy": {
        "image": f"{IMAGE}:{version}", "restart": "unless-stopped", "labels": {LABEL: "1"}, "environment": env,
        "ports": [f"{ports['http']}:80", f"{ports['https']}:443", f"{ports['admin']}:81"],
        "volumes": ["data:/data", "letsencrypt:/etc/letsencrypt"]}}
    parts = ["data", "letsencrypt"]
    if db:
        env.update(DB_MYSQL_HOST="db", DB_MYSQL_PORT="3306", DB_MYSQL_NAME=db["name"], DB_MYSQL_USER=DB_USER,
                   DB_MYSQL_PASSWORD=db["password"])
        services["proxy"]["depends_on"] = ["db"]
        services["db"] = {"image": db["image"], "restart": "unless-stopped", "labels": {LABEL: "1"},
                          "command": ["--init-file=/var/lib/mysql/baumlab-init.sql"], "volumes": ["db:/var/lib/mysql"]}
        parts.append("db")
    return ("# Made by BaumLab (Backups > Machines > Deploy as Docker) from a backup of the reverse proxy.\n"
            + yaml.safe_dump({"services": services, "volumes": {p: {"external": True, "name": VOLUMES[p]} for p in parts}},
                             sort_keys=False))


def current() -> Optional[dict]:
    """Where the copy is: {backup_id, connection, endpoint_id, endpoint_name, url, ports, archive, deployed_at}, or None."""
    return read_config().get("backup", {}).get("proxy_copy")


def _remember(info: Optional[dict]):
    cfg = read_config()
    backup = cfg.setdefault("backup", {})
    backup.pop("proxy_copy", None)
    if info:
        backup["proxy_copy"] = info
    write_config(cfg)


# ── What's on the target ───────────────────────────────────────────────────────

def _existing(d: PortainerDocker) -> tuple[Optional[dict], list[str]]:
    """(stack, volumes) of a copy already on that host. Raises if something else uses those names."""
    stack = next((s for s in d.stacks() if s.get("Name") == STACK), None)
    if stack and LABEL not in d.stack_file(stack["Id"]):
        raise RuntimeError(f"There is a stack named {STACK} on that host that BaumLab didn't make. Rename or remove it first")
    volumes = []
    for name in VOLUMES.values():
        volume = d.volume(name)
        if volume and LABEL not in (volume.get("Labels") or {}):
            raise RuntimeError(f"There is a volume named {name} on that host that BaumLab didn't make. Remove it first")
        if volume:
            volumes.append(name)
    return stack, volumes


def _remove(d: PortainerDocker, run: _Run):
    stack, volumes = _existing(d)
    if stack:
        d.delete_stack(stack["Id"])
        run.log(f"Removed the stack {STACK}")
    for c in d.containers(STACK):            # what a failed deployment can leave behind
        d.remove(c["Id"])
    for name in volumes:
        d.remove_volume(name)
    if volumes:
        run.log("Removed its volumes, with the copied settings and certificates")


# ── What's in the backup ───────────────────────────────────────────────────────

class NotAProxy(RuntimeError):
    pass


def contents(names: list[str]) -> dict:
    """What a backup's file list says about Nginx Proxy Manager. Its folders are recognised by what's in them, because
    they can be anywhere: /data, a compose folder, or Docker volumes.

    Returns {data, letsencrypt, sqlite, mysql, db_name, hosts, certs}; folders that aren't there are None."""
    every = {n.removeprefix("./") for n in names}
    data = min((n.removesuffix("/nginx/proxy_host") for n in every if n.endswith("/nginx/proxy_host")), key=len, default=None)
    if not data:
        raise NotAProxy("This backup has no Nginx Proxy Manager settings in it (a data folder with nginx/proxy_host)")
    tops = {n.rsplit("/", 1)[0] for n in every if n.endswith(("/live", "/renewal", "/accounts"))}
    named = {n for n in every if n.endswith("/letsencrypt") or re.search(r"letsencrypt[^/]*/_data$", n)}
    certs = min(tops, key=len, default=None) or min(named, key=len, default=None)
    # MariaDB keeps each database in a folder and each table in files named after it
    table = next((n for n in sorted(every) if re.search(r"/proxy_host\.(frm|ibd|MAI)$", n)), None)
    mysql = table.rsplit("/", 2)[0] if table else None
    return {"data": data, "letsencrypt": certs, "sqlite": f"{data}/database.sqlite" in every,
            "mysql": mysql, "db_name": table.rsplit("/", 2)[1] if table else None,
            "hosts": sum(1 for n in every if re.fullmatch(re.escape(data) + r"/nginx/proxy_host/\d+\.conf", n)),
            "certs": sum(1 for n in every if re.fullmatch(re.escape(data) + r"/custom_ssl/[^/]+/fullchain\.pem", n)
                         or (certs and re.fullmatch(re.escape(certs) + r"/live/[^/]+/fullchain\.pem", n)))}


def _plural(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _system(root: str, name: str) -> str:
    try:
        with open(os.path.join(root, "system", name)) as fh:
            return fh.read()
    except OSError:
        return ""


def _images(root: str) -> list[tuple[str, str]]:
    """(container, image) of what ran on the machine that was backed up."""
    return [(p[0], p[1]) for p in (l.split("\t") for l in _system(root, "docker.txt").splitlines()) if len(p) >= 2]


def _version(root: str) -> Optional[str]:
    found = re.search(r"^Nginx Proxy Manager (\d+\.\d+\.\d+)\s*$", _system(root, "proxy.txt"), re.M)
    if found:
        return found.group(1)
    tags = {i.rsplit(":", 1)[-1] for _, i in _images(root) if "nginx-proxy-manager" in i}
    tags = {t for t in tags if VERSION.match(t)}
    return tags.pop() if len(tags) == 1 else None


def _db_image(root: str) -> str:
    """The database image that ran next to the proxy: its files may not open in an older one."""
    found = [(c, i) for c, i in _images(root) if re.search("maria|mysql", i)]
    near = [i for c, i in found if re.search("npm|nginx|proxy", c)] or [i for _, i in found]
    return near[0] if len(set(near)) == 1 else DB_IMAGE


def _open(dest: BackupDestination, filename: str, work_dir: str, passphrase: Optional[str], run: _Run) -> tuple[str, str, list[str]]:
    """Download and unpack an archive, and read its files.tar.gz all the way through. Returns (folder, files.tar.gz, names in it)."""
    size = next((int(a["size"]) for a in st.list_archives(dest) if a["name"] == filename), None)
    if size is None:
        raise RuntimeError(f"{filename} isn't at the destination any more")
    _ensure_space(size * 20 + MIN_FREE // 2, "downloading and unpacking the backup")
    os.makedirs(work_dir, mode=0o700)
    run.log(f"Downloading {filename}…")
    local = os.path.join(work_dir, filename)
    ok, msg = st.download(dest, filename, local)
    if not ok:
        raise RuntimeError(f"Download failed: {msg}")
    root = _open_kit(local, os.path.join(work_dir, "x"), passphrase or rc.passphrase() or "")
    files = os.path.join(root, "files.tar.gz")
    if not os.path.exists(files):
        raise RuntimeError("This backup has no files in it")
    why = tar_problem(files)
    if why:
        raise RuntimeError(f"The files in the backup are damaged: {why}")
    with tarfile.open(files, "r:gz") as t:
        return root, files, t.getnames()


def _load(backup_id: int) -> tuple[Optional[SshBackup], Optional[BackupDestination]]:
    with Session(engine) as s:
        job = s.get(SshBackup, backup_id)
        dest = s.get(BackupDestination, job.destination_id) if job else None
        s.expunge_all()
    return job, dest


def check(backup_id: int, filename: str):
    """Download a machine backup and report what's in it."""
    if not _claim(KIND, backup_id):
        return
    run: Optional[_Run] = None
    work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"check_{backup_id}_{_stamp()}")
    try:
        job, dest = _load(backup_id)
        if not job:
            return
        run = _Run(KIND, job.id, job.name, "verify")
        if not dest:
            raise RuntimeError("Destination no longer exists")
        os.makedirs(dk.BACKUP_TMP_DIR, exist_ok=True)
        root, files, names = _open(dest, filename, work_dir, None, run)
        run.log(f"It opens, and all {len(names):,} files and folders in it can be read ({os.path.getsize(files):,} bytes packed)")
        try:
            c = contents(names)
        except NotAProxy:
            c = None
            if any("nginx-proxy-manager" in i for _, i in _images(root)):
                run.log("Nginx Proxy Manager ran on that machine, but its data folder isn't in this backup", warning=True)
        if c:
            run.log(f"Nginx Proxy Manager {_version(root) or '(version not recorded)'}: {_plural(c['hosts'], 'proxy host')}, "
                    f"{_plural(c['certs'], 'certificate')}")
            if c["mysql"]:
                run.log(f"Its database is there (MariaDB, {c['db_name']})")
            elif c["sqlite"]:
                run.log("Its database is there (SQLite)")
            else:
                run.log("Its database is NOT in this backup. It probably runs in a separate container whose folder isn't backed up", warning=True)
            if not c["certs"]:
                run.log("There are no certificates in this backup", warning=True)
        run.finish()
    except Exception as e:
        if run:
            run.finish(error=str(e))
        print(f"Checking SSH backup {backup_id} failed: {e}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, backup_id)


def _repack(files: str, prefix: Optional[str], out: str, database: Optional[str] = None, extra: Optional[dict] = None):
    """The part of files.tar.gz under `prefix`, as a tar with that folder named v/. Members are passed on as they are,
    so owners, permissions and certbot's links survive. `database`: the consistent copy that replaces the live file.
    `extra`: {name: text} of files to add."""
    with tarfile.open(out, "w") as dst:
        top = tarfile.TarInfo("v")
        top.type, top.mode = tarfile.DIRTYPE, 0o755
        dst.addfile(top)
        for name, text in (extra or {}).items():
            info = tarfile.TarInfo(f"v/{name}")
            info.size, info.mode = len(text.encode()), 0o600
            dst.addfile(info, io.BytesIO(text.encode()))
        if not prefix:
            return
        with tarfile.open(files, "r:gz") as src:
            for m in src:
                name = m.name.removeprefix("./")
                if not name.startswith(prefix + "/") or ".." in name.split("/"):
                    continue
                if not (m.isreg() or m.isdir() or m.issym() or m.islnk()):
                    continue
                body = src.extractfile(m) if m.isreg() else None
                m.name = "v" + name[len(prefix):]
                if m.islnk():
                    if not m.linkname.startswith(prefix + "/"):
                        continue
                    m.linkname = "v" + m.linkname[len(prefix):]
                if database and m.name == "v/database.sqlite" and m.isreg():
                    m.size = os.path.getsize(database)
                    m.pax_headers = {}
                    with open(database, "rb") as fh:
                        dst.addfile(m, fh)
                elif not (database and m.name.startswith("v/database.sqlite-")):    # journal of the replaced file
                    dst.addfile(m, body)


# ── Deploy ─────────────────────────────────────────────────────────────────────

def _fill(d: PortainerDocker, volume: str, packed: str):
    d.create_volume(volume, {LABEL: "1"})
    helper = d.create_helper([f"{volume}:/restore/v"])
    try:
        d.put_archive(helper, "/restore", packed)
    finally:
        d.remove(helper)


def _wait_until_up(d: PortainerDocker, run: _Run, scratch: str):
    """Wait for the admin page to answer, then have nginx check the sites it was given."""
    out = os.path.join(scratch, "probe")
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        c = next((c for c in d.containers(STACK)
                  if (c.get("Labels") or {}).get("com.docker.compose.service") == "proxy"), None)
        if c and c.get("State") == "running":
            try:
                code, _ = d.exec_to_file(c["Id"], ["curl", "-sf", "http://127.0.0.1:81/api/"], out)
                if code == 0 and '"OK"' in open(out).read():
                    code, err = d.exec_to_file(c["Id"], ["nginx", "-t"], out)
                    if code != 0:
                        bad = next((l for l in err.splitlines() if "[emerg]" in l), err[-300:])
                        run.log(f"It runs, but nginx rejects part of the config: {bad.strip()[:300]}", warning=True)
                    return
            except Exception:
                pass                         # it stopped in between
        time.sleep(3)
    raise RuntimeError(f"The copy didn't answer within {START_TIMEOUT} seconds")


def deploy(backup_id: int, filename: str, connection: str, endpoint_id: int, endpoint_name: str, ports: dict,
           replace: bool, version: Optional[str], passphrase: Optional[str]):
    if not _claim(KIND, backup_id):
        return
    run: Optional[_Run] = None
    work_dir = None
    touched = False                          # anything of ours on the target that a failure must clean up
    try:
        job, dest = _load(backup_id)
        if not job:
            return
        run = _Run(KIND, job.id, f"{job.name} (Docker copy)", "restore")
        if not dest:
            raise RuntimeError("Destination no longer exists")
        os.makedirs(dk.BACKUP_TMP_DIR, exist_ok=True)
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"proxy_copy_{_stamp()}")
        root, files, names = _open(dest, filename, work_dir, passphrase, run)
        c = contents(names)
        if not c["mysql"] and not c["sqlite"]:
            raise RuntimeError("The proxy's database isn't in this backup, so a copy would start empty. It probably runs in a "
                               "separate container whose folder isn't backed up: use Find my proxy on the backup again")
        version = version or _version(root)
        if not version:
            raise RuntimeError("The backup doesn't say which version of Nginx Proxy Manager it came from. Make a new backup, "
                               "which records it, or fill in the version from the bottom of the proxy's admin page")
        run.log(f"Nginx Proxy Manager {version}: {_plural(c['hosts'], 'proxy host')}, {_plural(c['certs'], 'certificate')}")
        dump = os.path.join(root, "dumps", "npm-database.sqlite")
        packed = {part: os.path.join(work_dir, f"{part}.tar") for part in ("data", "letsencrypt")}
        _repack(files, c["data"], packed["data"], dump if os.path.exists(dump) else None)
        _repack(files, c["letsencrypt"], packed["letsencrypt"])
        db = None
        if c["mysql"]:
            # The old login may be in a Portainer stack rather than the backup, so the copy gets one of its own
            db = {"image": _db_image(root), "name": c["db_name"], "password": secrets.token_hex(24)}
            who = f"'{DB_USER}'@'%'"
            packed["db"] = os.path.join(work_dir, "db.tar")
            _repack(files, c["mysql"], packed["db"], extra={"baumlab-init.sql":
                    f"CREATE USER IF NOT EXISTS {who} IDENTIFIED BY '{db['password']}';\n"
                    f"GRANT ALL ON `{db['name']}`.* TO {who};\n"})

        with PortainerDocker(connection, endpoint_id) as d:
            stack, volumes = _existing(d)
            if (stack or volumes) and not replace:
                raise RuntimeError("There is already a copy of the proxy on that host. Tick 'Replace' to start over from this backup")
            host = _host(d, connection)
            d.pull(f"{IMAGE}:{version}")     # before anything is removed: a wrong version number stops here
            if db:
                d.pull(db["image"])
            d.pull(HELPER_IMAGE)
            touched = True
            _remove(d, run)
            for part, tar in packed.items():
                _fill(d, VOLUMES[part], tar)
            run.log(f"Copied the settings and certificates to {endpoint_name or host}")
            d.create_stack(STACK, _compose(version, ports, db), [])
            _wait_until_up(d, run, work_dir)
        url = f"http://{host}:{ports['admin']}"
        _remember({"backup_id": backup_id, "connection": connection, "endpoint_id": endpoint_id, "endpoint_name": endpoint_name,
                   "host": host, "url": url, "ports": ports, "archive": filename, "deployed_at": datetime.utcnow().isoformat()})
        run.log(f"The copy is running. Admin page: {url}, sites on ports {ports['http']} and {ports['https']}")
        run.finish()
    except Exception as e:
        if run and touched:
            try:
                with PortainerDocker(connection, endpoint_id) as d:
                    _remove(d, run)
                previous = current()
                if previous and (previous["connection"], previous["endpoint_id"]) == (connection, endpoint_id):
                    _remember(None)          # it was replaced, and now it's gone
            except Exception as again:
                run.log(f"Couldn't clean up: {again}. The volumes {', '.join(VOLUMES.values())} on that host may still "
                        "hold the certificates' private keys; remove them in Portainer", warning=True)
        if run:
            run.finish(error=str(e))
        print(f"Proxy copy failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, backup_id)


def remove():
    where = current()
    if not where or not _claim(KIND, where["backup_id"]):
        return
    run: Optional[_Run] = None
    try:
        run = _Run(KIND, where["backup_id"], "Docker copy of the proxy", "remove")
        with PortainerDocker(where["connection"], where["endpoint_id"]) as d:
            _remove(d, run)
        _remember(None)
        run.finish()
    except Exception as e:
        if run:
            run.finish(error=str(e))
        print(f"Removing the proxy copy failed: {e}")
    finally:
        _release(KIND, where["backup_id"])
