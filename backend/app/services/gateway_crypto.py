"""Authenticated encryption for gateway credentials at rest."""

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


class GatewayCredentialError(ValueError):
    """Raised when the dedicated credential encryption key is unavailable/invalid."""


def _fernet() -> Fernet:
    key = current_app.config.get("GATEWAY_CREDENTIAL_ENCRYPTION_KEY")
    if not isinstance(key, str) or not key:
        raise GatewayCredentialError("Gateway credential encryption is not configured.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise GatewayCredentialError("Gateway credential encryption configuration is invalid.") from None


def encrypt_credential(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise GatewayCredentialError("A non-empty gateway credential is required.")
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_credential(value: str | None) -> str:
    if not value:
        raise GatewayCredentialError("Gateway merchant credentials are not configured.")
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError, UnicodeDecodeError):
        raise GatewayCredentialError("Gateway credential data could not be decrypted.") from None


def credential_fingerprint(api_key: str) -> str:
    """Detect accidental reuse of a gateway merchant key without storing it."""
    key = current_app.config.get("GATEWAY_CREDENTIAL_ENCRYPTION_KEY")
    if not isinstance(key, str) or not key:
        raise GatewayCredentialError("Gateway credential encryption is not configured.")
    try:
        raw_key = base64.urlsafe_b64decode(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise GatewayCredentialError("Gateway credential encryption configuration is invalid.") from None
    return hmac.new(raw_key, api_key.encode("utf-8"), hashlib.sha256).hexdigest()
