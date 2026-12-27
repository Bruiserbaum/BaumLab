"""
Backups of machines BaumLab reaches over SSH — no Docker or Portainer on the other end.

The paths are archived ON the machine (`tar -czf -`) and streamed back over the Terminal
host's connection, so nothing has to be installed there beyond tar and a shell. Root-owned
files are read with sudo: passwordless (`sudo -n`) if allowed, otherwise with the SSH
login's password when the host signs in with one.

Archive layout:  <name>_<ts>/RESTORE.md, manifest.json, files.tar.gz (paths relative to /), dumps/*, system/*.txt
Restore:         files.tar.gz is copied over with SFTP and unpacked into / or into a folder, on the same
                 machine or on another one that replaces it.

With "encrypt" on, the archive is sealed with the recovery passphrase before it leaves BaumLab, in the same
format as recovery kits (<name>_<ts>.tar.gz.enc): these files are often private keys and passwords.

Runs in the backup scheduler's worker threads, like the other backups; each run gets its own
event loop for asyncssh.
"""
import asyncio
import json
import os
import shlex
import shutil
import tarfile
from datetime import datetime
from typing import Optional

import asyncssh
from fastapi import HTTPException
from sqlmodel import Session

from ..database import engine
from ..models.backup import BackupDestination, SshBackup
from ..models.terminal import SshHost
from ..models.vault import VaultEntry
from . import backup_docker as dk
from . import backup_storage as st
from . import recovery_crypto as rc
from . import ssh, ssh_profiles, vault
from .backup_engine import _Run, _alert_result, _claim, _record_result, _release, _stamp
from .recovery_kits import _open_kit, _verified_upload, tar_problem

KIND = "ssh"
COMMAND_TIMEOUT = 900          # pre / post commands
TAR_TIMEOUT = 6 * 3600         # one archive stream

# Gathered when "system info" is on — enough to rebuild the box by hand. Failures are ignored.
SYSTEM_INFO = {
    "os-release.txt": "cat /etc/os-release 2>/dev/null; echo; uname -a",
    "packages.txt": "(dpkg-query -W -f='${Package} ${Version}\\n' 2>/dev/null || rpm -qa 2>/dev/null || apk info -v 2>/dev/null) | sort",
    "services-enabled.txt": "systemctl list-unit-files --state=enabled --no-pager 2>/dev/null || rc-update show 2>/dev/null",
    "crontab.txt": "crontab -l 2>/dev/null; echo '--- /etc/crontab'; cat /etc/crontab 2>/dev/null; echo '--- /etc/cron.d'; ls -la /etc/cron.d 2>/dev/null",
    "network.txt": "ip -br addr 2>/dev/null || ifconfig 2>/dev/null; echo; ip route 2>/dev/null",
    "listening.txt": "ss -tulpn 2>/dev/null || netstat -tulpn 2>/dev/null",
    "disks.txt": "df -h 2>/dev/null; echo; lsblk 2>/dev/null; echo; cat /etc/fstab 2>/dev/null",
    # What a rebuilt proxy has to match: versions, and the certbot DNS plugins wildcard certificates renew with
    "proxy.txt": "for n in nginx /usr/local/openresty/nginx/sbin/nginx; do command -v $n >/dev/null 2>&1 && $n -v 2>&1; done; "
                 "[ -f /app/package.json ] && echo \"Nginx Proxy Manager $(sed -n 's/.*\"version\": *\"\\([^\"]*\\)\".*/\\1/p' /app/package.json | head -1)\"; "
                 "for p in /opt/certbot/bin/pip pip3; do command -v $p >/dev/null 2>&1 && $p list 2>/dev/null | grep -i certbot && break; done; "
                 # Only this one variable: a container's environment can hold passwords
                 "for c in $(docker ps -aq 2>/dev/null); do docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $c | "
                 "sed -n 's/^NPM_BUILD_VERSION=/Nginx Proxy Manager /p'; done",
    "docker.txt": "docker ps -a --format '{{.Names}}\\t{{.Image}}\\t{{.Status}}' 2>/dev/null",
}


