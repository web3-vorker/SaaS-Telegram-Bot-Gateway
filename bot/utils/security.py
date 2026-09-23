# Хеширование паролей
import bcrypt
import hashlib
import os
from cryptography.fernet import Fernet, InvalidToken

def _cipher() -> Fernet:
    key = os.getenv("GATEWAY_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("GATEWAY_ENCRYPTION_KEY is required")
    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "GATEWAY_ENCRYPTION_KEY must be a valid Fernet key; "
            "generate one with Fernet.generate_key()"
        ) from exc


def encrypt_secret(value: str) -> str:
    return _cipher().encrypt(value.encode("utf-8")).decode("utf-8")


def fingerprint_secret(value: str) -> str:
    key = os.getenv("GATEWAY_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("GATEWAY_ENCRYPTION_KEY is required")
    return hashlib.sha256(key.encode("utf-8") + b":" + value.encode("utf-8")).hexdigest()


def decrypt_secret(value: str) -> str:
    try:
        return _cipher().decrypt(value.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt Gateway secret") from exc
