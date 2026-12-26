"""
Recovery passphrase encryption for recovery kits.

Kits are encrypted as a whole (seal_file), and the secrets inside them (environment variables,
container settings) once more on their own (seal), with a key derived from the user's recovery passphrase — not from BaumLab's SECRET_KEY / VAULT_KEY —
so a kit can be opened after BaumLab itself is gone: on a fresh BaumLab, or by hand with the
small standalone script written into every kit (DECRYPT_SCRIPT).
"""
import base64
import json
import os
import struct
from datetime import datetime
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .config_service import decrypt, encrypt, read_config, write_config

FORMAT = "baumlab-secrets-1"
ITERATIONS = 600_000
MIN_LENGTH = 12


def _key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))


def seal(data: dict, passphrase: str) -> str:
    """Encrypt a JSON-able dict → the text of a secrets.enc file."""
    salt = os.urandom(16)
    token = Fernet(_key(passphrase, salt, ITERATIONS)).encrypt(json.dumps(data, indent=2).encode())
    return json.dumps({"format": FORMAT, "kdf": "pbkdf2-sha256", "iterations": ITERATIONS,
                       "salt": base64.b64encode(salt).decode(), "token": token.decode()}, indent=2)


def unseal(text: str, passphrase: str) -> dict:
    blob = json.loads(text)
    if blob.get("format") != FORMAT:
        raise ValueError("Not a BaumLab recovery kit secrets file")
    try:
        key = _key(passphrase, base64.b64decode(blob["salt"]), int(blob["iterations"]))
        return json.loads(Fernet(key).decrypt(blob["token"].encode()))
    except InvalidToken:
        raise ValueError("Wrong recovery passphrase for this kit") from None


# ── Whole files (a packed recovery kit) ────────────────────────────────────────
# One JSON header line, then AES-256-GCM chunks. Every chunk's nonce holds its position and whether
# it is the last one, and the header is authenticated with each chunk, so a file that was cut short,
# reordered or altered fails to open instead of opening with damaged contents.

FILE_FORMAT = "baumlab-sealed-file-1"
CHUNK = 1 << 20
_TAG = 16


def _file_cipher(passphrase: str, header: dict) -> AESGCM:
    return AESGCM(base64.urlsafe_b64decode(_key(passphrase, base64.b64decode(header["salt"]), int(header["iterations"]))))


def _nonce(index: int, last: bool) -> bytes:
    return struct.pack(">QI", index, int(last))      # the key is unique to each file (random salt)


def seal_file(src: str, dst: str, passphrase: str):
    header = {"format": FILE_FORMAT, "kdf": "pbkdf2-sha256", "iterations": ITERATIONS,
              "salt": base64.b64encode(os.urandom(16)).decode(), "chunk": CHUNK}
    line = json.dumps(header).encode() + b"\n"
    cipher = _file_cipher(passphrase, header)
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(line)
        index, block = 0, fin.read(CHUNK)
        while True:
            following = fin.read(CHUNK)
            fout.write(cipher.encrypt(_nonce(index, not following), block, line))
            if not following:
                return
            index, block = index + 1, following


def unseal_file(src: str, dst: str, passphrase: str):
    with open(src, "rb") as fin:
        line = fin.readline(4096)
        try:
            header = json.loads(line)
            if header["format"] != FILE_FORMAT:
                raise ValueError
            size = int(header["chunk"]) + _TAG
            cipher = _file_cipher(passphrase, header)
        except (ValueError, KeyError, TypeError):
            raise ValueError("Not an encrypted BaumLab recovery kit") from None
        index, block = 0, fin.read(size)
        with open(dst, "wb") as fout:
            while True:
                following = fin.read(size)
                try:
                    fout.write(cipher.decrypt(_nonce(index, not following), block, line))
                except InvalidTag:
                    raise ValueError("Wrong recovery passphrase for this kit, or its file is damaged" if index == 0
                                     else "The encrypted kit is damaged or incomplete") from None
                if not following:
                    return
                index, block = index + 1, following


