import asyncio
import hashlib
import os
import posixpath
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Cookie, Depends, HTTPException, Response

from . import db

SESSION_COOKIE   = "session"
SESSION_TTL      = timedelta(days=int(os.environ.get("SESSION_TTL_DAYS", "14")))
COOKIE_SECURE    = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
TOUCH_THRESHOLD  = timedelta(hours=1)  # avoid a DB write on every single request

MAX_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT       = timedelta(minutes=15)


@dataclass
class User:
    id: int
    username: str
    role: str


def _row_to_user(row) -> User:
    return User(id=row["id"], username=row["username"], role=row["role"])

# Naive UTC throughout, matching SQLite's own datetime('now') convention
# (also naive UTC text) — mixing naive and tz-aware datetimes would raise
# on comparison, so this keeps every timestamp in the app on one clock.
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


# ── Passwords ──────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")

def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))


# ── Sessions ───────────────────────────────────────────────────────────

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

async def start_session(response: Response, user_id: int):
    token = secrets.token_urlsafe(32)
    expires_at = _now() + SESSION_TTL
    await asyncio.to_thread(db.create_session, hash_token(token), user_id, _fmt(expires_at))
    response.set_cookie(
        SESSION_COOKIE, token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True, samesite="lax", secure=COOKIE_SECURE, path="/",
    )

async def end_session(response: Response, token: str | None):
    if token:
        token_hash = hash_token(token)
        await asyncio.to_thread(db.delete_session, token_hash)
        _unlock_cache.pop(token_hash, None)
    response.delete_cookie(SESSION_COOKIE, path="/")


# ── Login lockout ──────────────────────────────────────────────────────

def _lockout_key(username: str) -> str:
    return username.strip().lower()

async def check_login_lockout(username: str):
    row = await asyncio.to_thread(db.get_login_failure, _lockout_key(username))
    if row is None or row["locked_until"] is None:
        return
    if datetime.fromisoformat(row["locked_until"]) > _now():
        raise HTTPException(429, "too many failed attempts — try again later")
    # Lockout window has passed — give a fresh set of attempts rather than
    # re-locking on the very next failure.
    await asyncio.to_thread(db.clear_login_failures, _lockout_key(username))

async def record_failed_login(username: str):
    key = _lockout_key(username)
    row = await asyncio.to_thread(db.get_login_failure, key)
    fail_count = (row["fail_count"] if row else 0) + 1
    locked_until = _fmt(_now() + LOGIN_LOCKOUT) if fail_count >= MAX_LOGIN_ATTEMPTS else None
    await asyncio.to_thread(db.record_login_failure, key, fail_count, locked_until)

async def clear_login_failures(username: str):
    await asyncio.to_thread(db.clear_login_failures, _lockout_key(username))

