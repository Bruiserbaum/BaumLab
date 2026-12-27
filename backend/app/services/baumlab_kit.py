"""
BaumLab's own recovery kit: everything needed to bring BaumLab back on a new machine when the one it
ran on is gone. The other kits are restored *by* BaumLab; this one can't be, so restore.sh in the
repository does it with only Docker and Git.

Stored as baumlab/baumlab_<ts>.tar.gz.enc, encrypted as a whole with the recovery passphrase. It holds the
keys to everything BaumLab manages, so it is never written anywhere unencrypted except the scratch folder.

Archive layout (baumlab_<ts>/):
    RESTORE.md         what this is and how to restore it
    manifest.json      version, Git commit, what's inside and what was left out
    data/              baumlab.db (a consistent snapshot) and the other files of the data folder (icons)
    config/            config.yaml
    compose.env        the stack's environment (SECRET_KEY, VAULT_KEY, ports…), quoted for docker compose
    portainer.env      the same, unquoted, for Portainer's "Advanced mode"
    stack/             Portainer's copy of the stack file, when there is one (for reference)

Left out: Syslog lines, the mail relay's stored messages (restoring them would send old mail again), and
OpenVAS's data (it downloads its feeds again, and BaumLab sets its password again).
"""
import json
import os
import re
import shutil
import socket
import sqlite3
import tarfile
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

import httpx
import yaml
from cryptography.fernet import InvalidToken
from sqlmodel import Session

from ..database import DATABASE_URL, engine
from ..models.backup import BackupDestination
from ..models.vault import VaultAudit
from . import backup_docker as dk
from . import backup_storage as st
from . import config_service, updater, vault
from . import recovery_crypto as rc
from .backup_engine import _Run, _alert_result, _claim, _release, _stamp
from .config_service import CONFIG_PATH, decrypt, read_config, write_config
from .recovery_kits import MIN_FREE, _ensure_space, _gib, _open_kit, _verified_upload
from .sysinfo import DATA_DIR
from .vault_backup import last_runs

KIND = "baumlab"
NAME = "BaumLab"
SUB_DIR = "baumlab"
FORMAT = "baumlab-self-kit-1"
GUIDE_NAME = "RESTORE-BAUMLAB.md"
DEFAULTS = {"destination_id": None, "schedule_cron": "45 3 * * *", "retention_days": 30, "enabled": False}

# What docker-compose.yml passes to the api container. Ports and folders are read from Docker instead.
STACK_VARS = (
    "SECRET_KEY", "VAULT_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD", "TOKEN_EXPIRE_HOURS", "TZ", "SMTP_RELAY_PORT",
    "AUTHENTIK_HEADER_AUTH", "AUTHENTIK_PROXY_SECRET", "SSO_ALLOWED_GROUP", "SSO_ADMIN_GROUP", "CORS_ORIGINS",
    "OIDC_ENABLED", "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI", "OIDC_FRONTEND_URL",
)
# Emptied in the snapshot (see the module docstring)
_LEFT_OUT_TABLES = ("syslogmessage", "relaymessage")
_LEFT_OUT_FILES = ("mail-relay", ".token_signing_key")


# ── Settings ───────────────────────────────────────────────────────────────────

def settings() -> dict:
    return {**DEFAULTS, **read_config().get("backup", {}).get("baumlab_kit", {})}


def save_settings(data: dict):
    cfg = read_config()
    cfg.setdefault("backup", {})["baumlab_kit"] = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    write_config(cfg)


def target() -> SimpleNamespace:
    """In the same shape as a job/stack/kit, for freshness and stale alerts."""
    cfg = settings()
    last, ok = last_runs(KIND)
    return SimpleNamespace(id=0, name=NAME, enabled=bool(cfg["enabled"] and cfg["destination_id"]),
                           schedule_cron=cfg["schedule_cron"], last_run_status=last.status if last else None,
                           last_run_at=last.completed_at if last else None,
                           last_success_at=ok.completed_at if ok else None)


def last_verify():
    return last_runs(KIND, "verify")[0]


def _destination() -> BackupDestination:
    dest_id = settings()["destination_id"]
    with Session(engine) as s:
        dest = s.get(BackupDestination, dest_id) if dest_id else None
        s.expunge_all()
    if not dest:
        raise RuntimeError("Choose a destination for BaumLab's own kit")
    return dest