# ── The passphrase BaumLab encrypts new kits with ──────────────────────────────

def passphrase() -> Optional[str]:
    enc = read_config().get("backup", {}).get("recovery_passphrase")
    return decrypt(enc) if enc else None


def status() -> dict:
    cfg = read_config().get("backup", {})
    return {"set": bool(cfg.get("recovery_passphrase")), "set_at": cfg.get("recovery_passphrase_set_at")}


def set_passphrase(new: str):
    if len(new) < MIN_LENGTH:
        raise ValueError(f"Use at least {MIN_LENGTH} characters — a few random words works well")
    cfg = read_config()
    b = cfg.setdefault("backup", {})
    b["recovery_passphrase"] = encrypt(new)
    b["recovery_passphrase_set_at"] = datetime.utcnow().isoformat()
    write_config(cfg)


DECRYPT_SCRIPT = '''#!/usr/bin/env python3
"""
Decrypt a BaumLab recovery kit's secrets.enc without BaumLab.

    pip install cryptography
    python3 decrypt-secrets.py secrets.enc            # prints the secrets as JSON
    python3 decrypt-secrets.py secrets.enc --env      # also writes stack.env (KEY=value lines)

You'll be asked for the recovery passphrase that was set in BaumLab (Backups -> Recovery kits).
"""
import base64, getpass, json, sys
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

path = next((a for a in sys.argv[1:] if not a.startswith("--")), "secrets.enc")
blob = json.load(open(path))
kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                 salt=base64.b64decode(blob["salt"]), iterations=int(blob["iterations"]))
key = base64.urlsafe_b64encode(kdf.derive(getpass.getpass("Recovery passphrase: ").encode()))
secrets = json.loads(Fernet(key).decrypt(blob["token"].encode()))
print(json.dumps(secrets, indent=2))
if "--env" in sys.argv:
    with open("stack.env", "w") as fh:
        fh.writelines(f"{k}={v}\\n" for k, v in secrets.get("stack_env", {}).items())
    print("Wrote stack.env", file=sys.stderr)
'''


# Stored next to the kits, since a kit can't carry the script that opens it
OPEN_KIT_NAME = "open-kit.py"
OPEN_KIT_SCRIPT = '''#!/usr/bin/env python3
"""
Decrypt a BaumLab recovery kit (kit_*.tar.gz.enc) without BaumLab.

    pip install cryptography
    python3 open-kit.py kit_name_date.tar.gz.enc      # writes kit_name_date.tar.gz
    tar xzf kit_name_date.tar.gz                      # then follow RESTORE.md inside

You'll be asked for the recovery passphrase that was set in BaumLab (Backups -> Recovery kits).
The decrypted kit holds passwords and keys: delete it when you're done.
"""
import base64, getpass, json, os, struct, sys
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

if len(sys.argv) != 2 or not sys.argv[1].endswith(".enc"):
    sys.exit(__doc__)
src = sys.argv[1]
dst = src[:-len(".enc")]
with open(src, "rb") as fin:
    line = fin.readline(4096)
    head = json.loads(line)
    if head.get("format") != "baumlab-sealed-file-1":
        sys.exit("Not an encrypted BaumLab recovery kit")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                     salt=base64.b64decode(head["salt"]), iterations=int(head["iterations"]))
    cipher = AESGCM(kdf.derive(getpass.getpass("Recovery passphrase: ").encode()))
    size = int(head["chunk"]) + 16
    index, block = 0, fin.read(size)
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                following = fin.read(size)
                out.write(cipher.decrypt(struct.pack(">QI", index, 0 if following else 1), block, line))
                if not following:
                    break
                index, block = index + 1, following
    except InvalidTag:
        os.remove(dst)
        sys.exit("Wrong passphrase, or the file is damaged or incomplete")
print("Wrote " + dst)
'''
