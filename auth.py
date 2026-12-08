"""Local account authentication for HOD and faculty dashboard access."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager

DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".complaint_users.sqlite")
ITERATIONS = 310_000
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
COORDINATOR_ROLES = ("attendance", "exam", "erp", "infrastructure", "activities")
_COORDINATOR_ROLE_VALUES = ", ".join(f"'{role}'" for role in COORDINATOR_ROLES)


@contextmanager
def _connect(db_path: str | None = None):
    target = db_path or os.getenv("AUTH_DB_PATH") or DB_FILE
    connection = sqlite3.connect(target)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _create_user_roles_table(connection, table_name: str, if_not_exists: bool = False):
    create_clause = "CREATE TABLE IF NOT EXISTS" if if_not_exists else "CREATE TABLE"
    connection.execute(f"""
        {create_clause} {table_name} (
            username TEXT NOT NULL COLLATE NOCASE,
            role_area TEXT NOT NULL CHECK (role_area IN ({_COORDINATOR_ROLE_VALUES})),
            PRIMARY KEY (username, role_area),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)


def _migrate_user_roles_table(db_path: str | None = None):
    target = db_path or os.getenv("AUTH_DB_PATH") or DB_FILE
    connection = sqlite3.connect(target)
    try:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'user_roles'"
        ).fetchone()
        if row is None:
            return
        schema = row[0] or ""
        if all(f"'{role}'" in schema.casefold() for role in COORDINATOR_ROLES):
            return

        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        _create_user_roles_table(connection, "user_roles__new")
        connection.execute(
            "INSERT INTO user_roles__new (username, role_area) "
            "SELECT username, role_area FROM user_roles"
        )
        connection.execute("DROP TABLE user_roles")
        connection.execute("ALTER TABLE user_roles__new RENAME TO user_roles")
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.IntegrityError("User-role migration produced foreign-key violations.")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.close()


def initialize(db_path: str | None = None):
    with _connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY COLLATE NOCASE,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('hod', 'faculty')),
                entity_scope TEXT NOT NULL DEFAULT '[]',
                enabled INTEGER NOT NULL DEFAULT 1
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                username TEXT NOT NULL COLLATE NOCASE,
                expires_at INTEGER NOT NULL,
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        _create_user_roles_table(connection, "user_roles", if_not_exists=True)
    _migrate_user_roles_table(db_path)


def normalize_coordinator_roles(roles) -> list[str]:
    cleaned = []
    for r in roles or []:
        val = str(r).strip().lower()
        if val not in COORDINATOR_ROLES:
            raise ValueError(f"Invalid coordinator role '{r}'. Allowed: {', '.join(COORDINATOR_ROLES)}")
        if val not in cleaned:
            cleaned.append(val)
    return sorted(cleaned)


def _get_user_roles(connection, username: str) -> list[str]:
    rows = connection.execute(
        "SELECT role_area FROM user_roles WHERE username = ? ORDER BY role_area",
        (username,),
    ).fetchall()
    return [row["role_area"] for row in rows]


def create_user(username: str, password: str, role: str, entities=(), roles=(), db_path: str | None = None):
    username = username.strip()
    role = role.strip().lower()
    if len(username) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters.")
    if role not in {"hod", "faculty"}:
        raise ValueError("Role must be 'hod' or 'faculty'.")
    clean_roles = normalize_coordinator_roles(roles) if role == "faculty" else []
    initialize(db_path)
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    with _connect(db_path) as connection:
        if role == "hod" and connection.execute(
            "SELECT 1 FROM users WHERE role = 'hod' AND enabled = 1 LIMIT 1"
        ).fetchone():
            raise ValueError("A HOD account already exists. Disable it before creating another.")
        connection.execute(
            "INSERT INTO users (username, password_salt, password_hash, role, entity_scope) VALUES (?, ?, ?, ?, ?)",
            (username, salt, password_hash, role, json.dumps(sorted(set(entities)))),
        )
        for area in clean_roles:
            connection.execute(
                "INSERT INTO user_roles (username, role_area) VALUES (?, ?)",
                (username, area),
            )


def verify_user(username: str, password: str):
    initialize()
    with _connect() as connection:
        row = connection.execute(
            "SELECT username, password_salt, password_hash, role, entity_scope FROM users WHERE username = ? AND enabled = 1",
            (username.strip(),),
        ).fetchone()
        if row is None:
            # Do a dummy derivation to reduce username enumeration by timing.
            hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"\0" * 16, ITERATIONS)
            return None
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), row["password_salt"], ITERATIONS)
        if not hmac.compare_digest(candidate, row["password_hash"]):
            return None
        roles = _get_user_roles(connection, row["username"]) if row["role"] == "faculty" else []
    return {
        "username": row["username"],
        "role": row["role"],
        "entities": json.loads(row["entity_scope"] or "[]"),
        "roles": roles,
    }


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(username: str) -> str:
    initialize()
    token = secrets.token_urlsafe(32)
    with _connect() as connection:
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
        connection.execute(
            "INSERT INTO sessions (token_hash, username, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), username, int(time.time()) + SESSION_TTL_SECONDS),
        )
    return token


def restore_session(token: str):
    if not token:
        return None
    initialize()
    with _connect() as connection:
        row = connection.execute(
            """SELECT users.username, users.role, users.entity_scope
               FROM sessions JOIN users ON users.username = sessions.username
               WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND users.enabled = 1""",
            (_token_hash(token), int(time.time())),
        ).fetchone()
        if row is None:
            return None
        roles = _get_user_roles(connection, row["username"]) if row["role"] == "faculty" else []
    return {
        "username": row["username"],
        "role": row["role"],
        "entities": json.loads(row["entity_scope"] or "[]"),
        "roles": roles,
    }


def list_users() -> list[dict]:
    """Return user profiles (never password hashes/salts) for HOD role management."""
    initialize()
    with _connect() as connection:
        rows = connection.execute(
            "SELECT username, role, entity_scope, enabled FROM users ORDER BY role DESC, username COLLATE NOCASE"
        ).fetchall()
        result = []
        for row in rows:
            roles = _get_user_roles(connection, row["username"]) if row["role"] == "faculty" else []
            result.append({
                "username": row["username"],
                "role": row["role"],
                "entities": json.loads(row["entity_scope"] or "[]"),
                "roles": roles,
                "enabled": bool(row["enabled"]),
            })
        return result


def update_user_access(
    username: str,
    entities: list[str] | None = None,
    roles: list[str] | None = None,
    enabled: bool | None = None,
) -> dict:
    """Update assigned entities, coordinator roles, or enabled status for an account."""
    initialize()
    target = username.strip()
    with _connect() as connection:
        row = connection.execute(
            "SELECT username, role, entity_scope, enabled FROM users WHERE username = ?",
            (target,),
        ).fetchone()
        if row is None:
            raise ValueError(f"User '{target}' not found.")

        new_entities = json.loads(row["entity_scope"] or "[]")
        if entities is not None:
            new_entities = sorted({str(e).strip() for e in entities if str(e).strip()})

        new_enabled = bool(row["enabled"]) if enabled is None else bool(enabled)
        if row["role"] == "hod" and not new_enabled:
            other_hod = connection.execute(
                "SELECT 1 FROM users WHERE role = 'hod' AND enabled = 1 AND username != ? LIMIT 1",
                (row["username"],),
            ).fetchone()
            if not other_hod:
                raise ValueError("Cannot disable the only active HOD account.")

        connection.execute(
            "UPDATE users SET entity_scope = ?, enabled = ? WHERE username = ?",
            (json.dumps(new_entities), int(new_enabled), row["username"]),
        )

        if roles is not None:
            if row["role"] != "faculty":
                raise ValueError("Coordinator roles can only be assigned to faculty accounts.")
            clean_roles = normalize_coordinator_roles(roles)
            connection.execute("DELETE FROM user_roles WHERE username = ?", (row["username"],))
            for area in clean_roles:
                connection.execute(
                    "INSERT INTO user_roles (username, role_area) VALUES (?, ?)",
                    (row["username"], area),
                )

        if not new_enabled:
            connection.execute("DELETE FROM sessions WHERE username = ?", (row["username"],))

        final_roles = _get_user_roles(connection, row["username"]) if row["role"] == "faculty" else []
        return {
            "username": row["username"],
            "role": row["role"],
            "entities": new_entities,
            "roles": final_roles,
            "enabled": new_enabled,
        }


def reset_user_password(username: str, password: str, db_path: str | None = None):
    target = str(username or "").strip()
    if not target:
        raise ValueError("Username is required.")
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters.")

    initialize(db_path)
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    with _connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE users SET password_salt = ?, password_hash = ? WHERE username = ?",
            (salt, password_hash, target),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"User '{target}' not found.")
        connection.execute("DELETE FROM sessions WHERE username = ?", (target,))


def revoke_session(token: str):
    if not token:
        return
    with _connect() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def user_count(db_path: str | None = None) -> int:
    initialize(db_path)
    with _connect(db_path) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM users WHERE enabled = 1").fetchone()[0])
