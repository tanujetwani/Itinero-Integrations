"""Symmetric encryption for persisted OAuth tokens using Fernet (AES-128-CBC + HMAC-SHA256)."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class TokenCipher:
    """Encrypts and decrypts OAuth access/refresh tokens at rest."""

    def __init__(self, secret_key: str):
        if not secret_key:
            raise ValueError("APP_SECRET_KEY must not be empty.")
        # Accept either a valid Fernet key or derive a deterministic 32-byte key via SHA-256
        try:
            raw = base64.urlsafe_b64decode(secret_key.encode("utf-8"))
            if len(raw) == 32:
                self._fernet = Fernet(secret_key.encode("utf-8"))
            else:
                raise ValueError("Not a raw 32-byte Fernet key")
        except Exception:
            digest = hashlib.sha256(secret_key.encode("utf-8")).digest()
            self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, plaintext: str | None) -> str | None:
        if not plaintext:
            return None
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str | None) -> str | None:
        if not ciphertext:
            return None
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Failed to decrypt token: invalid secret key or corrupted data.") from exc
