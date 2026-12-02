import hashlib
import hmac
import os
import time

import jwt

from .config import settings


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000).hex()


def verify_password(pw: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex(), digest)


def token_for(ws_id: int, hours: float = 24 * 7) -> str:
    return jwt.encode({"sub": str(ws_id), "exp": int(time.time() + hours * 3600)}, settings.jwt_secret, algorithm="HS256")


def workspace_from(authorization: str) -> int | None:
    """Workspace id from 'Bearer <jwt>' or None (missing, malformed, wrong signature or expired)."""
    try:
        return int(jwt.decode(authorization.removeprefix("Bearer ").strip(), settings.jwt_secret, algorithms=["HS256"])["sub"])
    except Exception:
        return None
