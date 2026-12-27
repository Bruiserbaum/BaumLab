"""
Config read/write with Fernet encryption for sensitive fields.
The key is derived from SECRET_KEY (required at deployment).
"""
import base64
import hashlib
import os
import tempfile
import threading
from pathlib import Path

import yaml
from cryptography.fernet import Fernet

CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config/config.yaml")
_SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-production")

_ENC_PREFIX = "enc:"

# A restored copy started to try a recovery kit (restore.sh --paused): it holds the real credentials, so it
# must not run the real BaumLab's backups, retention, alerts and syncs a second time
PAUSED = os.getenv("BAUMLAB_PAUSED", "false").strip().lower() == "true"


def fernet_for(secret_key: str) -> Fernet:
    # Derive a 32-byte URL-safe base64 key from SECRET_KEY via SHA-256
    raw = hashlib.sha256(secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _fernet() -> Fernet:
    return fernet_for(_SECRET_KEY)


def encrypt(value: str) -> str:
    """Encrypt a string and return a prefixed ciphertext."""
    return _ENC_PREFIX + _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    """Decrypt a prefixed ciphertext; returns plaintext or original if unencrypted."""
    if isinstance(value, str) and value.startswith(_ENC_PREFIX):
        return _fernet().decrypt(value[len(_ENC_PREFIX):].encode()).decode()
    return value or ""


def read_config() -> dict:
    path = Path(CONFIG_PATH)
    if not path.exists():
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


_write_lock = threading.Lock()


def write_config(data: dict):
    """Write atomically (temp file + rename) so a crash or full disk mid-write can't leave a
    truncated config.yaml — it holds every integration's credentials. Owner-only permissions."""
    path = Path(CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.dump(data, default_flow_style=False, allow_unicode=True)
    with _write_lock:
        fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".yaml", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            try:
                os.replace(tmp, path)
            except OSError:
                # config.yaml bind-mounted as a single file can't be renamed over: write in place
                with open(path, "w") as f:
                    f.write(text)
                os.unlink(tmp)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def secure_existing_config():
    """Tighten permissions of a config.yaml written by an older version (was world-readable)."""
    try:
        if os.path.exists(CONFIG_PATH) and os.stat(CONFIG_PATH).st_mode & 0o077:
            os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass
