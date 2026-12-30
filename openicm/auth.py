from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VALID_ROLES = ("admin", "user", "viewer")
SESSION_COOKIE_NAME = "openicm_session"


def _hash_password(password: str, salt_hex: Optional[str] = None) -> Tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return dk.hex(), salt.hex()


def _verify_password(password: str, expected_hash: str, salt_hex: str) -> bool:
    dk_hex, _ = _hash_password(password, salt_hex)
    return hmac.compare_digest(dk_hex, expected_hash)


class AuthManager:
    """
    SQLite-backed role-based authentication for OpenICM:
      - admin  : Full access to all tabs, settings, inverter controls, updates & user management
      - user   : Regular User — read-only access to all tabs (cannot modify any settings or inverter controls)
      - viewer : Front Dashboard only (for wall-mounted tablets / guests; no other tabs or overrides)

    When zero users exist, access control is inactive (open local mode) so fresh installs have zero friction.
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._login_failures: Dict[str, List[float]] = {}
        self._init_schema()

    def check_rate_limit(self, key: str, max_attempts: int = 5, window_sec: float = 300.0, lockout_sec: float = 60.0) -> Optional[int]:
        """Return remaining lockout seconds if `key` exceeded max_attempts, else None."""
        now = time.monotonic()
        with self._lock:
            fails = [t for t in self._login_failures.get(key, []) if now - t <= window_sec]
            self._login_failures[key] = fails
            if len(fails) >= max_attempts:
                elapsed = now - fails[-1]
                if elapsed < lockout_sec:
                    return max(1, int(lockout_sec - elapsed))
                self._login_failures[key] = []
            return None

    def record_login_failure(self, key: str) -> None:
        with self._lock:
            self._login_failures.setdefault(key, []).append(time.monotonic())

    def clear_login_failures(self, key: str) -> None:
        with self._lock:
            self._login_failures.pop(key, None)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        role TEXT NOT NULL DEFAULT 'viewer',
                        password_hash TEXT NOT NULL,
                        salt TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS user_sessions (
                        token TEXT PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        username TEXT NOT NULL,
                        role TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def is_enabled(self) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                return cnt > 0
            finally:
                conn.close()

    def list_users(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, username, role, created_at FROM users ORDER BY id"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_user(self, username: str, password: str, role: str) -> Dict[str, Any]:
        uname = (username or "").strip()
        role_l = (role or "viewer").strip().lower()
        if not uname or len(uname) < 2 or len(uname) > 40:
            raise ValueError("Username must be 2–40 characters")
        if not password or len(password) < 4:
            raise ValueError("Password must be at least 4 characters")
        if role_l not in VALID_ROLES:
            raise ValueError(f"Role must be one of: {', '.join(VALID_ROLES)}")

        with self._lock:
            conn = self._connect()
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if cnt == 0 and role_l != "admin":
                    raise ValueError("The first user created must be an Administrator")
                pw_hash, salt = _hash_password(password)
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                cur = conn.execute(
                    "INSERT INTO users (username, role, password_hash, salt, created_at) VALUES (?, ?, ?, ?, ?)",
                    (uname, role_l, pw_hash, salt, now_iso),
                )
                conn.commit()
                return {"id": cur.lastrowid, "username": uname, "role": role_l, "created_at": now_iso}
            except sqlite3.IntegrityError:
                raise ValueError(f"User '{uname}' already exists")
            finally:
                conn.close()

    def update_user(
        self,
        user_id: int,
        role: Optional[str] = None,
        password: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if not row:
                    raise ValueError("User not found")
                new_role = row["role"]
                if role is not None:
                    r_l = role.strip().lower()
                    if r_l not in VALID_ROLES:
                        raise ValueError(f"Invalid role '{role}'")
                    if row["role"] == "admin" and r_l != "admin":
                        admin_cnt = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
                        if admin_cnt <= 1:
                            raise ValueError("Cannot demote the last remaining Administrator")
                    new_role = r_l
                if password:
                    if len(password) < 4:
                        raise ValueError("Password must be at least 4 characters")
                    pw_hash, salt = _hash_password(password)
                    conn.execute(
                        "UPDATE users SET role = ?, password_hash = ?, salt = ? WHERE id = ?",
                        (new_role, pw_hash, salt, user_id),
                    )
                else:
                    conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, user_id))
                conn.execute("UPDATE user_sessions SET role = ? WHERE user_id = ?", (new_role, user_id))
                conn.commit()
                return {"id": user_id, "username": row["username"], "role": new_role}
            finally:
                conn.close()

    def delete_user(self, user_id: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if not row:
                    raise ValueError("User not found")
                if row["role"] == "admin":
                    admin_cnt = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
                    total_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                    # Allow deleting the last admin ONLY if it is the very last user (which disables auth cleanly)
                    if admin_cnt <= 1 and total_cnt > 1:
                        raise ValueError("Cannot delete the last Administrator while other users still exist")
                conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
                conn.commit()
            finally:
                conn.close()

    def authenticate(self, username: str, password: str, remember: bool = True) -> Optional[Dict[str, Any]]:
        uname = (username or "").strip()
        if not uname or not password:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
                if not row or not _verify_password(password, row["password_hash"], row["salt"]):
                    return None
                return self._create_session_unlocked(conn, int(row["id"]), row["username"], row["role"], remember)
            finally:
                conn.close()

    def create_session_for_user(self, user_id: int, remember: bool = True) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if not row:
                    return None
                return self._create_session_unlocked(conn, int(row["id"]), row["username"], row["role"], remember)
            finally:
                conn.close()

    def _create_session_unlocked(
        self, conn: sqlite3.Connection, user_id: int, username: str, role: str, remember: bool
    ) -> Dict[str, Any]:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        days = 365 if remember else 1
        expires = now + timedelta(days=days)
        conn.execute(
            "INSERT INTO user_sessions (token, user_id, username, role, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (token, user_id, username, role, now.isoformat(), expires.isoformat()),
        )
        conn.commit()
        return {
            "token": token,
            "user_id": user_id,
            "username": username,
            "role": role,
            "max_age": days * 86400,
        }

    def get_session(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM user_sessions WHERE token = ?", (token,)).fetchone()
                if not row:
                    return None
                try:
                    exp = datetime.fromisoformat(row["expires_at"])
                    if exp < datetime.now(timezone.utc):
                        conn.execute("DELETE FROM user_sessions WHERE token = ?", (token,))
                        conn.commit()
                        return None
                except ValueError:
                    pass
                return {
                    "user_id": int(row["user_id"]),
                    "username": row["username"],
                    "role": row["role"],
                }
            finally:
                conn.close()

    def revoke_session(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM user_sessions WHERE token = ?", (token,))
                conn.commit()
            finally:
                conn.close()