class SshBackupError(Exception):
    pass


def clean_paths(paths: list[str]) -> list[str]:
    """Absolute, normalised, de-duplicated; '/' itself is refused (back up folders, not the disk)."""
    out = []
    for p in paths:
        p = (p or "").strip()
        if not p:
            continue
        if not p.startswith("/"):
            raise ValueError(f"'{p}' isn't an absolute path (start it with /)")
        norm = os.path.normpath(p)
        if norm == "/":
            raise ValueError("Back up specific folders rather than the whole disk ( / )")
        if norm not in out:
            out.append(norm)
    return out


# ── Connection helpers ─────────────────────────────────────────────────────────

class _Machine:
    """One SSH connection plus how to run commands as root on it."""

    def __init__(self, conn: "asyncssh.SSHClientConnection", host: SshHost, sudo_password: Optional[str]):
        self.conn, self.host = conn, host
        self.sudo_mode = "none"          # none | nopasswd | password
        self._sudo_password = sudo_password

    async def setup_sudo(self, wanted: bool):
        if not wanted:
            return
        r = await self.conn.run("id -u", check=False)
        if (r.stdout or "").strip().splitlines()[-1:] == ["0"]:     # last line: a .bashrc may print a banner first
            return                       # already root
        r = await self.conn.run("sudo -n true", check=False)
        if r.exit_status == 0:
            self.sudo_mode = "nopasswd"
            return
        if self._sudo_password:
            r = await self.conn.run("sudo -S -p '' true", input=self._sudo_password + "\n", check=False)
            if r.exit_status == 0:
                self.sudo_mode = "password"
                return
            raise SshBackupError(f"{self.host.username} isn't allowed to use sudo on {self.host.address} "
                                 f"({(r.stderr or '').strip()[:200] or 'refused'}) — turn off 'Use sudo' or fix sudoers")
        raise SshBackupError(f"sudo on {self.host.address} needs a password, and this host signs in with a key. "
                             f"Allow passwordless sudo for {self.host.username} (e.g. for tar only), or turn off 'Use sudo'")

    def wrap(self, command: str) -> tuple[str, Optional[str]]:
        """Command line to run as root (when sudo is on) and the stdin prefix it needs."""
        if self.sudo_mode == "nopasswd":
            return f"sudo -n sh -c {shlex.quote(command)}", None
        if self.sudo_mode == "password":
            return f"sudo -S -p '' sh -c {shlex.quote(command)}", self._sudo_password + "\n"
        return command, None

    async def run(self, command: str, as_root: bool = True, timeout: int = COMMAND_TIMEOUT) -> "asyncssh.SSHCompletedProcess":
        cmd, stdin = self.wrap(command) if as_root else (command, None)
        return await asyncio.wait_for(self.conn.run(cmd, input=stdin, check=False), timeout)


async def _open(host_id: int, actor: str, use_sudo: bool) -> _Machine:
    try:
        conn, host = await ssh.connect(host_id, actor)
    except HTTPException as e:               # vault locked
        raise SshBackupError(str(e.detail))
    except ssh.SshError as e:
        raise SshBackupError(str(e))
    password = None
    if use_sudo and host.auth_type == "password" and host.credential_id:
        with Session(engine) as s:
            entry = s.get(VaultEntry, host.credential_id)
            password = vault.decrypt(entry.secret_enc) if entry and entry.secret_enc else None
    machine = _Machine(conn, host, password)
    try:
        await machine.setup_sudo(use_sudo)
    except Exception:
        conn.close()
        raise
    return machine


