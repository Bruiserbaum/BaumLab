#!/usr/bin/env python3
"""
Decrypt a BaumLab recovery kit (*.tar.gz.enc) without BaumLab.

    pip install cryptography
    python3 open-kit.py kit_name_date.tar.gz.enc      # writes kit_name_date.tar.gz
    tar xzf kit_name_date.tar.gz                      # then follow RESTORE.md inside

You'll be asked for the recovery passphrase that was set in BaumLab (Backups -> Recovery kits).
Without a terminal (restore.sh runs this in a container) it's read from the first line of input.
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
passphrase = getpass.getpass("Recovery passphrase: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
dst = src[:-len(".enc")]
with open(src, "rb") as fin:
    line = fin.readline(4096)
    head = json.loads(line)
    if head.get("format") != "baumlab-sealed-file-1":
        sys.exit("Not an encrypted BaumLab recovery kit")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                     salt=base64.b64decode(head["salt"]), iterations=int(head["iterations"]))
    cipher = AESGCM(kdf.derive(passphrase.encode()))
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
