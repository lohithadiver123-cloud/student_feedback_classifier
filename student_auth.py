"""Student USN and password accounts, stored separately from staff accounts."""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime

DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".student_accounts.sqlite")
ITERATIONS = 310_000
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
USN_PATTERN = re.compile(r"^\d[a-z]{2}\d{2}[a-z]{2}\d{3}$", re.IGNORECASE)


@contextmanager
def _connect():
    connection = sqlite3.connect(os.getenv("STUDENT_AUTH_DB_PATH") or DB_FILE)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def normalize_usn(value: str) -> str:
    usn = str(value or "").strip().upper()
    if not USN_PATTERN.fullmatch(usn):
        raise ValueError("Enter a USN in the format 1AY24AI063.")
    return usn


def initialize():
    with _connect() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS students (
                usn TEXT PRIMARY KEY COLLATE NOCASE,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS student_sessions (
                token_hash TEXT PRIMARY KEY,
                usn TEXT NOT NULL COLLATE NOCASE REFERENCES students(usn) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            )
        """)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_account(usn: str, password: str) -> dict:
    initialize()
    normalized = normalize_usn(usn)
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if len(password) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    created_at = datetime.now().isoformat(timespec="seconds")
    try:
        with _connect() as connection:
            connection.execute(
                "INSERT INTO students (usn, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (normalized, salt, password_hash, created_at),
            )
    except sqlite3.IntegrityError as exc:
        raise ValueError("An account already exists for this USN. Sign in instead.") from exc
    return {"usn": normalized, "role": "student", "registered_at": created_at}


def verify_account(usn: str, password: str) -> dict | None:
    initialize()
    try:
        normalized = normalize_usn(usn)
    except ValueError:
        normalized = str(usn or "").strip().upper()
    with _connect() as connection:
        row = connection.execute(
            "SELECT usn, password_salt, password_hash, created_at FROM students WHERE usn = ?",
            (normalized,),
        ).fetchone()
    if row is None:
        hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"\0" * 16, ITERATIONS)
        return None
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), row["password_salt"], ITERATIONS)
    if not hmac.compare_digest(candidate, row["password_hash"]):
        return None
    return {"usn": row["usn"], "role": "student", "registered_at": row["created_at"]}


def create_session(usn: str) -> str:
    initialize()
    token = secrets.token_urlsafe(32)
    with _connect() as connection:
        connection.execute("DELETE FROM student_sessions WHERE expires_at <= ?", (int(time.time()),))
        connection.execute(
            "INSERT INTO student_sessions (token_hash, usn, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), usn, int(time.time()) + SESSION_TTL_SECONDS),
        )
    return token


def restore_session(token: str) -> dict | None:
    if not token:
        return None
    initialize()
    with _connect() as connection:
        row = connection.execute(
            """SELECT students.usn, students.created_at
               FROM student_sessions JOIN students ON students.usn = student_sessions.usn
               WHERE student_sessions.token_hash = ? AND student_sessions.expires_at > ?""",
            (_token_hash(token), int(time.time())),
        ).fetchone()
    if row is None:
        return None
    return {"usn": row["usn"], "role": "student", "registered_at": row["created_at"]}


def revoke_session(token: str):
    if not token:
        return
    initialize()
    with _connect() as connection:
        connection.execute("DELETE FROM student_sessions WHERE token_hash = ?", (_token_hash(token),))