async def check_paths(host_id: int, paths: list[str], use_sudo: bool, actor: str) -> dict:
    """Before saving: does each path exist on the machine, and how big is it?"""
    paths = clean_paths(paths)
    m = await _open(host_id, actor, use_sudo)
    try:
        out = []
        for p in paths:
            q = shlex.quote(p)
            r = await m.run(f"if [ -e {q} ]; then du -skH {q} 2>/dev/null | cut -f1; else echo MISSING; fi", timeout=120)
            text = (r.stdout or "").strip()
            if text == "MISSING":
                out.append({"path": p, "exists": False, "size": None})
            else:
                kb = text.splitlines()[-1] if text else ""
                out.append({"path": p, "exists": True, "size": int(kb) * 1024 if kb.isdigit() else None})
        tar = await m.run("tar --version 2>&1 | head -1", as_root=False, timeout=30)
        return {"paths": out, "sudo": m.sudo_mode, "tar": (tar.stdout or "").strip() or "not found",
                "host": f"{m.host.username}@{m.host.address}"}
    finally:
        m.conn.close()


# ── Backup ─────────────────────────────────────────────────────────────────────

async def _stream_to_file(m: _Machine, command: str, local_path: str, run: _Run) -> tuple[int, str]:
    """Run `command` (as root when sudo is on) and write its stdout to local_path. Returns (exit, stderr)."""
    cmd, stdin = m.wrap(command)
    proc = await m.conn.create_process(cmd, encoding=None)
    if stdin:
        proc.stdin.write(stdin.encode())
    proc.stdin.write_eof()
    err_chunks: list[bytes] = []

    async def drain_err():
        while True:
            chunk = await proc.stderr.read(65536)
            if not chunk:
                break
            err_chunks.append(chunk)

    err_task = asyncio.create_task(drain_err())
    written, next_report = 0, 256 * 1024 * 1024
    with open(local_path, "wb") as fh:
        while True:
            chunk = await proc.stdout.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            written += len(chunk)
            if written >= next_report:
                run.log(f"  …{written / 1024 / 1024:,.0f} MB received")
                next_report += 256 * 1024 * 1024
    await err_task
    await proc.wait()
    return proc.exit_status if proc.exit_status is not None else -1, b"".join(err_chunks).decode(errors="replace")


async def _run_commands(m: _Machine, commands: list[dict], what: str, run: _Run, fatal: bool):
    """Run plan commands in order. Logs show `display` (secrets hidden), never `cmd`."""
    for c in commands:
        run.log(f"Running {what} ({c['label']}): {c['display']}")
        try:
            r = await m.run(c["cmd"])
        except Exception as e:
            if fatal:
                raise SshBackupError(f"{what.capitalize()} ({c['label']}) failed: {e}")
            run.log(f"{what.capitalize()} ({c['label']}) failed: {e}", warning=True)
            continue
        for line in (r.stdout or "").strip().splitlines()[-10:]:
            run.log(f"  {line}")
        if r.exit_status != 0:
            msg = f"{what.capitalize()} ({c['label']}) failed (exit {r.exit_status}): {(r.stderr or '').strip()[:300]}"
            if fatal:
                raise SshBackupError(msg)
            run.log(msg, warning=True)


