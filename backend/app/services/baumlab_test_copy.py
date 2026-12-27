"""
A paused copy of BaumLab on another Docker host, deployed from one of its own recovery kits through Portainer:
for checking that a kit works, or trying things out without touching the real BaumLab.

The files go into two volumes, then Portainer builds docker-compose.test.yml from the same Git reference the
real BaumLab runs. This never restores over a real BaumLab; that stays with restore.sh, because
by the time it's needed there is no BaumLab to click in.

The copy holds every credential the real one does, so a failed deployment takes its volumes away again, and
removing the copy removes them too.
"""
import os
import shlex
import shutil
import tarfile
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlsplit

from sqlmodel import Session

from ..database import engine
from ..models.vault import VaultAudit
from . import backup_docker as dk
from . import backup_storage as st
from . import baumlab_kit as bk
from . import recovery_crypto as rc
from .backup_engine import _Run, _claim, _release, _stamp
from .config_service import read_config, write_config
from .portainer_docker import HELPER_IMAGE, PortainerDocker
from .recovery_kits import MIN_FREE, _ensure_space, _open_kit

STACK = "baumlab-test"
COMPOSE_FILE = "docker-compose.test.yml"
VOLUMES = {"data": f"{STACK}-data", "config": f"{STACK}-config"}
LABEL = "baumlab.test-copy"
ENV_FILE = "test-copy.env"               # read by docker-compose.test.yml
# What the copy needs from the stack's environment. No Authentik settings: they're for the real one's address.
ENV_VARS = ("SECRET_KEY", "VAULT_KEY", "TOKEN_EXPIRE_HOURS", "TZ")
START_TIMEOUT = 120


def current() -> Optional[dict]:
    """Where the test copy is: {connection, endpoint_id, endpoint_name, url, kit, deployed_at}, or None."""
    return read_config().get("backup", {}).get("baumlab_test_copy")


def _remember(info: Optional[dict]):
    cfg = read_config()
    backup = cfg.setdefault("backup", {})
    backup.pop("baumlab_test_copy", None)
    if info:
        backup["baumlab_test_copy"] = info
    write_config(cfg)


# ── What's on the target ───────────────────────────────────────────────────────

def _existing(d: PortainerDocker) -> tuple[Optional[dict], list[str]]:
    """(stack, volumes) of a test copy already on that host. Raises if something else uses those names."""
    stack = next((s for s in d.stacks() if s.get("Name") == STACK), None)
    if stack and (stack.get("GitConfig") or {}).get("ConfigFilePath") != COMPOSE_FILE:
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
        run.log("Removed its volumes, with the copied database, settings and keys")


def _host(d: PortainerDocker, connection: str) -> str:
    """The address people reach that Docker host at."""
    info = d.endpoint()
    for url in (info.get("PublicURL") or "", info.get("URL") or ""):
        if url and not url.startswith(("unix:", "npipe:")):
            host = urlsplit(url if "://" in url else f"//{url}").hostname
            if host:
                return host
    conn = next(c for c in read_config()["portainer"]["connections"] if c.get("name") == connection)
    return urlsplit(conn["url"]).hostname or "?"


# ── Deploy ─────────────────────────────────────────────────────────────────────

def _fill(d: PortainerDocker, volume: str, folder: str, scratch: str):
    d.create_volume(volume, {LABEL: "1"})
    packed = os.path.join(scratch, "upload.tar")
    with tarfile.open(packed, "w") as tar:
        tar.add(folder, arcname="v")
    helper = d.create_helper([f"{volume}:/restore/v"])
    try:
        d.put_archive(helper, "/restore", packed)
    finally:
        d.remove(helper)
        os.remove(packed)


def _wait_until_up(d: PortainerDocker, scratch: str):
    """Wait for the copy's API, and make sure it really is paused."""
    out = os.path.join(scratch, "version.json")
    probe = ["python", "-c", "import json, urllib.request as u; "
             "print(json.load(u.urlopen('http://127.0.0.1:8000/api/auth/version', timeout=5)).get('paused'))"]
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        api = next((c for c in d.containers(STACK)
                    if (c.get("Labels") or {}).get("com.docker.compose.service") == "api"), None)
        if api and api.get("State") == "running":
            try:
                code, _ = d.exec_to_file(api["Id"], probe, out)
            except Exception:
                code = 1                         # it stopped in between
            if code == 0:
                if open(out).read().strip() != "True":
                    raise RuntimeError("The copy started without being paused, so it was taken down again")
                return
        time.sleep(3)
    raise RuntimeError(f"The copy didn't answer within {START_TIMEOUT} seconds")


