"""
UniFi console backup: the Network application's own settings backup (.unf), which a replacement console
or Network server restores.

BaumLab asks the console for a fresh one over the connection in Settings → UniFi, so it needs no SSH and
changes nothing there. A .unf holds the Wi-Fi, VPN and device passwords, and UniFi encrypts every one with
the same publicly known key, so it is sealed with the recovery passphrase before it leaves this machine.

Stored as unifi/unifi_<ts>.tar.gz.enc → unifi_<ts>/network.unf, manifest.json, RESTORE.md
"""
import asyncio
import json
import os
import shutil
import tarfile
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlmodel import Session

from ..database import engine
from ..models.backup import BackupDestination
from . import backup_docker as dk
from . import backup_storage as st
from . import recovery_crypto as rc
from . import unifi
from .backup_engine import _Run, _alert_result, _claim, _release, _stamp
from .config_service import read_config, write_config
from .recovery_kits import _open_kit, _verified_upload
from .vault_backup import last_runs

KIND = "unifi"
NAME = "UniFi"
SUB_DIR = "unifi"
FORMAT = "baumlab-unifi-1"
UNF_NAME = "network.unf"
GUIDE_NAME = "RESTORE-UNIFI.md"
DEFAULTS = {"destination_id": None, "schedule_cron": "20 3 * * *", "retention_days": 90, "enabled": False}

# The same in every UniFi installation; only used to check that a file really is a backup
_UNF_KEY, _UNF_IV = b"bcyangkmluohmars", b"ubntenterpriseap"

GUIDE = """# Restore UniFi onto a replacement console

The `unifi_….tar.gz.enc` files in this folder are encrypted backups of the UniFi Network application:
networks and VLANs, Wi-Fi, firewall rules, port forwards, VPN, and the adopted switches and access points.

You need the newest `unifi_….tar.gz.enc` file, the recovery passphrase set in BaumLab, and a computer with
Python.

1. Get the `.unf` file. If BaumLab is running: Backups → Recovery kits → UniFi console → Download .unf.
   Without BaumLab, use the `open-kit.py` stored in this folder:

       pip install cryptography
       python3 open-kit.py unifi_DATE.tar.gz.enc
       tar xzf unifi_DATE.tar.gz

2. Set up the new console and update it. Its Network application must be at least as new as the one that made
   the backup (`network_version` in manifest.json, when it is known).
3. On the new console open Settings → Control Plane → Backups, choose Restore, and upload `network.unf`.
4. Check the internet (WAN) settings, VPN and port forwards, and wait for the switches and access points to
   come back online.

Not in these backups: console accounts and settings, Protect (cameras and recordings), Access, Talk, and
traffic history. UniFi's own System Config Backup covers the console and its apps.

The `.unf` file holds your network's passwords. Delete it when you're done.
"""


# ── Settings ───────────────────────────────────────────────────────────────────

def settings() -> dict:
    return {**DEFAULTS, **read_config().get("backup", {}).get("unifi_backup", {})}


def save_settings(data: dict):
    cfg = read_config()
    cfg.setdefault("backup", {})["unifi_backup"] = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    write_config(cfg)


def configured() -> bool:
    return bool(read_config().get("unifi", {}).get("url"))


def target() -> SimpleNamespace:
    """In the same shape as a job/stack/kit, for freshness and stale alerts."""
    cfg = settings()
    last, ok = last_runs(KIND)
    return SimpleNamespace(id=0, name=NAME, enabled=bool(cfg["enabled"] and cfg["destination_id"]),
                           schedule_cron=cfg["schedule_cron"], last_run_status=last.status if last else None,
                           last_run_at=last.completed_at if last else None,
                           last_success_at=ok.completed_at if ok else None)


def _destination() -> BackupDestination:
    dest_id = settings()["destination_id"]
    with Session(engine) as s:
        dest = s.get(BackupDestination, dest_id) if dest_id else None
        s.expunge_all()
    if not dest:
        raise RuntimeError("Choose a destination for the UniFi backup")
    return dest


# ── Backup ─────────────────────────────────────────────────────────────────────

def unf_problem(data: bytes) -> Optional[str]:
    """Why this doesn't look like a UniFi Network backup (an encrypted zip with the settings database), or None."""
    if not data or len(data) % 16:
        return "its size isn't that of a complete file"
    d = Cipher(algorithms.AES(_UNF_KEY), modes.CBC(_UNF_IV)).decryptor()
    plain = d.update(data) + d.finalize()
    if not plain.startswith(b"PK\x03\x04"):
        return "it isn't in the known backup format"
    if b"db.gz" not in plain:
        return "the settings database isn't in it"
    return None


