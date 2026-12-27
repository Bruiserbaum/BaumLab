"""
File explorer for the Terminal's SSH hosts: list folders, download a file, upload into a folder.

Everything goes over SFTP on a normal SSH connection (services/ssh.py), so it can see exactly what
that login can see: no sudo, and nothing here deletes, renames or edits files. Paths are handled as
bytes because Linux file names needn't be valid UTF-8.

Browsing keeps one connection per open page (closed when the page goes, or after IDLE_TIMEOUT).
A download gets a connection of its own, so leaving the page doesn't cut it off.
"""
import asyncio
import posixpath
import secrets
import stat
import time
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import AsyncIterator, Optional

import asyncssh

from . import log_collector, ssh

IDLE_TIMEOUT = 10 * 60
TICKET_TTL = 60            # seconds between "download" being pressed and the browser fetching it
MAX_ENTRIES = 5000         # rows sent for one folder
MAX_SESSIONS = 30          # open file explorers; the longest idle one makes room for a new one
MAX_UPLOAD = 2 * 1024 ** 3  # nginx.conf has the same limit
CHUNK = 1024 * 1024
STEP_TIMEOUT = 60          # one read / write / lookup on the remote machine
TEMP_PREFIX = b".baumlab-upload-"


class FileError(Exception):
    """A problem to show the user. `status` is the HTTP status it answers with."""
    def __init__(self, message: str, status: int = 400, kind: Optional[str] = None):
        super().__init__(message)
        self.status, self.kind = status, kind


@dataclass
class FileSession:
    id: str
    actor: str
    host_id: int
    host_name: str
    conn: asyncssh.SSHClientConnection
    sftp: asyncssh.SFTPClient
    busy: int = 0
    last_used: float = field(default_factory=time.monotonic)


@dataclass
class Download:
    name: str
    size: Optional[int]     # None: the machine can't say (/proc files report 0)
    conn: asyncssh.SSHClientConnection
    chunks: Optional[AsyncIterator[bytes]] = None
    reading: Optional[asyncio.Future] = None

    async def close(self):
        """Disconnect. A read cut off by a cancelled download finishes first: asyncssh splits it into
        many requests, and each would log a traceback if the connection vanished under it."""
        try:
            if self.reading and not self.reading.done():
                await asyncio.wait([self.reading], timeout=10)
            if self.reading and self.reading.done() and not self.reading.cancelled():
                self.reading.exception()     # seen, nobody is left to tell
        finally:
            self.conn.close()


_sessions: dict[str, FileSession] = {}
_tickets: dict[str, tuple[str, int, bytes, float]] = {}   # token → (username, host_id, path, expires)
_reaper: Optional[asyncio.Task] = None


# ── Names, paths and messages ──────────────────────────────────────────────────

def show(raw: bytes) -> str:
    """A path as text for messages and the log: one line, whatever the name contains."""
    text = raw.decode("utf-8", "replace")
    return "".join("\ufffd" if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in text)


def _text(raw: bytes) -> Optional[str]:
    """A path as text the browser can send back, or None when it isn't UTF-8."""
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return None


def _path(path: str) -> bytes:
    if not path.startswith("/") or "\0" in path:
        raise FileError("Enter a full path, starting with /")
    try:
        return path.encode()
    except UnicodeEncodeError:
        raise FileError("That path isn't valid text")


def _name(name: str) -> bytes:
    """A file name to create. One path component only, so an upload can't leave its folder."""
    try:
        raw = name.encode()
    except UnicodeEncodeError:
        raise FileError("That file name isn't valid text")
    if name in ("", ".", "..") or "/" in name or len(raw) > 255 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise FileError(f"'{show(raw)}' can't be used as a file name")
    return raw


@asynccontextmanager
async def _remote(what: str):
    """Turn SFTP and connection errors into FileErrors."""
    try:
        yield
    except (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath):
        raise FileError(f"{what} doesn't exist (any more)", 404)
    except asyncssh.SFTPPermissionDenied:
        raise FileError(f"This login isn't allowed to access {what}", 403)
    except (asyncssh.SFTPConnectionLost, asyncssh.SFTPNoConnection, asyncssh.ConnectionLost):
        raise FileError("The connection to the machine was lost", 410, "session")
    except asyncssh.SFTPError as e:
        # SFTP v3 has one code for a full disk, a read-only file system and most other things
        raise FileError(f"The machine refused this for {what}: {e.reason or 'no reason given'} "
                        f"(a full disk or a read-only file system looks like this too)", 502)
    except asyncio.TimeoutError:
        raise FileError("The machine stopped answering", 504)
    except (OSError, asyncssh.Error) as e:
        raise FileError(f"SSH problem: {e}", 502)


