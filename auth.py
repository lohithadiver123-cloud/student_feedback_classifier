"""Local account authentication for HOD and faculty dashboard access."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time

DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".complaint_users.sqlite")
COOKIE_PASSWORD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cookie_password")
ITERATIONS = 310_000
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60


def _connect():
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    return connection


def initialize():
    with _connect() as connection:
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


def create_user(username: str, password: str, role: str, entities=()):
    username = username.strip()
    role = role.strip().lower()
    if len(username) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters.")
    if role not in {"hod", "faculty"}:
        raise ValueError("Role must be 'hod' or 'faculty'.")
    initialize()
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    with _connect() as connection:
        if role == "hod" and connection.execute(
            "SELECT 1 FROM users WHERE role = 'hod' AND enabled = 1 LIMIT 1"
        ).fetchone():
            raise ValueError("A HOD account already exists. Disable it before creating another.")
        connection.execute(
            "INSERT INTO users (username, password_salt, password_hash, role, entity_scope) VALUES (?, ?, ?, ?, ?)",
            (username, salt, password_hash, role, json.dumps(sorted(set(entities)))),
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
    return {
        "username": row["username"],
        "role": row["role"],
        "entities": json.loads(row["entity_scope"] or "[]"),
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
    return {
        "username": row["username"],
        "role": row["role"],
        "entities": json.loads(row["entity_scope"] or "[]"),
    }


def revoke_session(token: str):
    if not token:
        return
    with _connect() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def cookie_password() -> str:
    configured = os.getenv("COOKIE_PASSWORD")
    if configured and len(configured) >= 32:
        return configured
    try:
        with open(COOKIE_PASSWORD_FILE, "r", encoding="utf-8") as secret_file:
            password = secret_file.read().strip()
    except FileNotFoundError:
        password = secrets.token_urlsafe(48)
        try:
            with open(COOKIE_PASSWORD_FILE, "x", encoding="utf-8") as secret_file:
                secret_file.write(password)
        except FileExistsError:
            with open(COOKIE_PASSWORD_FILE, "r", encoding="utf-8") as secret_file:
                password = secret_file.read().strip()
    if len(password) < 32:
        raise ValueError("COOKIE_PASSWORD must contain at least 32 characters.")
    return password


def user_count() -> int:
    initialize()
    with _connect() as connection:
        return int(connection.execute("SELECT COUNT(*) FROM users WHERE enabled = 1").fetchone()[0])


def render_login(st, cookies):
    """Render login and return the authenticated session profile, if any."""
    initialize()
    profile = st.session_state.get("auth_profile")
    if profile:
        return profile
    cookie_token = cookies.get("staff_session", "")
    profile = restore_session(cookie_token)
    if profile:
        st.session_state["auth_profile"] = profile
        return profile
    st.subheader("Staff sign in")
    with st.form("staff_login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        profile = verify_user(username, password)
        if profile:
            token = create_session(profile["username"])
            cookies["staff_session"] = token
            cookies.save()
            st.session_state["staff_session_token"] = token
            st.session_state["auth_profile"] = profile
            st.rerun()
        st.error("Sign in failed. Check your username and password.")
    return None
