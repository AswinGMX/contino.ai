"""Accounts, passwords and sessions. The email is the user id (primary key); every project belongs to one user.

Passwords
    Never stored. Only an Argon2id hash is kept (random per-password salt, memory-hard), so a leaked
    database does not reveal passwords. Unknown emails still run a dummy verification, so response
    time does not tell whether an email is registered.

Sessions
    Stateless signed tokens (HMAC-SHA256 with SESSION_SECRET): no session table is read on each
    request, so any number of API replicas can verify them. The browser sends the token as
    `Authorization: Bearer <token>` (works when the frontend and API are on different domains and
    third-party cookies are blocked) and also gets it as an HttpOnly cookie.

Media links
    <img> tags and download links cannot send headers, so they carry a separate short-lived token
    (`?st=`) scoped to read-only file paths. It cannot call any other endpoint.

Brute force
    Failed sign-ins are counted per email in the shared database; after too many, the email is locked
    for a while (works across all replicas).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from ..config import Settings

COOKIE = "contino_session"
SESSION_DAYS = 14
MEDIA_BUCKET_SECONDS = 6 * 3600          # media tokens are stable for 6 h (browser cache friendly), valid 6-12 h
PASSWORD_MIN, PASSWORD_MAX = 8, 128
MAX_FAILS, FAIL_WINDOW, LOCK_SECONDS = 5, 15 * 60, 15 * 60

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HASHER = PasswordHasher()               # Argon2id, library defaults (OWASP-recommended parameters)
_DUMMY_HASH = _HASHER.hash(secrets.token_hex(16))


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int = 0):
        super().__init__(message)
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after


# ------------------------------------------------------------------ input rules

def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not _EMAIL.match(e) or len(e) > 254:
        raise AuthError(400, "bad_email", "Enter a valid email address.")
    return e


def check_new_password(password: str, confirm: str) -> None:
    if password != confirm:
        raise AuthError(400, "password_mismatch", "The two passwords don't match.")
    if not (PASSWORD_MIN <= len(password) <= PASSWORD_MAX):
        raise AuthError(400, "weak_password", f"Use at least {PASSWORD_MIN} characters.")
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        raise AuthError(400, "weak_password", "Use at least one letter and one number.")


# ------------------------------------------------------------------ password hashing

def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Constant-work check: an unknown user still costs one Argon2 verification."""
    try:
        return _HASHER.verify(stored_hash or _DUMMY_HASH, password) and bool(stored_hash)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    try:
        return _HASHER.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return False


# ------------------------------------------------------------------ signed tokens

def _secret(settings: Settings) -> bytes:
    if settings.session_secret:
        return settings.session_secret.encode()
    # Tests / local tools without SESSION_SECRET: keep a random secret in data/ so sessions survive restarts.
    path = Path(settings.data_dir) / ".session_secret"
    try:
        return path.read_bytes()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32).encode()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(value)
        return value


def _sign(settings: Settings, payload: str) -> str:
    return hmac.new(_secret(settings), payload.encode(), hashlib.sha256).hexdigest()


def _issue(settings: Settings, purpose: str, email: str, exp: int) -> str:
    payload = f"{purpose}|{email}|{exp}"
    return base64.urlsafe_b64encode(f"{payload}|{_sign(settings, payload)}".encode()).decode().rstrip("=")


def _verify(settings: Settings, token: str | None, purpose: str) -> str | None:
    if not token or len(token) > 2048:
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        kind, email, exp, sig = raw.rsplit("|", 3)
    except Exception:  # noqa: BLE001
        return None
    if kind != purpose or not hmac.compare_digest(sig, _sign(settings, f"{kind}|{email}|{exp}")):
        return None
    if not exp.isdigit() or int(exp) < time.time():
        return None
    return email


def issue(settings: Settings, email: str) -> str:
    return _issue(settings, "session", email, int(time.time()) + SESSION_DAYS * 86400)


def verify(settings: Settings, token: str | None) -> str | None:
    """Return the signed-in email for a session token, or None."""
    return _verify(settings, token, "session")


def issue_media(settings: Settings, email: str) -> str:
    # Same token for a whole 6 h bucket, so image URLs stay identical and the browser cache keeps working.
    exp = (int(time.time()) // MEDIA_BUCKET_SECONDS + 2) * MEDIA_BUCKET_SECONDS
    return _issue(settings, "media", email, exp)


def verify_media(settings: Settings, token: str | None) -> str | None:
    return _verify(settings, token, "media")


_MEDIA_PATH = re.compile(r"^/api/projects/[^/]+/(images/.+|usage\.csv|export\.zip)$")


def is_media_path(path: str) -> bool:
    """Read-only file paths that may be opened with a media token (?st=)."""
    return bool(_MEDIA_PATH.match(path))


def bearer(header: str | None) -> str | None:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return None


# ------------------------------------------------------------------ brute-force lock

def _attempt_key(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()[:32]


def check_locked(storage, email: str) -> None:
    rec = storage.get("_global", "auth_attempts", _attempt_key(email)) or {}
    wait = int(rec.get("locked_until", 0) - time.time())
    if wait > 0:
        raise AuthError(429, "too_many_attempts",
                        f"Too many wrong tries. Try again in {max(1, round(wait / 60))} min.", retry_after=wait)


def record_failure(storage, email: str) -> None:
    def fn(cur):
        now = time.time()
        cur = cur if cur and now - cur.get("window_start", 0) < FAIL_WINDOW else {"fails": 0, "window_start": now}
        cur["fails"] = cur.get("fails", 0) + 1
        if cur["fails"] >= MAX_FAILS:
            cur.update(locked_until=now + LOCK_SECONDS, fails=0, window_start=now)
        return cur
    storage.update("_global", "auth_attempts", _attempt_key(email), fn)


def clear_failures(storage, email: str) -> None:
    storage.delete("_global", "auth_attempts", _attempt_key(email))
