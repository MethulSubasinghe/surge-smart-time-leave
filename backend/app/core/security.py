import base64
import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

PASSWORD_MIN_LENGTH = 12
_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"\d")
_SYMBOL_RE = re.compile(r"[^A-Za-z0-9]")


def validate_password_strength(password: str) -> str | None:
    """Returns an error message if password fails strong policy, else None."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters long."
    if not _UPPER_RE.search(password):
        return "Password must include at least one uppercase letter."
    if not _LOWER_RE.search(password):
        return "Password must include at least one lowercase letter."
    if not _DIGIT_RE.search(password):
        return "Password must include at least one number."
    if not _SYMBOL_RE.search(password):
        return "Password must include at least one symbol (e.g. !@#$%^&*)."
    return None


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def create_access_token(
    subject: str,
    claims: dict[str, Any] | None = None,
    expires_minutes: int | None = None,
) -> tuple[str, int]:
    settings = get_settings()
    ttl_minutes = expires_minutes or settings.access_token_expire_minutes
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=ttl_minutes)

    payload: dict[str, Any] = {
        "sub": subject,
        "iss": "surge-time-leave",
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if claims:
        payload.update(claims)

    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, ttl_minutes * 60


def decode_access_token(token: str, token_type: str = "access") -> dict[str, Any]:
    """token_type lets other short-lived tokens (e.g. the OAuth connect cookie) share the signing key safely."""
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
        issuer="surge-time-leave",
    )
    if payload.get("type") != token_type:
        raise jwt.InvalidTokenError(f"Token is not a {token_type} token.")
    return payload


def _get_fernet() -> Fernet:
    """Derives a valid 32-byte urlsafe base64 Fernet key from settings."""
    settings = get_settings()
    digest = hashlib.sha256(settings.token_encryption_key.encode("utf-8")).digest()
    fernet_key = base64.urlsafe_b64encode(digest)
    return Fernet(fernet_key)


def encrypt_secret(plaintext: str) -> str:
    """Encrypts sensitive integration secrets (OAuth/PAT tokens) at rest."""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypts stored integration secrets."""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored secret token.") from exc