async def _fetch_from_console(path: str) -> tuple[str, Optional[str]]:
    """Save a new backup to `path`. Returns (the console's file name, Network application version if known)."""
    client = unifi.from_config()
    if not client:
        raise RuntimeError("UniFi isn't connected (Settings → UniFi)")
    try:
        name = await client.download_backup(path)
        try:
            version = (await client._get("stat/sysinfo"))[0].get("version")
        except Exception:                        # only informative
            version = None
        return name, version
    finally:
        await client.close()


def run_backup():
    if not _claim(KIND, 0):
        return
    run: Optional[_Run] = None
    work_dir = None
    try:
        run = _Run(KIND, 0, NAME, "backup")
        dest = _destination()
        passphrase = rc.passphrase()
        if not passphrase:
            raise RuntimeError("Set a recovery passphrase first (Backups → Recovery kits)")
        root = f"unifi_{_stamp()}"
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"{root}_work")
        tree = os.path.join(work_dir, root)
        os.makedirs(work_dir, mode=0o700)        # the scratch folder is on the host, and this holds passwords
        os.makedirs(tree)

        run.log("Asking UniFi for a new settings backup…")
        unf = os.path.join(tree, UNF_NAME)
        source, version = asyncio.run(_fetch_from_console(unf))
        with open(unf, "rb") as fh:
            data = fh.read()
        if not data or data.lstrip()[:1] in (b"<", b"{"):
            raise RuntimeError("UniFi sent a web page or an error instead of a backup file")
        run.log(f"Received {source}: {len(data):,} bytes" + (f", Network {version}" if version else ""))
        why = unf_problem(data)
        if why:       # still stored: a new UniFi version may have changed the format
            run.log(f"The file couldn't be checked: {why}. It was stored anyway, so test it before relying on it", warning=True)
        else:
            run.log("Checked it: a UniFi backup with the settings database in it")

        with open(os.path.join(tree, "manifest.json"), "w") as fh:
            json.dump({"format": FORMAT, "source_name": source, "network_version": version,
                       "backed_up_at": datetime.utcnow().isoformat()}, fh, indent=2)
        with open(os.path.join(tree, "RESTORE.md"), "w") as fh:
            fh.write(GUIDE)
        packed = os.path.join(work_dir, f"{root}.tar.gz")
        with tarfile.open(packed, "w:gz") as tar:
            tar.add(tree, arcname=root)
        archive = packed + ".enc"
        rc.seal_file(packed, archive, passphrase)
        # Open what will be uploaded before relying on it
        copy = os.path.join(work_dir, "check.tar.gz.enc")
        shutil.copyfile(archive, copy)
        with open(os.path.join(_open_kit(copy, os.path.join(work_dir, "check"), passphrase), UNF_NAME), "rb") as fh:
            if fh.read() != data:
                raise RuntimeError("The encrypted copy doesn't open to the same file")

        _verified_upload(run, dest, archive, SUB_DIR)
        for name, text in ((GUIDE_NAME, GUIDE), (rc.OPEN_KIT_NAME, rc.OPEN_KIT_SCRIPT)):
            path = os.path.join(work_dir, name)
            with open(path, "w") as fh:
                fh.write(text)
            ok, msg = st.upload(dest, path, SUB_DIR)
            if not ok:
                run.log(f"Couldn't store {name} next to the backup: {msg}", warning=True)
        days = int(settings()["retention_days"] or 0)
        if days > 0:
            err = st.apply_retention(dest, SUB_DIR, days, ["unifi"])
            if err:
                run.log(f"Retention failed — {err}", warning=True)
        status = run.finish(size=os.path.getsize(archive), archive=f"{st.remote_name(dest)}:{SUB_DIR}/{os.path.basename(archive)}")
        _alert_result(run, "UniFi", NAME, status)
    except Exception as e:
        if run:
            run.finish(error=str(e))
            _alert_result(run, "UniFi", NAME, "failed", str(e))
        print(f"UniFi backup failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, 0)


# ── Getting one back ───────────────────────────────────────────────────────────

def list_archives() -> list[dict]:
    return [a for a in st.list_archives(_destination(), SUB_DIR) if a["name"].startswith("unifi_")]


def fetch(filename: str, passphrase: Optional[str]) -> tuple[str, bytes]:
    """Download and decrypt one backup. Returns (file name, .unf contents)."""
    dest = _destination()
    work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"unifi_download_{_stamp()}_{os.urandom(4).hex()}")
    try:
        os.makedirs(work_dir, mode=0o700)
        local = os.path.join(work_dir, filename)
        ok, msg = st.download(dest, f"{SUB_DIR}/{filename}", local)
        if not ok:
            raise RuntimeError(f"Download failed: {msg}")
        root = _open_kit(local, os.path.join(work_dir, "x"), passphrase or rc.passphrase() or "")
        with open(os.path.join(root, UNF_NAME), "rb") as fh:
            return filename.removesuffix(".tar.gz.enc") + ".unf", fh.read()
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