# ── What goes in ───────────────────────────────────────────────────────────────

def _db_path() -> str:
    if not DATABASE_URL.startswith("sqlite:///"):
        raise RuntimeError("BaumLab's own kit only supports the built-in SQLite database")
    return os.path.abspath(DATABASE_URL.removeprefix("sqlite:///"))


def _snapshot_db(out: str, scratch: str, own_run_id: int):
    """A consistent copy of the live database, without the left-out tables. Works on a copy, and writes a
    fresh file, so nothing that was removed can still be read from its free pages."""
    raw = os.path.join(scratch, "raw.db")
    src, copy = sqlite3.connect(_db_path(), timeout=60), sqlite3.connect(raw)
    try:
        src.backup(copy)
        for table in _LEFT_OUT_TABLES:
            copy.execute(f"DELETE FROM {table}")
        # This run is still "running" in the copy; a restored BaumLab would report it as failed
        copy.execute("DELETE FROM backuprun WHERE id = ?", (own_run_id,))
        copy.commit()
        copy.execute("VACUUM INTO ?", (out,))
    finally:
        src.close()
        copy.close()
        os.remove(raw)


def _copy_tree(src: str, dst: str, skip: set[str]):
    """Copy a folder, leaving out names in `skip` at its top level and config.yaml's temporary files."""
    def ignore(folder, names):
        top = os.path.samefile(folder, src)
        return [n for n in names if (top and n in skip) or n.startswith(".config-")]
    shutil.copytree(src, dst, ignore=ignore, symlinks=True)


def _published(container, port: str) -> Optional[str]:
    """How a container port is published, as it would be written in the stack's environment."""
    for b in (container.attrs.get("HostConfig", {}).get("PortBindings") or {}).get(port) or []:
        ip = b.get("HostIp") or ""
        return f"{ip}:{b['HostPort']}" if ip not in ("", "0.0.0.0", "::") else b["HostPort"]
    return None


def own_project() -> Optional[str]:
    """The compose project BaumLab itself runs in, or None when Docker can't be asked."""
    try:
        return dk._client().containers.get(socket.gethostname()).labels.get("com.docker.compose.project")
    except Exception:
        return None


def _host_settings(run: _Run) -> tuple[dict, Optional[str]]:
    """(ports and folders set for this stack, compose project name) from BaumLab's own containers."""
    out: dict = {}
    try:
        client = dk._client()
        api = client.containers.get(socket.gethostname())
        project = api.labels.get("com.docker.compose.project")
        work_dir = api.labels.get("com.docker.compose.project.working_dir", "").rstrip("/")
        ports = [(api, "8000/tcp", "API_PORT"), (api, "514/udp", "SYSLOG_PORT")]
        ui = client.containers.list(all=True, filters={"label": [f"com.docker.compose.project={project}",
                                                                 "com.docker.compose.service=frontend"]})
        ports += [(c, "80/tcp", "UI_PORT") for c in ui[:1]]
        for container, port, var in ports:
            value = _published(container, port)
            if value:
                out[var] = value
        for m in api.attrs.get("Mounts") or []:
            var = {"/app/data": "BAUMLAB_DATA_PATH", "/app/config": "BAUMLAB_CONFIG_PATH"}.get(m.get("Destination"))
            source = m.get("Source", "")
            # ./data next to the compose file is the default, and Portainer's own folder won't exist elsewhere
            if var and m.get("Type") == "bind" and not source.startswith("/data/compose/") \
                    and not (work_dir and source.startswith(work_dir + "/")):
                out[var] = source
        return out, project
    except Exception as e:
        run.log(f"Couldn't read BaumLab's ports and folders from Docker ({e}): the defaults will be used "
                "after a restore", warning=True)
        return out, None