def deploy(filename: str, connection: str, endpoint_id: int, endpoint_name: str, port: int, replace: bool,
           passphrase: Optional[str], actor: str):
    if not _claim(bk.KIND, 0):
        return
    run: Optional[_Run] = None
    work_dir = None
    touched = False                              # anything of ours on the target that a failure must clean up
    try:
        run = _Run(bk.KIND, 0, "BaumLab test copy", "restore")
        dest = bk._destination()
        size = next((int(a["size"]) for a in bk.list_archives() if a["name"] == filename), None)
        if size is None:
            raise RuntimeError(f"{filename} isn't at the destination any more")
        os.makedirs(dk.BACKUP_TMP_DIR, exist_ok=True)
        _ensure_space(size * 20 + MIN_FREE // 2, "downloading and unpacking the kit")
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"baumlab_test_{_stamp()}")
        os.makedirs(work_dir, mode=0o700)
        run.log(f"Downloading {filename}…")
        local = os.path.join(work_dir, filename)
        ok, msg = st.download(dest, f"{bk.SUB_DIR}/{filename}", local)
        if not ok:
            raise RuntimeError(f"Download failed: {msg}")
        root = _open_kit(local, os.path.join(work_dir, "kit"), passphrase or rc.passphrase() or "")
        summary, warnings = bk.check_kit(root)
        run.log(f"The kit opens and checks out: {summary}")
        for w in warnings:
            run.log(w, warning=True)
        env = bk.read_env(root)
        with open(os.path.join(root, "config", ENV_FILE), "w") as fh:
            fh.writelines(f"{k}={shlex.quote(env[k])}\n" for k in ENV_VARS if env.get(k))
        os.chmod(os.path.join(root, "config", ENV_FILE), 0o600)

        with PortainerDocker(connection, endpoint_id) as d:
            stack, volumes = _existing(d)
            if (stack or volumes) and not replace:
                raise RuntimeError("There is already a test copy on that host. Tick 'Replace' to start over from this kit")
            host = _host(d, connection)
            touched = True
            _remove(d, run)
            with Session(engine) as s:
                s.add(VaultAudit(entry_title=f"BaumLab test copy on {endpoint_name or host} (whole vault)", actor=actor, action="export"))
                s.commit()
            d.pull(HELPER_IMAGE)
            for part, volume in VOLUMES.items():
                _fill(d, volume, os.path.join(root, part), work_dir)
            run.log(f"Copied the data and settings to {endpoint_name or host}")

            ref = bk.portainer_stack(bk.own_project())["ref"] or ""
            run.log(f"Building and starting it there from Git ({ref or 'default branch'}). The first time takes a few minutes…")
            d.create_git_stack(STACK, bk.repo_url(), ref, COMPOSE_FILE, [{"name": "UI_PORT", "value": str(port)}])
            _wait_until_up(d, work_dir)
        url = f"http://{host}:{port}"
        _remember({"connection": connection, "endpoint_id": endpoint_id, "endpoint_name": endpoint_name, "url": url,
                   "kit": filename, "deployed_at": datetime.utcnow().isoformat()})
        run.log(f"The test copy is running, paused, at {url}")
        run.finish()
    except Exception as e:
        if run and touched:
            try:
                with PortainerDocker(connection, endpoint_id) as d:
                    _remove(d, run)
                previous = current()
                if previous and (previous["connection"], previous["endpoint_id"]) == (connection, endpoint_id):
                    _remember(None)              # it was replaced, and now it's gone
            except Exception as again:
                run.log(f"Couldn't clean up: {again}. The volumes {', '.join(VOLUMES.values())} on that host may still "
                        "hold BaumLab's keys; remove them in Portainer", warning=True)
        if run:
            run.finish(error=str(e))
        print(f"BaumLab test copy failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(bk.KIND, 0)


def remove():
    if not _claim(bk.KIND, 0):
        return
    run: Optional[_Run] = None
    try:
        where = current()
        if not where:
            return
        run = _Run(bk.KIND, 0, "BaumLab test copy", "remove")
        with PortainerDocker(where["connection"], where["endpoint_id"]) as d:
            _remove(d, run)
        _remember(None)
        run.finish()
    except Exception as e:
        if run:
            run.finish(error=str(e))
        print(f"Removing the BaumLab test copy failed: {e}")
    finally:
        _release(bk.KIND, 0)