def _step(awaitable):
    return asyncio.wait_for(awaitable, STEP_TIMEOUT)


def _log(actor: str, text: str, client_ip: str, severity: int = 5):
    log_collector.security("files", f"{actor}: {text}" + (f" (from {client_ip})" if client_ip else ""), client_ip, severity)


# ── Connections ────────────────────────────────────────────────────────────────

async def _connect(host_id: int, actor: str):
    conn, host = await ssh.connect(host_id, actor)
    try:
        sftp = await _step(conn.start_sftp_client(path_encoding=None))
    except asyncio.TimeoutError:
        conn.close()
        raise FileError("The machine stopped answering", 504)
    except (OSError, asyncssh.Error):
        conn.close()
        raise FileError(f"{host.name} accepted the login but doesn't offer SFTP, which the file explorer needs. "
                        f"Turn SFTP on in its SSH server settings.", 502)
    except BaseException:
        conn.close()
        raise
    return conn, sftp, host


async def open_session(host_id: int, actor: str, client_ip: str) -> tuple[FileSession, str]:
    """Connect; returns the session and the login's home folder. Also raises ssh.SshError."""
    global _reaper
    conn, sftp, host = await _connect(host_id, actor)
    try:
        async with _remote("the home folder"):
            home = await _step(sftp.realpath(b"."))
    except BaseException:
        conn.close()
        raise
    idle = sorted((s for s in _sessions.values() if not s.busy), key=lambda s: s.last_used)
    for old in idle[:max(0, len(_sessions) + 1 - MAX_SESSIONS)]:
        close(old)
    fs = FileSession(id=secrets.token_urlsafe(18), actor=actor, host_id=host_id, host_name=host.name, conn=conn, sftp=sftp)
    _sessions[fs.id] = fs
    if _reaper is None or _reaper.done():
        _reaper = asyncio.create_task(_reap())
    _log(actor, f"opened files on {host.name}", client_ip)
    return fs, _text(home) or "/"


def get(session_id: str, actor: str) -> FileSession:
    fs = _sessions.get(session_id)
    if not fs or fs.actor != actor:
        raise FileError("This connection was closed. Open the machine again.", 410, "session")
    if fs.conn.is_closed():
        close(fs)
        raise FileError("The connection to the machine was lost", 410, "session")
    return fs


def close(fs: FileSession):
    _sessions.pop(fs.id, None)
    fs.conn.close()


@asynccontextmanager
async def _using(fs: FileSession):
    fs.busy += 1
    try:
        yield fs.sftp
    finally:
        fs.busy -= 1
        fs.last_used = time.monotonic()


async def _reap():
    while _sessions:
        await asyncio.sleep(30)
        now = time.monotonic()
        for fs in list(_sessions.values()):
            if fs.conn.is_closed() or (not fs.busy and now - fs.last_used > IDLE_TIMEOUT):
                close(fs)


# ── Browsing ───────────────────────────────────────────────────────────────────

def _kind(mode: Optional[int]) -> str:
    mode = mode or 0
    return "dir" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "link" if stat.S_ISLNK(mode) else "other"