def portainer_stack(project: Optional[str]) -> dict:
    """{commit, ref, file} of BaumLab's stack if one of the Portainer connections deployed it from Git."""
    repo = updater.get_config()["repo"].lower()
    preferred = updater.get_config()["portainer_connection"]
    connections = read_config().get("portainer", {}).get("connections", [])
    for conn in sorted(connections, key=lambda c: c.get("name") != preferred):
        try:
            headers = {"X-API-Key": decrypt(conn.get("api_key", ""))} if conn.get("api_key") else {}
            with httpx.Client(base_url=conn["url"].rstrip("/"), headers=headers, timeout=15, verify=False) as c:
                stacks = c.get("/api/stacks").raise_for_status().json()
                for s in stacks:
                    git = s.get("GitConfig") or {}
                    url = (git.get("URL") or "").lower().removesuffix(".git")
                    if s.get("Name") == project and url.endswith("/" + repo):
                        text = c.get(f"/api/stacks/{s['Id']}/file").raise_for_status().json().get("StackFileContent")
                        return {"commit": git.get("ConfigHash") or None, "ref": git.get("ReferenceName") or None, "file": text}
        except Exception as e:
            print(f"BaumLab kit: couldn't look for the stack on Portainer '{conn.get('name')}': {e}")
    return {"commit": None, "ref": None, "file": None}


_PLAIN = re.compile(r"[A-Za-z0-9_./:@%+=,~-]*")


def _quote(value: str) -> str:
    """A value as docker compose reads it from an .env file, taken literally."""
    if _PLAIN.fullmatch(value):
        return value
    if "'" not in value and "\n" not in value:
        return f"'{value}'"
    for a, b in (("\\", "\\\\"), ('"', '\\"'), ("$", "\\$"), ("\n", "\\n")):
        value = value.replace(a, b)
    return f'"{value}"'


# ── Checking a kit ─────────────────────────────────────────────────────────────

def _encrypted_values(node) -> list[str]:
    if isinstance(node, dict):
        return [v for x in node.values() for v in _encrypted_values(x)]
    if isinstance(node, list):
        return [v for x in node for v in _encrypted_values(x)]
    return [node] if isinstance(node, str) and node.startswith(config_service._ENC_PREFIX) else []


def _opens(fernet, token: str) -> bool:
    try:
        fernet.decrypt(token.encode())
        return True
    except InvalidToken:
        return False


def read_env(root: str) -> dict:
    """The stack's environment as an unpacked kit holds it."""
    return dict(line.rstrip("\n").split("=", 1) for line in open(os.path.join(root, "portainer.env")) if "=" in line)


def check_kit(root: str) -> tuple[str, list[str]]:
    """(summary, warnings) for an unpacked kit. Raises if BaumLab couldn't be brought back from it.
    The kit is checked against the keys *in the kit*, since those are what a restored BaumLab will have."""
    manifest = json.load(open(os.path.join(root, "manifest.json")))
    if manifest.get("format") != FORMAT:
        raise RuntimeError("That isn't a kit of BaumLab itself")
    env = read_env(root)

    db = sqlite3.connect(os.path.join(root, "data", "baumlab.db"))
    try:
        found = db.execute("PRAGMA integrity_check").fetchone()[0]
        if found != "ok":
            raise RuntimeError(f"The database copy is damaged: {found}")
        admins = db.execute("SELECT count(*) FROM user WHERE is_admin").fetchone()[0]
        sealed = [t for row in db.execute("SELECT secret_enc, notes_enc FROM vaultentry") for t in row if t]
        entries = db.execute("SELECT count(*) FROM vaultentry").fetchone()[0]
        services = db.execute("SELECT count(*) FROM service").fetchone()[0]
        prefix = config_service._ENC_PREFIX
        stored = [t for (t,) in db.execute("SELECT config_enc FROM backupdestination") if t.startswith(prefix)]
    finally:
        db.close()
    config = os.path.join(root, "config", os.path.basename(CONFIG_PATH))
    if os.path.exists(config):
        stored += _encrypted_values(yaml.safe_load(open(config)) or {})

    secret_key = env.get("SECRET_KEY", "")
    checks = [("vault value", vault.fernet_for(env.get("VAULT_KEY", "").strip() or secret_key), sealed),
              ("stored credential", config_service.fernet_for(secret_key), [t[len(prefix):] for t in stored])]
    warnings = []
    for what, fernet, tokens in checks:
        bad = sum(not _opens(fernet, t) for t in tokens)
        if bad and bad == len(tokens):
            raise RuntimeError(f"The keys in the kit don't open any {what} — was SECRET_KEY or VAULT_KEY changed?")
        if bad:
            warnings.append(f"{bad} of {len(tokens)} {what}s can't be opened with the current keys, "
                            "so BaumLab can't read them now either")
    if not admins:
        warnings.append("There is no admin account in it")
    return (f"{services} services, {entries} vault entries, {admins} admin account(s), "
            f"{len(sealed) + len(stored)} encrypted values checked against the keys in the kit"), warnings


