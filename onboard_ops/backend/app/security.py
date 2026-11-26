"""Username/password authentication with opaque, server-side session tokens.

Passwords are hashed with scrypt (stdlib). Tokens are random 256-bit values; only
their SHA-256 hash is stored. Accounts lock for a short period after repeated
failed logins.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import AuthSession, User, get_db, utcnow
from .rbac import has_permission

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt_b64, digest_b64 = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except Exception:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class CurrentUser:
    id: int
    username: str
    display_name: str
    employee_id: str
    role: str

    def as_dict(self) -> dict:
        return {"id": self.id, "username": self.username, "display_name": self.display_name,
                "employee_id": self.employee_id, "role": self.role}


def authenticate(db: Session, username: str, password: str) -> User:
    settings = get_settings()
    user = db.scalar(select(User).where(User.username == username.strip().lower()))
    generic = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    if not user or not user.active:
        verify_password(password, hash_password("timing-equaliser"))
        raise generic
    if user.locked_until and _aware(user.locked_until) > utcnow():
        raise HTTPException(status.HTTP_423_LOCKED, "Account temporarily locked after repeated failed logins. Try again later.")
    if not verify_password(password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= settings.max_failed_logins:
            user.locked_until = utcnow() + timedelta(minutes=settings.lockout_minutes)
            user.failed_logins = 0
        db.commit()
        raise generic
    user.failed_logins = 0
    user.locked_until = None
    db.commit()
    return user


def create_session(db: Session, user: User) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(hours=get_settings().session_hours)
    db.add(AuthSession(token_hash=_token_hash(token), user_id=user.id, expires_at=expires))
    db.commit()
    return token, expires


def revoke_session(db: Session, token: str) -> None:
    sess = db.get(AuthSession, _token_hash(token))
    if sess:
        db.delete(sess)
        db.commit()


def _bearer(authorization: str = Header(default="")) -> str:
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    return authorization.split(" ", 1)[1].strip()


def get_current_user(token: str = Depends(_bearer), db: Session = Depends(get_db)) -> CurrentUser:
    sess = db.get(AuthSession, _token_hash(token))
    if not sess or _aware(sess.expires_at) < utcnow():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Please sign in again.")
    user = db.get(User, sess.user_id)
    if not user or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")
    return CurrentUser(user.id, user.username, user.display_name, user.employee_id, user.role)


def require_permission(permission: str):
    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not has_permission(user.role, permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role '{user.role}' lacks permission '{permission}'")
        return user
    return checker