async def list_folder(fs: FileSession, path: str) -> dict:
    asked = _path(path)
    async with _using(fs) as sftp, _remote(show(asked)):
        folder = await _step(sftp.realpath(asked))
        if _kind((await _step(sftp.stat(folder))).permissions) != "dir":
            raise FileError(f"{show(folder)} is not a folder")

        async def read():
            found = []
            entries = sftp.scandir(folder)
            try:
                async for e in entries:
                    if e.filename in (b".", b".."):
                        continue
                    if len(found) >= MAX_ENTRIES:
                        return found, True
                    found.append(e)
            finally:
                await entries.aclose()
            return found, False

        entries, truncated = await _step(read())

        # A link is shown as what it points to. Asked for a few at a time; a broken one stays a link.
        limit = asyncio.Semaphore(32)

        async def follow(e):
            async with limit:
                try:
                    return e.filename, await sftp.stat(posixpath.join(folder, e.filename))
                except asyncssh.SFTPError:
                    return e.filename, None

        links = [e for e in entries if _kind(e.attrs.permissions) == "link"]
        targets = dict(await _step(asyncio.gather(*(follow(e) for e in links))))

    rows = []
    for e in entries:
        is_link = e.filename in targets
        attrs = targets.get(e.filename) or e.attrs
        kind = _kind(attrs.permissions)
        name = _text(e.filename)
        rows.append({
            # A name that isn't UTF-8 can be shown but not asked for again
            "name": show(e.filename) if name is None else name, "usable": name is not None,
            "kind": kind, "link": is_link,
            "size": attrs.size if kind == "file" else None,
            "modified": _when(attrs.mtime),
            "mode": stat.filemode(attrs.permissions) if attrs.permissions is not None else "",
        })
    shown = _text(folder)
    if shown is None:
        raise FileError("This folder's name isn't plain text, so BaumLab can't open it")
    return {"path": shown, "entries": rows, "truncated": truncated}


def _when(mtime: Optional[int]) -> Optional[str]:
    try:
        return datetime.utcfromtimestamp(mtime).isoformat() + "Z" if mtime is not None else None
    except (OverflowError, ValueError, OSError):
        return None


# ── Download ───────────────────────────────────────────────────────────────────

async def _open_file(sftp, path: bytes):
    """Open a regular file for reading. The check comes first: opening a pipe or a device could hang."""
    attrs = await _step(sftp.stat(path))
    if _kind(attrs.permissions) != "file":
        raise FileError(f"{show(path)} is not a regular file")
    return await _step(sftp.open(path, "rb")), attrs


async def prepare_download(fs: FileSession, path: str) -> dict:
    """Check the file can be read, and return a single-use ticket the browser can fetch it with
    (a plain link can't carry the Authorization header, and holding a big file in the page to
    save it from there would run the browser out of memory)."""
    raw = _path(path)
    async with _using(fs) as sftp, _remote(show(raw)):
        handle, attrs = await _open_file(sftp, raw)
        await _step(handle.close())
    now = time.time()
    for t, entry in list(_tickets.items()):
        if entry[3] < now:
            _tickets.pop(t, None)
    token = secrets.token_urlsafe(32)
    _tickets[token] = (fs.actor, fs.host_id, raw, now + TICKET_TTL)
    return {"ticket": token, "size": attrs.size}


async def start_download(token: str, client_ip: str) -> Download:
    entry = _tickets.pop(token, None)
    if not entry or entry[3] < time.time():
        raise FileError("This download link has expired. Start the download again.", 410)
    actor, host_id, path, _ = entry
    conn, sftp, host = await _connect(host_id, actor)
    try:
        async with _remote(show(path)):
            handle, attrs = await _open_file(sftp, path)
    except BaseException:
        conn.close()
        raise
    _log(actor, f"downloaded {show(path)} from {host.name}", client_ip)
    size = attrs.size or None
    download = Download(name=show(posixpath.basename(path)), size=size, conn=conn)

    async def chunks():
        sent = 0
        # Never more than the size announced: a log file may grow while it is being read
        while size is None or sent < size:
            # Without a size, small one-at-a-time reads: /proc files are produced as they're read
            download.reading = asyncio.ensure_future(handle.read(32768 if size is None else min(CHUNK, size - sent)))
            data = await _step(asyncio.shield(download.reading))
            if not data:
                break
            sent += len(data)
            yield data
        if size is not None and sent < size:
            raise FileError(f"{show(path)} shrank while it was being downloaded")   # aborts the response

    download.chunks = chunks()
    return download


# ── Upload ─────────────────────────────────────────────────────────────────────

async def _existing(sftp, folder: bytes, name: bytes) -> Optional[asyncssh.SFTPAttrs]:
    """What already has this name. Raises when it's something an upload must not replace."""
    target = posixpath.join(folder, name)
    try:
        attrs = await _step(sftp.lstat(target))
    except (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath):
        return None
    kind = _kind(attrs.permissions)
    if kind == "link":
        raise FileError(f"{show(target)} is a link. Open the folder it points to and upload there.", 409)
    if kind != "file":
        raise FileError(f"{show(target)} already exists and is not a file", 409)
    return attrs