async def get_current_user(
    session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> User | None:
    if not session:
        return None
    token_hash = hash_token(session)
    row = await asyncio.to_thread(db.get_session_with_user, token_hash)
    if row is None:
        return None
    if datetime.fromisoformat(row["expires_at"]) < _now():
        return None
    if _now() - datetime.fromisoformat(row["last_seen_at"]) > TOUCH_THRESHOLD:
        await asyncio.to_thread(db.touch_session, token_hash, _fmt(_now() + SESSION_TTL))
    return _row_to_user(row)

async def require_login(user: User | None = Depends(get_current_user)) -> User:
    if user is None:
        raise HTTPException(401, "not authenticated")
    return user

async def require_admin(user: User = Depends(require_login)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "admin only")
    return user

async def require_login_with_token(
    user: User = Depends(require_login),
    session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> tuple[User, str]:
    """Same as require_login, but also hands back the session's
    token_hash — needed by the encrypted-folder routes to look the
    caller up in the per-session unlock cache below."""
    return user, hash_token(session or "")


# ── Per-user storage path scoping ─────────────────────────────────────
#
# The whole isolation guarantee for /storage/* lives here. The frontend
# always sends/receives paths relative to "/" — a member's virtual root
# transparently maps to their real /users/<username> folder in the shared
# filebrowser source, and admin's virtual path is the real path unchanged.
# Member folders live under /users rather than directly at the storage
# root so they don't get mixed in among whatever else admin stores there.

USERNAME_RE = r"^[a-z0-9_-]{3,32}$"
USERS_ROOT  = "/users"

def _user_root(username: str) -> str:
    return f"{USERS_ROOT}/{username}"

def resolve_scope(user: User, client_path: str) -> str:
    if not isinstance(client_path, str) or "\\" in client_path or "\0" in client_path:
        raise HTTPException(400, "invalid path")
    if not client_path.startswith("/"):
        client_path = "/" + client_path
    # normpath on an ALREADY-ABSOLUTE path clamps any ".." at "/" — safe.
    # (It's only unsafe for relative inputs, which the forced "/" above rules out.)
    normalized = posixpath.normpath(client_path)
    if normalized == ".":
        normalized = "/"

    if user.role == "admin":
        return normalized

    root = _user_root(user.username)
    real = root if normalized == "/" else posixpath.normpath(root + normalized)
    if real != root and not real.startswith(root + "/"):
        # unreachable given the normpath guarantee above — kept as an
        # independent second layer rather than trusting one check alone
        raise HTTPException(403, "path outside your folder")
    return real

def to_virtual(user: User, real_path: str) -> str:
    if user.role == "admin":
        return real_path
    root = _user_root(user.username)
    if real_path == root:
        return "/"
    return real_path[len(root):] if real_path.startswith(root + "/") else "/"

def safe_filename(name: str) -> str:
    """Rejects (does not silently rewrite) any filename that isn't a
    single clean path segment — prevents an upload from escaping the
    target folder via a crafted filename like '../../etc/passwd'."""
    if not name or posixpath.basename(name) != name or name in (".", ".."):
        raise HTTPException(400, "invalid filename")
    return name


# ── Encrypted folders ────────────────────────────────────────────────
#
# This section is the access-control side of encrypted folders — "is this
# path locked, and is this session unlocked for it". The crypto itself
# (wrapping/unwrapping the FEK, chunked encrypt/decrypt) lives in
# api/encryption.py, which this module doesn't import — routes glue the
# two together.
#
# The DB only ever stores each folder's FEK *wrapped* under a
# passphrase-derived key (see api/encryption.py) — never the raw FEK.
# Once a caller supplies the right passphrase and we unwrap it, the raw
# FEK is kept ONLY here, in process memory, for the rest of that login
# session — never written to disk or the DB. A Pi reboot or app restart
# re-locks everything, which is an accepted, even desirable, property.

def _encrypted_folders_by_path() -> dict[str, object]:
    # Reloaded on every call rather than cached across requests — this
    # table is small (home-lab scale) and changes rarely (folder
    # create/delete), so the simplicity of always reading fresh beats
    # the complexity of a cache-invalidation scheme for a handful of rows.
    return {row["real_path"]: row for row in db.list_encrypted_folders()}

def find_enclosing_encrypted_folder(real_path: str):
    """Returns the encrypted_folders DB row whose real_path is real_path
    itself or an ancestor of it, or None if real_path isn't inside any
    encrypted folder. Mirrors resolve_scope's own prefix-check idiom."""
    for root, row in _encrypted_folders_by_path().items():
        if real_path == root or real_path.startswith(root + "/"):
            return row
    return None

def get_encrypted_folder_marker(real_path: str):
    """Exact-match only — used to annotate a folder AS an encrypted root
    in its parent's listing, distinct from find_enclosing_encrypted_folder
    (which also matches anything nested *inside* one)."""
    return db.get_encrypted_folder(real_path)


# token_hash -> {folder_root_real_path: raw_fek}. No independent
# TTL/expiry: get_current_user already validates session expiry on every
# request, so once a session's row is gone, its entry here is simply
# never looked up again — end_session() (above) pops it explicitly on a
# normal logout. A session killed some other way (TTL expiry, a future
# "log out everywhere") leaves a harmless orphaned entry until the next
# process restart — a non-issue at this app's scale.
_unlock_cache: dict[str, dict[str, bytes]] = {}

def unlock_folder(token_hash: str, folder_root: str, fek: bytes):
    _unlock_cache.setdefault(token_hash, {})[folder_root] = fek

def get_unlocked_fek(token_hash: str, folder_root: str) -> bytes | None:
    return _unlock_cache.get(token_hash, {}).get(folder_root)

def is_unlocked(token_hash: str, folder_root: str) -> bool:
    return get_unlocked_fek(token_hash, folder_root) is not None

def lock_folder(token_hash: str, folder_root: str):
    _unlock_cache.get(token_hash, {}).pop(folder_root, None)