async def _backup(job: SshBackup, plan: dict, tmp_dir: str, run: _Run) -> dict:
    m = await _open(job.host_id, f"backup:{job.name}", job.use_sudo)
    run.log(f"Connected to {m.host.username}@{m.host.address}" +
            {"nopasswd": " (sudo)", "password": " (sudo with the login password)"}.get(m.sudo_mode, ""))
    pre_started = False
    try:
        # Which paths exist? tar stores a symlink as a link, so what it points to is added as well
        present = []
        for p in plan["paths"]:
            q = shlex.quote(p)
            r = await m.run(f"test -e {q} && if [ -L {q} ]; then readlink -f {q}; fi", timeout=60)
            if r.exit_status == 0:
                present.append(p)
                real = (r.stdout or "").strip()
                if real.startswith("/") and real != "/" and real not in plan["paths"] and real not in present:
                    run.log(f"{p} is a link to {real}, so that is copied too")
                    present.append(real)
            else:
                run.log(f"{p} doesn't exist on {m.host.address} — skipped", warning=True)

        # 1. Database dumps, while every service is still running
        dumps = []
        if plan["dumps"]:
            os.makedirs(os.path.join(tmp_dir, "dumps"))
        for d in plan["dumps"]:
            target = os.path.join(tmp_dir, "dumps", d["name"])
            run.log(f"Dumping {d['name']} ({d['label']})…")
            try:
                status, stderr = await asyncio.wait_for(_stream_to_file(m, d["cmd"], target, run), TAR_TIMEOUT)
            except Exception as e:
                status, stderr = -1, str(e)
            size = os.path.getsize(target) if os.path.exists(target) else 0
            if status == 0 and size > 0:
                run.log(f"  {d['name']}: {size:,} bytes")
                dumps.append({"file": f"dumps/{d['name']}", "profile": d["label"], "restore_hint": d["restore_hint"]})
            else:
                if os.path.exists(target):
                    os.remove(target)
                run.log(f"Dump {d['name']} ({d['label']}) failed (exit {status}): {stderr.strip()[:300] or 'no output'}", warning=True)

        if not present and not dumps:
            raise SshBackupError("Nothing to back up: none of the paths exist and no dump succeeded")

        # 2. Before-commands (stop services…); after-commands always run once any of these started
        pre_started = bool(plan["pre"])
        await _run_commands(m, plan["pre"], "before-command", run, fatal=True)

        # 3. Files
        gnu = None
        if present:
            tar_v = await m.run("tar --version 2>&1 | head -1", as_root=False, timeout=30)
            gnu = "GNU tar" in (tar_v.stdout or "")
            flags = ["--ignore-failed-read", "--warning=no-file-changed"] if gnu else []
            parts = ["tar", "-czf", "-", *flags]
            parts += [f"--exclude={shlex.quote(x)}" for x in plan["excludes"]]
            parts += ["-C", "/"] + [shlex.quote(p.lstrip("/")) for p in present]
            run.log(f"Archiving {', '.join(present)}…")
            status, stderr = await asyncio.wait_for(
                _stream_to_file(m, " ".join(parts), os.path.join(tmp_dir, "files.tar.gz"), run), TAR_TIMEOUT)
            size = os.path.getsize(os.path.join(tmp_dir, "files.tar.gz"))
            noise = [l for l in stderr.strip().splitlines() if l and "Removing leading" not in l]
            if status == 0 or (status == 1 and size > 0):
                run.log(f"  Archive received: {size:,} bytes")
                if status == 1 or noise:
                    run.log("Some files changed or couldn't be read while archiving: " + "; ".join(noise[:5]), warning=True)
            else:
                raise SshBackupError(f"tar failed (exit {status}): {'; '.join(noise[:5]) or 'no output'}")

        # 4. After-commands right away — services shouldn't wait for system info or the upload
        if pre_started:
            pre_started = False
            await _run_commands(m, plan["post"], "after-command", run, fatal=False)

        info = []
        if job.system_info:
            sysdir = os.path.join(tmp_dir, "system")
            os.makedirs(sysdir)
            for fname, cmd in SYSTEM_INFO.items():
                try:
                    # Docker usually only answers root
                    r = await m.run(cmd, as_root=fname in ("docker.txt", "proxy.txt"), timeout=60)
                    if (r.stdout or "").strip():
                        with open(os.path.join(sysdir, fname), "w") as fh:
                            fh.write(r.stdout)
                        info.append(fname)
                except Exception:
                    pass
            run.log(f"Saved system info: {', '.join(info) or 'nothing readable'}")
        return {"present": present, "dumps": dumps, "gnu_tar": gnu, "system_info": info, "sudo": m.sudo_mode,
                "address": m.host.address, "host_name": m.host.name}
    finally:
        if pre_started:      # failed somewhere between the before- and after-commands
            await _run_commands(m, plan["post"], "after-command", run, fatal=False)
        m.conn.close()


