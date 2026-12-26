"""AES-256-GCM Encrypted Backup & Windows DPAPI Key Protection Helpers."""

from __future__ import annotations

import base64
import ctypes
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

_MAGIC_HEADER = b"SARAENC1"
_PBKDF2_ITERS = 200_000


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi_protect(secret_text: str) -> str:
    """Protect a secret using Windows DPAPI (falls back to base64 tag on non-Windows)."""
    raw = secret_text.encode("utf-8")
    if sys.platform != "win32":
        return "b64:" + base64.b64encode(raw).decode("ascii")
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        in_blob = _DATA_BLOB(len(raw), in_buf)
        out_blob = _DATA_BLOB()
        if crypt32.CryptProtectData(ctypes.byref(in_blob), "SARA_VAULT", None, None, None, 0, ctypes.byref(out_blob)):
            try:
                out_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                return "dpapi:" + base64.b64encode(out_bytes).decode("ascii")
            finally:
                kernel32.LocalFree(out_blob.pbData)
    except Exception:
        pass
    return "b64:" + base64.b64encode(raw).decode("ascii")


def dpapi_unprotect(stored: str) -> str:
    """Recover a DPAPI-protected secret."""
    if not stored:
        return ""
    if stored.startswith("b64:"):
        return base64.b64decode(stored[4:].encode("ascii")).decode("utf-8")
    if stored.startswith("dpapi:") and sys.platform == "win32":
        raw = base64.b64decode(stored[6:].encode("ascii"))
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        in_blob = _DATA_BLOB(len(raw), in_buf)
        out_blob = _DATA_BLOB()
        if crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            try:
                return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
            finally:
                kernel32.LocalFree(out_blob.pbData)
    return stored


def ensure_vault_passphrase(db: Any) -> str:
    """Retrieve or generate a persistent DPAPI-protected vault passphrase for automatic encryption."""
    s = db.get_settings_map()
    stored = (s.get("vault_dpapi_passphrase") or "").strip()
    if stored:
        try:
            plain = dpapi_unprotect(stored)
            if plain:
                return plain
        except Exception:
            pass
    fresh = secrets.token_urlsafe(32)
    db.set_setting("vault_dpapi_passphrase", dpapi_protect(fresh))
    return fresh


def _derive_aes_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=_PBKDF2_ITERS)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_bytes(plaintext: bytes, passphrase: str) -> bytes:
    """Encrypt raw bytes using PBKDF2-HMAC-SHA256 + AES-256-GCM."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_aes_key(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, plaintext, _MAGIC_HEADER)
    return _MAGIC_HEADER + salt + nonce + ct


def decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    """Decrypt a SARAENC1 payload using AES-256-GCM."""
    if not blob.startswith(_MAGIC_HEADER) or len(blob) < len(_MAGIC_HEADER) + 28 + 16:
        raise ValueError("Invalid encrypted SARA backup format.")
    offset = len(_MAGIC_HEADER)
    salt = blob[offset : offset + 16]
    nonce = blob[offset + 16 : offset + 28]
    ct = blob[offset + 28 :]
    key = _derive_aes_key(passphrase, salt)
    return AESGCM(key).decrypt(nonce, ct, _MAGIC_HEADER)


def encrypt_file(src_path: Path, dst_path: Path, passphrase: str) -> Path:
    data = src_path.read_bytes()
    dst_path.write_bytes(encrypt_bytes(data, passphrase))
    return dst_path


def decrypt_file(src_path: Path, dst_path: Path, passphrase: str) -> Path:
    plain = decrypt_bytes(src_path.read_bytes(), passphrase)
    dst_path.write_bytes(plain)
    return dst_path
