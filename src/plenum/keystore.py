"""The master key and the encryption of stored secrets (decisions 2026-11-09).

Envelope encryption, as Grafana and Airflow do it: every secret has its own
random 256-bit data key (DEK); the secret is encrypted with the DEK, and the
DEK with the master key (KEK). AES-GCM throughout, from `cryptography`, so
a ciphertext that was altered or moved to another row fails to decrypt
rather than decrypting to garbage. Rotating the master key re-wraps the
DEKs and never touches the secrets.

The master key never goes in the database. Plenum looks for it, in order:

1. `$CREDENTIALS_DIRECTORY/plenum-master-key` — systemd's credential
   directory, when the unit loads the key with `LoadCredentialEncrypted=`
   (sealed to the host with `systemd-creds`, using the TPM if there is one).
2. `PLENUM_MASTER_KEY_FILE`.
3. `~/.plenum/master.key` for the user running Plenum.

The file is one line, `plenum-kek-v1:<kid>:<base64 key>`, mode 0600. It is
created once by `plenum secrets init` — never silently on first use, since
a new key generated because the path was wrong would make every stored
secret unreadable.
"""

from __future__ import annotations

import base64
import os
import secrets as _random
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_FILE_VAR = "PLENUM_MASTER_KEY_FILE"
SYSTEMD_CREDENTIAL = "plenum-master-key"
PREFIX = "plenum-kek-v1"
_NONCE = 12
_CHECK = b"plenum master key check"


class MasterKeyError(RuntimeError):
    """The master key is missing, unreadable or not the one the store uses."""


@dataclass(frozen=True)
class MasterKey:
    kid: str
    key: bytes
    path: Path

    def __repr__(self) -> str:  # never print the key
        return f"MasterKey(kid={self.kid!r}, path={str(self.path)!r})"


def default_path() -> Path:
    return Path(os.environ.get(KEY_FILE_VAR) or Path.home() / ".plenum" / "master.key")


def key_path() -> tuple[Path, bool]:
    """Where the key is read from, and whether that is systemd's sealed copy."""
    creds = os.environ.get("CREDENTIALS_DIRECTORY")
    if creds:
        p = Path(creds) / SYSTEMD_CREDENTIAL
        if p.is_file():
            return p, True
    return default_path(), False


def _encode(kid: str, key: bytes) -> str:
    return f"{PREFIX}:{kid}:{base64.b64encode(key).decode()}\n"


def _decode(text: str, path: Path) -> MasterKey:
    parts = text.strip().split(":")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise MasterKeyError(f"{path} is not a Plenum master key file")
    try:
        key = base64.b64decode(parts[2], validate=True)
    except ValueError as exc:
        raise MasterKeyError(f"{path}: the key is not valid base64") from exc
    if len(key) != 32:
        raise MasterKeyError(f"{path}: the key must be 32 bytes")
    return MasterKey(kid=parts[1], key=key, path=path)


def load(path: Path | None = None) -> MasterKey:
    if path is None:
        path, sealed = key_path()
    else:
        sealed = False
    if not path.is_file():
        raise MasterKeyError(
            f"no master key at {path}. Run `plenum secrets init` as the Plenum user "
            "(once per install), or set PLENUM_MASTER_KEY_FILE."
        )
    if not sealed:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise MasterKeyError(f"{path} is readable by others (mode {mode:o}); chmod 600 it")
    return _decode(path.read_text(encoding="ascii"), path)


def new_key() -> tuple[str, bytes]:
    return _random.token_hex(4), AESGCM.generate_key(bit_length=256)


def write_key_file(path: Path, kid: str, key: bytes, *, overwrite: bool = False) -> None:
    """Write atomically with mode 0600 from the start (never briefly world-readable)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists() and not overwrite:
        raise MasterKeyError(f"{path} already exists; refusing to replace a master key")
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(_encode(kid, key))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    os.chmod(path, 0o600)


# --- AES-GCM ------------------------------------------------------------------


def _seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = _random.token_bytes(_NONCE)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _open(key: bytes, blob: bytes, aad: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag

    try:
        return AESGCM(key).decrypt(blob[:_NONCE], blob[_NONCE:], aad)
    except InvalidTag as exc:
        raise MasterKeyError(
            "decryption failed: wrong master key, or the stored value was altered"
        ) from exc


def check_blob(mk: MasterKey) -> bytes:
    return _seal(mk.key, _CHECK, mk.kid.encode())


def verify(mk: MasterKey, kid: str, blob: bytes) -> None:
    if mk.kid != kid:
        raise MasterKeyError(
            f"the master key at {mk.path} is {mk.kid!r}, but the store was encrypted with "
            f"{kid!r}. Point PLENUM_MASTER_KEY_FILE at the right key (check your key backup)."
        )
    if _open(mk.key, blob, kid.encode()) != _CHECK:
        raise MasterKeyError("master key check failed")


def _dek_aad(credential_id: str, kid: str) -> bytes:
    return f"plenum-dek:{credential_id}:{kid}".encode()


def _secret_aad(credential_id: str) -> bytes:
    return f"plenum-secret:{credential_id}".encode()


def encrypt_secret(mk: MasterKey, credential_id: str, secret: str) -> tuple[bytes, bytes]:
    """-> (wrapped DEK, secret ciphertext). Both are bound to the credential id."""
    dek = AESGCM.generate_key(bit_length=256)
    ct = _seal(dek, secret.encode("utf-8"), _secret_aad(credential_id))
    return _seal(mk.key, dek, _dek_aad(credential_id, mk.kid)), ct


def decrypt_secret(
    mk: MasterKey, credential_id: str, kid: str, dek_wrapped: bytes, ct: bytes
) -> str:
    if kid != mk.kid:
        raise MasterKeyError(
            f"credential wrapped with master key {kid!r}; loaded key is {mk.kid!r}"
        )
    dek = _open(mk.key, dek_wrapped, _dek_aad(credential_id, kid))
    return _open(dek, ct, _secret_aad(credential_id)).decode("utf-8")


def rewrap(old: MasterKey, new: MasterKey, credential_id: str, dek_wrapped: bytes) -> bytes:
    dek = _open(old.key, dek_wrapped, _dek_aad(credential_id, old.kid))
    return _seal(new.key, dek, _dek_aad(credential_id, new.kid))