def _restore_guide(job: SshBackup, facts: dict, plan: dict) -> str:
    """RESTORE.md: putting the files back by hand, for when BaumLab isn't there to do it."""
    paths = "\n".join(f"- `{p}`" for p in facts["present"]) or "- (none)"
    text = f"""# {job.name}

Backed up from {facts['host_name']} ({facts['address']}). BaumLab restores this from Backups → Machines →
Restore, onto the same machine or another one. By hand:

1. Install the same software on the new machine first. `system/` lists the old one's versions, packages,
   services and network settings.
2. Copy `files.tar.gz` over and unpack it as root. This overwrites existing files:

       tar -xzpf files.tar.gz -C /

"""
    step = 3
    for d in facts["dumps"]:
        text += f"{step}. `{d['file']}` is a database copy" + (f". To load it: {d['restore_hint']}" if d["restore_hint"] else "") + "\n"
        step += 1
    if plan["after_restore"]:
        text += f"{step}. Run:\n\n" + "\n".join("       " + line for c in plan["after_restore"] for line in c["display"].splitlines()) + "\n"
    return text + f"\nPaths in `files.tar.gz`:\n\n{paths}\n\nThese files can hold private keys and passwords. Delete the copy when you're done.\n"


def run_ssh_backup(backup_id: int):
    if not _claim(KIND, backup_id):
        print(f"SSH backup {backup_id} is already running — skipped")
        return
    run: Optional[_Run] = None
    work_dir = None
    name = None
    try:
        with Session(engine) as s:
            job = s.get(SshBackup, backup_id)
            if not job:
                return
            dest = s.get(BackupDestination, job.destination_id)
            s.expunge_all()
        name = job.name
        run = _Run(KIND, job.id, job.name, "backup")
        if not dest:
            raise RuntimeError("Destination no longer exists")
        passphrase = rc.passphrase() if job.encrypt else None
        if job.encrypt and not passphrase:
            raise RuntimeError("This backup is encrypted, but no recovery passphrase is set (Backups → Recovery kits)")
        plan = ssh_profiles.plan(job)
        if plan["profiles"]:
            run.log("Profiles: " + ", ".join(p["name"] for p in plan["profiles"]))
        safe = dk.safe_name(job.name)
        stamp = _stamp()
        work_dir = os.path.join(dk.BACKUP_TMP_DIR, f"{safe}_{stamp}_work")
        os.makedirs(work_dir, mode=0o700)        # the scratch folder is on the host, and these can be private keys
        tmp_dir = os.path.join(work_dir, f"{safe}_{stamp}")
        os.makedirs(tmp_dir)
        run.log(f"Backing up {job.name} to {dest.name} ({dest.type})")

        facts = asyncio.run(_backup(job, plan, tmp_dir, run))

        with open(os.path.join(tmp_dir, "manifest.json"), "w") as fh:
            json.dump({"version": 2, "kind": KIND, "name": job.name, "backed_up_at": datetime.utcnow().isoformat(),
                       "host": {"name": facts["host_name"], "address": facts["address"]},
                       "profiles": plan["profiles"],          # variable values, secrets shown as <name>
                       "paths": facts["present"], "excludes": plan["excludes"],
                       "files": "files.tar.gz (paths relative to /)" if facts["present"] else None,
                       "dumps": facts["dumps"],
                       "before_commands": [c["display"] for c in plan["pre"]],
                       "after_commands": [c["display"] for c in plan["post"]],
                       "after_restore": [c["display"] for c in plan["after_restore"]],
                       "system_info": facts["system_info"]}, fh, indent=2)

        with open(os.path.join(tmp_dir, "RESTORE.md"), "w") as fh:
            fh.write(_restore_guide(job, facts, plan))

        archive = os.path.join(work_dir, f"{safe}_{stamp}.tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(tmp_dir, arcname=os.path.basename(tmp_dir))
        inner = os.path.join(tmp_dir, "files.tar.gz")
        why = tar_problem(archive) or (tar_problem(inner) if os.path.exists(inner) else None)
        if why:
            raise RuntimeError(f"The archive is damaged: {why}")
        shutil.rmtree(tmp_dir)
        if passphrase:
            sealed = archive + ".enc"
            rc.seal_file(archive, sealed, passphrase)
            rc.unseal_file(sealed, os.devnull, passphrase)     # prove it opens before relying on it
            os.remove(archive)
            archive = sealed
            run.log("Encrypted with the recovery passphrase, and opened again to check")
        size = os.path.getsize(archive)
        run.log(f"Uploading {size:,} bytes…")
        _verified_upload(run, dest, archive, "")
        if passphrase:
            opener = os.path.join(work_dir, rc.OPEN_KIT_NAME)
            with open(opener, "w") as fh:
                fh.write(rc.OPEN_KIT_SCRIPT)
            ok, msg = st.upload(dest, opener)
            if not ok:
                run.log(f"Couldn't store {rc.OPEN_KIT_NAME} next to the backup: {msg}", warning=True)
        if job.retention_days > 0:
            err = st.apply_retention(dest, "", job.retention_days, [safe, job.name])
            run.log(f"Retention ({job.retention_days} days): " + ("applied" if not err else f"failed — {err}"), warning=bool(err))

        status = run.finish(size=size, archive=f"{st.remote_name(dest)}:{st.base_path(dest)}/{os.path.basename(archive)}")
        _record_result(SshBackup, backup_id, status)
        _alert_result(run, "machine", job.name, status)
    except Exception as e:
        if run:
            _record_result(SshBackup, backup_id, run.finish(error=str(e)))
            _alert_result(run, "machine", name or str(backup_id), "failed", str(e))
        print(f"SSH backup {backup_id} failed: {e}")
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _release(KIND, backup_id)


# ── Restore ────────────────────────────────────────────────────────────────────

def default_restore_dir() -> str:
    return f"/tmp/baumlab-restore-{_stamp()}"


async def _restore(job: SshBackup, plan: dict, root: str, manifest: dict, target: str, run_commands: bool, run: _Run,
                   host_id: int):
    """Put files.tar.gz back (into / or a folder) and copy the dumps to a private folder on the machine.

    Restoring over the originals with commands on: before-commands → unpack → after-commands →
    each profile's after-restore command (e.g. reload nginx). On a different machine there's nothing to stop yet,
    so only the after-restore commands run."""
    files = os.path.join(root, "files.tar.gz")
    dumps = [d for d in manifest.get("dumps") or [] if os.path.exists(os.path.join(root, d["file"]))]
    stamp = _stamp()
    m = await _open(host_id, f"restore:{job.name}", job.use_sudo)
    run.log(f"Connected to {m.host.username}@{m.host.address}")
    upload_dir = f"/tmp/.baumlab-restore-{stamp}"
    started = False
    try:
        async with m.conn.start_sftp_client() as sftp:
            await sftp.mkdir(upload_dir, asyncssh.SFTPAttrs(permissions=0o700))
            if os.path.exists(files):
                run.log(f"Copying the files to {m.host.address} ({os.path.getsize(files):,} bytes)…")
                await sftp.put(files, f"{upload_dir}/files.tar.gz")
            for d in dumps:
                await sftp.put(os.path.join(root, d["file"]), f"{upload_dir}/{os.path.basename(d['file'])}")

        if run_commands:
            started = bool(plan["pre"])
            await _run_commands(m, plan["pre"], "before-command", run, fatal=True)

        if os.path.exists(files):
            q = shlex.quote(target)
            run.log(f"Unpacking into {target}…")
            r = await m.run(f"mkdir -p {q} && tar -xzpf {shlex.quote(upload_dir + '/files.tar.gz')} -C {q}", timeout=TAR_TIMEOUT)
            if r.exit_status != 0:
                raise SshBackupError(f"tar failed (exit {r.exit_status}): {(r.stderr or '').strip()[:300]}")
            run.log("  Unpacked")

        if dumps:
            if target != "/":
                dump_dir = f"{target.rstrip('/')}/_baumlab_dumps"
            elif m.sudo_mode != "none" or m.host.username == "root":
                dump_dir = f"/root/baumlab-dumps-{stamp}"
            else:
                home = ((await m.conn.run("printf %s \"$HOME\"", check=False)).stdout or "/tmp").strip()
                dump_dir = f"{home}/baumlab-dumps-{stamp}"
            moves = " && ".join(f"mv {shlex.quote(upload_dir + '/' + os.path.basename(d['file']))} {shlex.quote(dump_dir)}/" for d in dumps)
            r = await m.run(f"mkdir -p -m 700 {shlex.quote(dump_dir)} && {moves}")
            if r.exit_status != 0:
                run.log(f"Couldn't place the dumps in {dump_dir}: {(r.stderr or '').strip()[:300]}", warning=True)
            else:
                run.log(f"Database dumps are in {dump_dir} (not loaded automatically):")
                for d in dumps:
                    hint = f" — to load it: {d['restore_hint']}" if d.get("restore_hint") else ""
                    run.log(f"  {os.path.basename(d['file'])} ({d.get('profile', '')}){hint}")

        if run_commands:
            started = False
            await _run_commands(m, plan["post"], "after-command", run, fatal=False)
            if target == "/":
                await _run_commands(m, plan["after_restore"], "after-restore command", run, fatal=False)
    finally:
        try:
            await m.conn.run(f"rm -rf {shlex.quote(upload_dir)}", check=False)
        except Exception:
            pass
        if started:          # failed after stopping things: start them again
            await _run_commands(m, plan["post"], "after-command", run, fatal=False)
        m.conn.close()


def run_ssh_restore(backup_id: int, filename: str, target: str, run_commands: bool,
                    host_id: Optional[int] = None, passphrase: Optional[str] = None):
    """target: "/" puts every file back where it came from; any other absolute folder is a side-by-side copy.
    host_id: another machine to restore onto. passphrase: only for an archive sealed with an older one."""
    if not _claim(KIND, backup_id):
        print(f"SSH backup {backup_id} is busy — restore skipped")
        return
    run: Optional[_Run] = None
    tmp_dir = None
    try:
        with Session(engine) as s:
            job = s.get(SshBackup, backup_id)
            if not job:
                return
            dest = s.get(BackupDestination, job.destination_id)
            s.expunge_all()
        run = _Run(KIND, job.id, job.name, "restore")
        if not dest:
            raise RuntimeError("Destination no longer exists")
        tmp_dir = os.path.join(dk.BACKUP_TMP_DIR, f"restore_{dk.safe_name(job.name)}_{_stamp()}")
        os.makedirs(tmp_dir, mode=0o700)
        local = os.path.join(tmp_dir, filename)
        run.log(f"Downloading {filename} from {dest.name}…")
        ok, msg = st.download(dest, filename, local)
        if not ok:
            raise RuntimeError(f"Download failed: {msg}")
        root = _open_kit(local, os.path.join(tmp_dir, "x"), passphrase or rc.passphrase() or "")
        try:
            with open(os.path.join(root, "manifest.json")) as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            raise RuntimeError("This archive has no readable manifest — is it a machine backup?")
        if not os.path.exists(os.path.join(root, "files.tar.gz")) and not manifest.get("dumps"):
            raise RuntimeError("This archive has neither files nor dumps to restore")
        n_dumps = len(manifest.get("dumps") or [])
        what = ", ".join(manifest.get("paths") or []) or "no files"
        run.log(f"Archive from {manifest.get('backed_up_at', '?')[:19]} — {what}" + (f" + {n_dumps} dump(s)" if n_dumps else ""))
        plan = ssh_profiles.plan(job) if run_commands else {"pre": [], "post": [], "after_restore": []}
        host_id = host_id or job.host_id
        if host_id != job.host_id:
            plan = {**plan, "pre": [], "post": []}
        asyncio.run(_restore(job, plan, root, manifest, target, run_commands, run, host_id))
        run.finish()
    except Exception as e:
        if run:
            run.finish(error=str(e))
        print(f"SSH restore {backup_id} failed: {e}")
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        _release(KIND, backup_id)
