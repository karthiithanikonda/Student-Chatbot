"""Passwords, login sessions, encryption of the AI key and rate limits."""

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Cookie, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from .config import COOKIE_SECURE, SECRET_KEY, SESSION_DAYS
from .db import AuthSession, User, get_db, utcnow

COOKIE = "studbot_session"
_N, _R, _P = 2**15, 8, 1


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


# Checked when the email is unknown, so both cases take the same time.
DUMMY_HASH = hash_password(secrets.token_hex(8))

_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode()).digest()))


def encrypt(text: str) -> str:
    return _fernet.encrypt(text.encode()).decode() if text else ""


def decrypt(token: str) -> str:
    try:
        return _fernet.decrypt(token.encode()).decode() if token else ""
    except InvalidToken:
        return ""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, response: Response, user: User) -> None:
    token = secrets.token_urlsafe(32)
    db.query(AuthSession).filter(AuthSession.expires_at < utcnow()).delete()
    db.add(
        AuthSession(token_hash=_hash_token(token), user_id=user.id, expires_at=utcnow() + timedelta(days=SESSION_DAYS))
    )
    db.commit()
    response.set_cookie(
        COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=COOKIE_SECURE
    )


def end_session(db: Session, response: Response, token: str | None) -> None:
    if token:
        db.query(AuthSession).filter_by(token_hash=_hash_token(token)).delete()
        db.commit()
    response.delete_cookie(COOKIE)


def end_all_sessions(db: Session, user_id: int) -> None:
    db.query(AuthSession).filter_by(user_id=user_id).delete()


def current_user(studbot_session: str | None = Cookie(None), db: Session = Depends(get_db)) -> User:
    if studbot_session:
        session = db.get(AuthSession, _hash_token(studbot_session))
        if session and session.expires_at > utcnow():
            user = db.get(User, session.user_id)
            if user and user.is_active:
                return user
    raise HTTPException(401, "Please sign in.")


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Only an administrator can do this.")
    return user


class RateLimiter:
    """Sliding window kept in memory. Enough for one server process."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds = limit, seconds
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > 10_000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and v[-1] > now - self.seconds})
            hits = self.hits[key]
            while hits and hits[0] <= now - self.seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                raise HTTPException(429, "Too many attempts. Please wait a few minutes and try again.")
            hits.append(now)

    def reset(self, key: str) -> None:
        with self.lock:
            self.hits.pop(key, None)


login_limiter = RateLimiter(10, 600)
signup_limiter = RateLimiter(20, 3600)
