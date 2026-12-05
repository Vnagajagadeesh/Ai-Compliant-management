"""
SmartCampus AI — Security Helpers (Password Hashing & HMAC-SHA256 JWT)

Uses Python standard-library `hashlib.scrypt` for salted password hashing
and `hmac` + `hashlib.sha256` for stateless JWT tokens, avoiding unmaintained
passlib/bcrypt and vulnerable python-jose dependencies.
"""

import base64
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.database import get_db
from app.models.user import RevokedTokenModel, UserModel

_bearer_scheme = HTTPBearer(auto_error=False)


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter for auth abuse protection."""

    def __init__(self, max_attempts: int, window_seconds: int = 60):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._hits: Dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        q = self._hits[key]
        cutoff = now - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if len(q) >= self.max_attempts:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts. Please try again later.",
                    headers={"Retry-After": str(self.window_seconds)},
                )

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            q.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


login_rate_limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=60)
register_rate_limiter = SlidingWindowRateLimiter(max_attempts=10, window_seconds=60)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode())
        expected = base64.b64decode(dk_b64.encode())
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(payload: Dict[str, Any], expires_minutes: Optional[int] = None) -> str:
    settings = get_settings()
    exp_mins = expires_minutes if expires_minutes is not None else settings.jwt_expiration_minutes
    now = int(time.time())
    body = {
        **payload,
        "jti": payload.get("jti") or uuid.uuid4().hex,
        "iat": now,
        "exp": now + (exp_mins * 60),
    }
    header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body_b64 = _b64url_encode(json.dumps(body, separators=(",", ":")).encode())
    signing_input = f"{header_b64}.{body_b64}".encode("ascii")
    sig = hmac.new(settings.effective_jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{body_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Dict[str, Any]:
    settings = get_settings()
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed token")
        header_b64, body_b64, sig_b64 = parts
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        if header.get("alg") != "HS256":
            raise ValueError("Unsupported JWT algorithm")
        signing_input = f"{header_b64}.{body_b64}".encode("ascii")
        actual_sig = _b64url_decode(sig_b64)

        primary_sig = hmac.new(settings.effective_jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        provider = "local"
        if not hmac.compare_digest(actual_sig, primary_sig):
            if settings.supabase_jwt_secret:
                sb_sig = hmac.new(settings.supabase_jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
                if not hmac.compare_digest(actual_sig, sb_sig):
                    raise ValueError("Invalid signature")
                provider = "supabase"
            else:
                raise ValueError("Invalid signature")

        payload = json.loads(_b64url_decode(body_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        payload["_auth_provider"] = provider
        return payload
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def revoke_token(token: str, user_id: str, db: Session) -> None:
    """Persist token JTI in revoked_tokens until its expiration timestamp."""
    payload = decode_access_token(token)
    jti = payload.get("jti")
    if not jti:
        return
    now = datetime.now(timezone.utc)
    # Opportunistic cleanup of expired revocation rows
    db.query(RevokedTokenModel).filter(RevokedTokenModel.expires_at < now).delete()
    existing = db.query(RevokedTokenModel).filter(RevokedTokenModel.jti == jti).first()
    if not existing:
        exp_ts = int(payload.get("exp", int(time.time()) + 3600))
        db.add(
            RevokedTokenModel(
                jti=jti,
                user_id=user_id,
                expires_at=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
            )
        )
        db.commit()


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> UserModel:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    jti = payload.get("jti")
    if jti and db.query(RevokedTokenModel).filter(RevokedTokenModel.jti == jti).first():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject.")

    user = db.query(UserModel).filter(UserModel.id == user_id, UserModel.is_active.is_(True)).first()
    if not user and payload.get("_auth_provider") == "supabase":
        sb_email = (payload.get("email") or "").strip().lower()
        if sb_email:
            user = db.query(UserModel).filter(UserModel.email == sb_email, UserModel.is_active.is_(True)).first()
            if not user:
                # Never trust user_metadata for authorization roles; only app_metadata.role
                app_meta = payload.get("app_metadata") or {}
                raw_role = app_meta.get("role", "student")
                safe_role = raw_role if raw_role in ("student", "staff", "admin") else "student"
                user = UserModel(
                    id=str(user_id)[:40],
                    name=sb_email.split("@")[0],
                    email=sb_email,
                    password_hash="supabase-oauth-managed",
                    role=safe_role,
                )
                db.add(user)
                db.commit()
                db.refresh(user)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive.")
    return user


def require_roles(*allowed_roles: str):
    def _checker(current_user: UserModel = Depends(get_current_user)) -> UserModel:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required role: {', '.join(allowed_roles)}.",
            )
        return current_user

    return _checker
