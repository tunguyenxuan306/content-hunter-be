import json
from typing import Any
from cryptography.fernet import Fernet, InvalidToken
from ..core.config import settings


class TokenVaultError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = settings.credential_encryption_key
    if not key:
        raise TokenVaultError("Credential encryption is not configured")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise TokenVaultError("Credential encryption key must be a valid Fernet key") from exc


def encrypt_credentials(credentials: dict[str, Any]) -> str:
    data = json.dumps(credentials, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return _fernet().encrypt(data).decode("ascii")


def decrypt_credentials(ciphertext: str) -> dict[str, Any]:
    try:
        plaintext = _fernet().decrypt(ciphertext.encode("ascii"))
        decoded = json.loads(plaintext)
    except (InvalidToken, UnicodeEncodeError, json.JSONDecodeError) as exc:
        raise TokenVaultError("Stored credentials cannot be decrypted") from exc
    if not isinstance(decoded, dict):
        raise TokenVaultError("Stored credentials have an invalid format")
    return decoded