# ── Backup ─────────────────────────────────────────────────────────────────────

GUIDE = """# Bring BaumLab back on a new machine

The `baumlab_….tar.gz.enc` files in this folder are encrypted backups of BaumLab itself: its database,
vault, settings, icons and keys.

You need:

- a Linux machine with Docker and Git
- the newest `baumlab_….tar.gz.enc` file from this folder
- the recovery passphrase that was set in BaumLab (Backups → Recovery kits)

Get the restore script from the repository rather than from anywhere else, because it will ask for the
passphrase:

```sh
git clone {repo_url} /opt/baumlab
sudo /opt/baumlab/restore.sh /path/to/baumlab_DATE.tar.gz.enc
```

To try a kit while the real BaumLab is still running, use another machine and add `--paused`. The copy then
runs no backups, checks, alerts or syncs of its own.

To run it as a Portainer stack, add `--files-only`; the script puts the files in place and says what to
enter in Portainer. `restore.sh --help` lists everything else.
"""


def repo_url() -> str:
    return f"https://github.com/{updater.get_config()['repo']}"


def _build(run: _Run, work_dir: str, root: str) -> str:
    """Collect everything into work_dir/root. Returns that folder."""
    db_path = _db_path()
    tree = os.path.join(work_dir, root)
    os.makedirs(tree)
    _copy_tree(DATA_DIR, os.path.join(tree, "data"),
               {*_LEFT_OUT_FILES, *(os.path.basename(db_path) + x for x in ("", "-wal", "-shm", "-journal"))})
    _snapshot_db(os.path.join(tree, "data", "baumlab.db"), work_dir, run.id)
    config_dir = os.path.dirname(os.path.abspath(CONFIG_PATH))
    if os.path.isdir(config_dir):
        _copy_tree(config_dir, os.path.join(tree, "config"), set())
    else:
        os.makedirs(os.path.join(tree, "config"))

    host, project = _host_settings(run)
    env = {**{k: os.environ[k] for k in STACK_VARS if os.environ.get(k)}, **host}
    with open(os.path.join(tree, "compose.env"), "w") as fh:
        fh.writelines(f"{k}={_quote(v)}\n" for k, v in env.items())
    with open(os.path.join(tree, "portainer.env"), "w") as fh:
        fh.writelines(f"{k}={v}\n" for k, v in env.items())

    stack = portainer_stack(project)
    if stack["file"]:
        os.makedirs(os.path.join(tree, "stack"))
        with open(os.path.join(tree, "stack", "docker-compose.yml"), "w") as fh:
            fh.write(stack["file"])
    commit = stack["commit"] if re.fullmatch(r"[0-9a-f]{40}", stack["commit"] or "") else ""
    # On its own so restore.sh can read it without a JSON parser
    with open(os.path.join(tree, "commit"), "w") as fh:
        fh.write(commit + "\n")
    with open(os.path.join(tree, "manifest.json"), "w") as fh:
        json.dump({"format": FORMAT, "version": updater.current_version(), "commit": commit or None,
                   "repo_url": repo_url(), "backed_up_at": datetime.utcnow().isoformat(), "env": sorted(env),
                   "left_out": ["Syslog lines", "mail relay messages", "OpenVAS data"]}, fh, indent=2)
    with open(os.path.join(tree, "RESTORE.md"), "w") as fh:
        fh.write(GUIDE.format(repo_url=repo_url()))
    run.log(f"Collected the database ({os.path.getsize(os.path.join(tree, 'data', 'baumlab.db')):,} bytes), settings, "
            f"icons and {len(env)} stack variables"
            + (f" at commit {commit[:7]}" if commit else ". The deployed Git commit isn't known, so a restore uses the newest version"))
    return tree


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
        os.makedirs(dk.BACKUP_TMP_DIR, exist_ok=True)
        db_size = os.path.getsize(_db_path())
        _ensure_space(db_size * 4 + MIN_FREE // 2, f"copying and packing BaumLab's database ({_gib(db_size)})")
        root = f"baumlab_{_stamp()}"
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"{root}_work")
        os.makedirs(work_dir, mode=0o700)        # the scratch folder is on the host, and this holds every key
        tree = _build(run, work_dir, root)
        with Session(engine) as s:
            s.add(VaultAudit(entry_title="BaumLab recovery kit (whole vault)", actor="backup:baumlab", action="export"))
            s.commit()

        packed = os.path.join(work_dir, f"{root}.tar.gz")
        with tarfile.open(packed, "w:gz") as tar:
            tar.add(tree, arcname=root)
        shutil.rmtree(tree)
        archive = packed + ".enc"
        rc.seal_file(packed, archive, passphrase)
        os.remove(packed)
        # Open what will be uploaded, the way a restore does, before relying on it
        copy = os.path.join(work_dir, "check.tar.gz.enc")
        os.link(archive, copy)
        summary, warnings = check_kit(_open_kit(copy, os.path.join(work_dir, "check"), passphrase))
        shutil.rmtree(os.path.join(work_dir, "check"))
        run.log(f"Opened it again and checked it: {summary}")
        for w in warnings:
            run.log(w, warning=True)

        _verified_upload(run, dest, archive, SUB_DIR)
        for name, text in ((GUIDE_NAME, GUIDE.format(repo_url=repo_url())), (rc.OPEN_KIT_NAME, rc.OPEN_KIT_SCRIPT)):
            path = os.path.join(work_dir, name)
            with open(path, "w") as fh:
                fh.write(text)
            ok, msg = st.upload(dest, path, SUB_DIR)
            if not ok:
                run.log(f"Couldn't store {name} next to the kit: {msg}", warning=True)
        days = int(settings()["retention_days"] or 0)
        if days > 0:
            err = st.apply_retention(dest, SUB_DIR, days, ["baumlab"])
            if err:
                run.log(f"Retention failed — {err}", warning=True)
        status = run.finish(size=os.path.getsize(archive), archive=f"{st.remote_name(dest)}:{SUB_DIR}/{os.path.basename(archive)}")
        _alert_result(run, "recovery kit", NAME, status)
    except Exception as e:
        if run:
            run.finish(error=str(e))
            _alert_result(run, "recovery kit", NAME, "failed", str(e))
        print(f"BaumLab kit failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, 0)


def list_archives() -> list[dict]:
    return [a for a in st.list_archives(_destination(), SUB_DIR) if a["name"].startswith("baumlab_")]


def run_verify():
    """Download the newest kit and check that BaumLab could be brought back from it."""
    if not _claim(KIND, 0):
        return
    run: Optional[_Run] = None
    work_dir = None
    try:
        run = _Run(KIND, 0, NAME, "verify")
        dest = _destination()
        archives = list_archives()
        if not archives:
            raise RuntimeError("No kits uploaded yet")
        newest = archives[0]
        _ensure_space(int(newest["size"]) * 12 + MIN_FREE // 2, "downloading and unpacking the kit")
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"baumlab_verify_{_stamp()}")
        os.makedirs(work_dir, mode=0o700)
        local = os.path.join(work_dir, newest["name"])
        run.log(f"Checking {newest['name']} ({int(newest['size']):,} bytes)")
        ok, msg = st.download(dest, f"{SUB_DIR}/{newest['name']}", local)
        if not ok:
            raise RuntimeError(f"Download failed: {msg}")
        summary, warnings = check_kit(_open_kit(local, os.path.join(work_dir, "kit"), rc.passphrase() or ""))
        run.log(f"Opens with the current recovery passphrase: {summary}")
        for w in warnings:
            run.log(w, warning=True)
        run.finish()
    except Exception as e:
        if run:
            run.finish(error=str(e))
            _alert_result(run, "recovery kit verification", NAME, "failed", str(e))
        print(f"BaumLab kit verify failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, 0)


def verify_scheduled():
    if target().enabled:
        run_verify()
