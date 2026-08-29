import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).parent.parent / "data"))
DB_PATH  = DATA_DIR / "app.db"


@contextmanager
def _conn():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
              id            INTEGER PRIMARY KEY AUTOINCREMENT,
              username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
              password_hash TEXT NOT NULL,
              role          TEXT NOT NULL CHECK (role IN ('member','admin')),
              created_at    TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
              token_hash   TEXT PRIMARY KEY,
              user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              expires_at   TEXT NOT NULL,
              last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS login_failures (
              username     TEXT PRIMARY KEY COLLATE NOCASE,
              fail_count   INTEGER NOT NULL DEFAULT 0,
              locked_until TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS encrypted_folders (
              id            INTEGER PRIMARY KEY AUTOINCREMENT,
              real_path     TEXT NOT NULL UNIQUE,
              owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              salt          BLOB NOT NULL,
              kdf_n         INTEGER NOT NULL,
              kdf_r         INTEGER NOT NULL,
              kdf_p         INTEGER NOT NULL,
              wrap_nonce    BLOB NOT NULL,
              wrapped_fek   BLOB NOT NULL,
              created_at    TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_encrypted_folders_owner ON encrypted_folders(owner_user_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS encrypted_files (
              real_path      TEXT PRIMARY KEY,
              nonce_prefix   BLOB NOT NULL,
              plaintext_size INTEGER NOT NULL,
              updated_at     TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS encrypted_names (
              real_path        TEXT PRIMARY KEY,
              parent_real_path TEXT NOT NULL,
              is_dir           INTEGER NOT NULL,
              name_nonce       BLOB NOT NULL,
              encrypted_name   BLOB NOT NULL,
              created_at       TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_encrypted_names_parent ON encrypted_names(parent_real_path)")


# ── Users ──────────────────────────────────────────────────────────────

def count_users() -> int:
    with _conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

def create_user(username: str, password_hash: str, role: str) -> sqlite3.Row:
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, password_hash, role),
        )
        return conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()

def get_user_by_username(username: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

def get_user_by_id(user_id: int) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

def list_users() -> list[sqlite3.Row]:
    with _conn() as conn:
        return conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()

def update_password(user_id: int, password_hash: str):
    with _conn() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

def delete_user(user_id: int):
    with _conn() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# ── Sessions ───────────────────────────────────────────────────────────

def create_session(token_hash: str, user_id: int, expires_at: str):
    with _conn() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash, user_id, expires_at),
        )

def get_session_with_user(token_hash: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("""
            SELECT sessions.expires_at, sessions.last_seen_at, users.*
            FROM sessions JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ?
        """, (token_hash,)).fetchone()

def touch_session(token_hash: str, expires_at: str):
    with _conn() as conn:
        conn.execute(
            "UPDATE sessions SET expires_at = ?, last_seen_at = datetime('now') WHERE token_hash = ?",
            (expires_at, token_hash),
        )

def delete_session(token_hash: str):
    with _conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

def delete_sessions_for_user(user_id: int):
    with _conn() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ── Login lockout ──────────────────────────────────────────────────────
# Keyed by the raw username string a login attempt was made with, not by
# whether it maps to a real account — brute-forcing a nonexistent username
# gets throttled exactly like a real one, so lockout behavior itself can't
# be used to enumerate which usernames exist.

def get_login_failure(username: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM login_failures WHERE username = ?", (username,)).fetchone()

def record_login_failure(username: str, fail_count: int, locked_until: str | None):
    with _conn() as conn:
        conn.execute("""
            INSERT INTO login_failures (username, fail_count, locked_until) VALUES (?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET fail_count = excluded.fail_count, locked_until = excluded.locked_until
        """, (username, fail_count, locked_until))

def clear_login_failures(username: str):
    with _conn() as conn:
        conn.execute("DELETE FROM login_failures WHERE username = ?", (username,))


# ── Encrypted folders ────────────────────────────────────────────────
# Only the WRAPPED (passphrase-encrypted) File Encryption Key ever lives
# here — never the raw FEK, never the passphrase itself. See
# api/encryption.py for the crypto and api/security.py for the
# is-this-path-locked / session unlock-cache logic that uses this table.

def create_encrypted_folder(
    real_path: str, owner_user_id: int, salt: bytes,
    kdf_n: int, kdf_r: int, kdf_p: int,
    wrap_nonce: bytes, wrapped_fek: bytes,
) -> sqlite3.Row:
    with _conn() as conn:
        cur = conn.execute(
            """INSERT INTO encrypted_folders
               (real_path, owner_user_id, salt, kdf_n, kdf_r, kdf_p, wrap_nonce, wrapped_fek)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (real_path, owner_user_id, salt, kdf_n, kdf_r, kdf_p, wrap_nonce, wrapped_fek),
        )
        return conn.execute("SELECT * FROM encrypted_folders WHERE id = ?", (cur.lastrowid,)).fetchone()

def get_encrypted_folder(real_path: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM encrypted_folders WHERE real_path = ?", (real_path,)).fetchone()

def list_encrypted_folders() -> list[sqlite3.Row]:
    with _conn() as conn:
        return conn.execute("SELECT * FROM encrypted_folders").fetchall()

def delete_encrypted_folder(real_path: str):
    with _conn() as conn:
        conn.execute("DELETE FROM encrypted_folders WHERE real_path = ?", (real_path,))


# ── Encrypted files ──────────────────────────────────────────────────
# The authoritative source for an encrypted file's plaintext size and
# per-file nonce prefix — NOT filebrowser's own stat/listing size, which
# is rounded up to the filesystem's block size rather than exact (found
# by testing against a live instance; see api/encryption.py's module
# comment for the full story).

def upsert_encrypted_file(real_path: str, nonce_prefix: bytes, plaintext_size: int):
    with _conn() as conn:
        conn.execute("""
            INSERT INTO encrypted_files (real_path, nonce_prefix, plaintext_size, updated_at)
            VALUES (?, ?, ?, datetime('now'))
            ON CONFLICT(real_path) DO UPDATE SET
              nonce_prefix = excluded.nonce_prefix,
              plaintext_size = excluded.plaintext_size,
              updated_at = excluded.updated_at
        """, (real_path, nonce_prefix, plaintext_size))

def get_encrypted_file(real_path: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM encrypted_files WHERE real_path = ?", (real_path,)).fetchone()

def delete_encrypted_file(real_path: str):
    with _conn() as conn:
        conn.execute("DELETE FROM encrypted_files WHERE real_path = ?", (real_path,))


# ── Encrypted names ──────────────────────────────────────────────────
# Real, human-readable names (files AND subfolders) inside an encrypted
# folder are never written to disk — filebrowser only ever sees an opaque
# generated name. The actual name is encrypted (under a key derived from
# the folder's FEK — see api/encryption.py's derive_name_key) and stored
# here, looked up by the item's real (opaque) path. A folder that's only
# ever deleted while empty (storage_delete enforces this already) never
# needs a recursive cleanup here — one row per real_path is all there is.

def create_encrypted_name(real_path: str, parent_real_path: str, is_dir: bool, name_nonce: bytes, encrypted_name: bytes):
    with _conn() as conn:
        conn.execute(
            """INSERT INTO encrypted_names (real_path, parent_real_path, is_dir, name_nonce, encrypted_name)
               VALUES (?, ?, ?, ?, ?)""",
            (real_path, parent_real_path, int(is_dir), name_nonce, encrypted_name),
        )

def get_encrypted_name(real_path: str) -> sqlite3.Row | None:
    with _conn() as conn:
        return conn.execute("SELECT * FROM encrypted_names WHERE real_path = ?", (real_path,)).fetchone()

def list_encrypted_names_by_parent(parent_real_path: str) -> list[sqlite3.Row]:
    with _conn() as conn:
        return conn.execute("SELECT * FROM encrypted_names WHERE parent_real_path = ?", (parent_real_path,)).fetchall()

def delete_encrypted_name(real_path: str):
    with _conn() as conn:
        conn.execute("DELETE FROM encrypted_names WHERE real_path = ?", (real_path,))