async def _create_temp(sftp, folder: bytes, private: bool):
    path = posixpath.join(folder, TEMP_PREFIX + secrets.token_hex(8).encode())
    attrs = asyncssh.SFTPAttrs(permissions=0o600) if private else asyncssh.SFTPAttrs()
    return path, await _step(sftp.open(path, "xb", attrs))


async def check_upload(fs: FileSession, folder: str, names: list[str]) -> dict:
    """Before any data is sent: which names already exist, and whether the folder can be written to
    (by creating an empty file and removing it, the only way to be sure)."""
    raw = _path(folder)
    wanted = [(n, _name(n)) for n in names]
    async with _using(fs) as sftp, _remote(show(raw)):
        exists = [n for n, b in wanted if await _existing(sftp, raw, b)]
        path, handle = await _create_temp(sftp, raw, True)
        try:
            await _step(handle.close())
        finally:
            await _step(sftp.remove(path))
    return {"exists": exists}


async def upload(fs: FileSession, folder: str, name: str, replace: bool, body: AsyncIterator[bytes],
                 expected: Optional[int], client_ip: str) -> dict:
    """Write to a temporary file next to the target and rename it once it is complete, so an
    interrupted upload never leaves half a file under the real name."""
    raw, target_name = _path(folder), _name(name)
    target = posixpath.join(raw, target_name)
    if expected is not None and expected > MAX_UPLOAD:
        raise FileError(f"Uploads are limited to {MAX_UPLOAD // 1024 ** 3} GB per file", 413)
    note = None
    async with _using(fs) as sftp, _remote(show(target)):
        old = await _existing(sftp, raw, target_name)
        if old and not replace:
            raise FileError(f"{show(target)} already exists", 409, "exists")
        # Replacing a file nobody else may read: its new content mustn't be readable meanwhile
        temp, handle = await _create_temp(sftp, raw, bool(old))
        try:
            size, buffer = 0, bytearray()
            async for part in body:
                buffer += part
                size += len(part)
                if size > MAX_UPLOAD:
                    raise FileError(f"Uploads are limited to {MAX_UPLOAD // 1024 ** 3} GB per file", 413)
                if len(buffer) >= CHUNK:
                    await _step(handle.write(bytes(buffer)))
                    buffer.clear()
            if buffer:
                await _step(handle.write(bytes(buffer)))
            await _step(handle.close())
            written = (await _step(sftp.stat(temp))).size
            if written != size or (expected is not None and expected != size):
                raise FileError(f"The upload of {show(target_name)} was cut short", 502)
            if old:
                note = await _keep_owner_and_mode(sftp, temp, old)
                try:
                    await _step(sftp.posix_rename(temp, target))
                except asyncssh.SFTPOpUnsupported:
                    raise FileError("This machine's SFTP server can't replace files. "
                                    "Upload it under another name.", 502)
            else:
                try:
                    await _step(sftp.rename(temp, target))   # refuses to overwrite
                except asyncssh.SFTPFailure:
                    if await _existing(sftp, raw, target_name):
                        raise FileError(f"{show(target)} already exists", 409, "exists")
                    raise
        except BaseException:
            # Shielded: the clean-up has to finish even when the browser went away
            await asyncio.shield(_discard(sftp, handle, temp))
            raise
    _log(fs.actor, f"{'replaced' if old else 'uploaded'} {show(target)} on {fs.host_name} ({size} bytes)", client_ip)
    return {"name": name, "size": size, "replaced": bool(old), "note": note}


async def _keep_owner_and_mode(sftp, temp: bytes, old: asyncssh.SFTPAttrs) -> Optional[str]:
    note = None
    new = await _step(sftp.stat(temp))
    if None not in (old.uid, old.gid) and (old.uid, old.gid) != (new.uid, new.gid):
        try:
            await _step(sftp.chown(temp, old.uid, old.gid))
        except asyncssh.SFTPError:
            note = "The file now belongs to this login: it isn't allowed to keep the previous owner."
    # Without setuid / setgid, which Linux also drops when a file's content changes
    await _step(sftp.chmod(temp, stat.S_IMODE(old.permissions) & 0o777))
    return note


async def _discard(sftp, handle, path: bytes):
    for action in (handle.close, lambda: sftp.remove(path)):
        try:
            await asyncio.wait_for(action(), 10)
        except Exception:      # connection gone: the leftover keeps its telling name
            pass
