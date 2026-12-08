"""
db.py
SQLite persistence for categories, complaints, student digests, and status history,
plus backend-enforced role-based access rules and JSON migration.
"""

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import category_manager
import data_clean
import auth

DEFAULT_DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "complaints.sqlite")

COORDINATOR_ROLES = auth.COORDINATOR_ROLES
VALID_AREAS = (*COORDINATOR_ROLES, "other")
_AREA_VALUES_SQL = ", ".join(f"'{area}'" for area in VALID_AREAS)
VALID_TARGET_TYPES = ("Faculty", "Lab", "Classroom", "General")
VALID_STATUSES = ("Open", "In Progress", "Resolved")
SEVERITY_LEVELS = ("Low", "Medium", "High", "Critical")
SEVERITY_WEIGHTS = {"Low": 1, "Medium": 2, "High": 3, "Critical": 4}

ESCALATION_FIRST_UNIQUE = int(os.getenv("ESCALATION_FIRST_UNIQUE", "3"))
ESCALATION_SECOND_UNIQUE = int(os.getenv("ESCALATION_SECOND_UNIQUE", "6"))

_UNIVERSAL_SENSITIVE_TERMS = (
    "harass", "bias", "discriminat", "abuse", "abusive", "misconduct",
    "sexual", "assault", "ragging", "physical threat", "threaten", "humiliat",
)
_FACULTY_SENSITIVE_TERMS = ("conduct", "politic", "joke", "sentiment", "insult", "relig")


def resolve_db_path(db_path: str | None = None) -> str:
    return db_path or os.getenv("COMPLAINTS_DB_PATH") or DEFAULT_DB_FILE


def get_daily_complaint_counts(days: int = 14, db_path: str | None = None) -> list[dict]:
    """Return real, non-demo report totals for each of the last `days` calendar days."""
    days = max(1, min(int(days), 60))
    today = date.today()
    start_date = (today - timedelta(days=days - 1)).isoformat()
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT date(c.reported_at) AS report_date, COUNT(*) AS report_count
            FROM complaints AS c
            JOIN categories AS cat ON cat.category_id = c.category_id
            WHERE c.is_demo = 0 AND cat.is_demo = 0
              AND date(c.reported_at) BETWEEN ? AND ?
            GROUP BY date(c.reported_at)
            ORDER BY report_date
            """,
            (start_date, today.isoformat()),
        ).fetchall()
    counts = {row["report_date"]: int(row["report_count"]) for row in rows}
    return [
        {"date": (today - timedelta(days=offset)).isoformat(), "count": counts.get((today - timedelta(days=offset)).isoformat(), 0)}
        for offset in reversed(range(days))
    ]


def list_student_complaints(usn: str, registered_at: str, db_path: str | None = None) -> list[dict]:
    """Return only this student's own reports, and only reports made after signup."""
    student_hash = category_manager.hash_student_id(usn)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """SELECT c.id AS report_id, c.id AS grievance_id, c.raw_text, c.area, c.room_number, c.reported_at,
                      cat.category_id, cat.category_name, c.grievance_status AS status,
                      c.outcome, cat.severity
               FROM complaints AS c
               JOIN categories AS cat ON cat.category_id = c.category_id
               WHERE c.student_hash = ? AND c.reported_at >= ?
                 AND cat.is_demo = 0
               ORDER BY c.reported_at DESC, c.id DESC""",
            (student_hash, registered_at),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["grievance_id"] = f"G-{int(item['grievance_id']):06d}"
            item["status_history"] = [dict(history) for history in conn.execute(
                "SELECT id, old_status, new_status, note, changed_by, changed_at "
                "FROM grievance_status_history WHERE complaint_id = ? ORDER BY id DESC",
                (item["report_id"],),
            ).fetchall()]
            result.append(item)
    return result


def create_student_submission_job(usn: str, raw_text: str, db_path: str | None = None) -> str:
    import uuid
    initialize(db_path)
    job_id = uuid.uuid4().hex
    now = datetime.now().isoformat(timespec="seconds")
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO student_submission_jobs (job_id, student_hash, raw_text, status, created_at, updated_at) VALUES (?, ?, ?, 'processing', ?, ?)",
            (job_id, category_manager.hash_student_id(usn), str(raw_text).strip(), now, now),
        )
    return job_id


def finish_student_submission_job(job_id: str, result: dict, db_path: str | None = None) -> None:
    initialize(db_path)
    if result.get("skipped"):
        final_status = "skipped"
        message = "This text did not look like an actionable complaint, so it was not recorded."
        category_id = None
    else:
        final_status = "completed"
        message = "Complaint classified and added to the staff review queue."
        category_id = None
    with _connect(db_path) as conn:
        if final_status == "completed":
            conn.execute("DELETE FROM student_submission_jobs WHERE job_id = ?", (job_id,))
        else:
            conn.execute(
                "UPDATE student_submission_jobs SET status = ?, category_id = ?, message = ?, updated_at = ? WHERE job_id = ?",
                (final_status, category_id, message, datetime.now().isoformat(timespec="seconds"), job_id),
            )


def fail_student_submission_job(job_id: str, db_path: str | None = None) -> None:
    initialize(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE student_submission_jobs SET status = 'failed', message = ?, updated_at = ? WHERE job_id = ?",
            ("Classification could not finish. Please try submitting again.", datetime.now().isoformat(timespec="seconds"), job_id),
        )


def list_student_submission_jobs(usn: str, registered_at: str, db_path: str | None = None) -> list[dict]:
    student_hash = category_manager.hash_student_id(usn)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """SELECT job_id, raw_text, status, category_id, message, created_at, updated_at
               FROM student_submission_jobs
               WHERE student_hash = ? AND created_at >= ? AND status != 'completed'
               ORDER BY created_at DESC""",
            (student_hash, registered_at),
        ).fetchall()
    return [dict(row) for row in rows]


@contextmanager
def _connect(db_path: str | None = None):
    conn = sqlite3.connect(resolve_db_path(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate_area_check_constraints(db_path: str | None = None):
    connection = sqlite3.connect(resolve_db_path(db_path))
    migrations = []
    try:
        for table in ("categories", "complaints"):
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            if row is None or "'erp'" in (row[0] or "").casefold():
                continue

            schema = row[0] or ""
            table_pattern = re.compile(
                rf"^(CREATE\s+TABLE\s+)(?:IF\s+NOT\s+EXISTS\s+)?[\"`]?{table}[\"`]?",
                re.IGNORECASE,
            )
            new_table = f"{table}__erp_migration"
            updated_schema, table_count = table_pattern.subn(
                lambda match: match.group(1) + new_table,
                schema,
                count=1,
            )
            area_check = re.compile(
                r"CHECK\s*\(\s*area\s+IN\s*\([^)]*\)\s*\)",
                re.IGNORECASE,
            )
            updated_schema, check_count = area_check.subn(
                f"CHECK (area IN ({_AREA_VALUES_SQL}))",
                updated_schema,
                count=1,
            )
            if table_count != 1 or check_count != 1:
                raise RuntimeError(f"Could not migrate the {table} area constraint.")
            columns = [
                row[1] for row in connection.execute(f"PRAGMA table_info({table})")
            ]
            if not columns:
                raise RuntimeError(f"Could not inspect the {table} columns.")
            column_list = ", ".join(f'"{column}"' for column in columns)
            migrations.append((table, new_table, updated_schema, column_list))

        if not migrations:
            return

        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        for table, new_table, schema, column_list in migrations:
            connection.execute(schema)
            connection.execute(
                f"INSERT INTO {new_table} ({column_list}) "
                f"SELECT {column_list} FROM {table}"
            )
            connection.execute(f"DROP TABLE {table}")
            connection.execute(f"ALTER TABLE {new_table} RENAME TO {table}")

        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_categories_lookup "
            "ON categories(target_type, entity_name, room_number)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_categories_area ON categories(area)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_complaints_cat ON complaints(category_id)"
        )
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.IntegrityError("Area migration produced foreign-key violations.")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.close()


def initialize(db_path: str | None = None) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                category_id TEXT PRIMARY KEY,
                category_name TEXT NOT NULL,
                issue_type TEXT NOT NULL,
                area TEXT NOT NULL DEFAULT 'other'
                    CHECK (area IN ({_AREA_VALUES_SQL})),
                target_type TEXT NOT NULL DEFAULT 'General'
                    CHECK (target_type IN ('Faculty', 'Lab', 'Classroom', 'General')),
                entity_name TEXT NOT NULL DEFAULT 'General',
                room_number TEXT NOT NULL DEFAULT 'General',
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Open'
                    CHECK (status IN ('Open', 'In Progress', 'Resolved')),
                complaint_count INTEGER NOT NULL DEFAULT 0,
                unique_student_count INTEGER NOT NULL DEFAULT 0,
                severity_base TEXT NOT NULL DEFAULT 'Medium',
                severity_rule_floor TEXT NOT NULL DEFAULT 'Low',
                severity TEXT NOT NULL DEFAULT 'Medium',
                severity_source TEXT NOT NULL DEFAULT 'llm',
                severity_escalated INTEGER NOT NULL DEFAULT 0,
                severity_escalation_reason TEXT NOT NULL DEFAULT '',
                urgency_reason TEXT NOT NULL DEFAULT '',
                recommended_owner TEXT NOT NULL DEFAULT '',
                requires_review INTEGER NOT NULL DEFAULT 0,
                is_sensitive INTEGER NOT NULL DEFAULT 0,
                is_demo INTEGER NOT NULL DEFAULT 0,
                reviewed_at TEXT,
                reviewed_by TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """.format(_AREA_VALUES_SQL=_AREA_VALUES_SQL))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT,
                category_id TEXT NOT NULL REFERENCES categories(category_id) ON DELETE CASCADE,
                raw_text TEXT NOT NULL,
                clean_text TEXT NOT NULL DEFAULT '',
                student_hash TEXT,
                area TEXT NOT NULL DEFAULT 'other'
                    CHECK (area IN ({_AREA_VALUES_SQL})),
                target_type TEXT NOT NULL DEFAULT 'General'
                    CHECK (target_type IN ('Faculty', 'Lab', 'Classroom', 'General')),
                entity_name TEXT NOT NULL DEFAULT 'General',
                room_number TEXT NOT NULL DEFAULT 'General',
                is_sensitive INTEGER NOT NULL DEFAULT 0,
                requires_review INTEGER NOT NULL DEFAULT 0,
                source_file TEXT NOT NULL DEFAULT '',
                reported_at TEXT NOT NULL,
                grievance_status TEXT NOT NULL DEFAULT 'Open'
                    CHECK (grievance_status IN ('Open', 'In Progress', 'Resolved')),
                outcome TEXT NOT NULL DEFAULT ''
            )
        """.format(_AREA_VALUES_SQL=_AREA_VALUES_SQL))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_submission_jobs (
                job_id TEXT PRIMARY KEY,
                student_hash TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing', 'completed', 'failed', 'skipped')),
                category_id TEXT,
                message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS category_students (
                category_id TEXT NOT NULL REFERENCES categories(category_id) ON DELETE CASCADE,
                student_hash TEXT NOT NULL,
                first_reported_at TEXT NOT NULL,
                PRIMARY KEY (category_id, student_hash)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id TEXT NOT NULL REFERENCES categories(category_id) ON DELETE CASCADE,
                old_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                changed_by TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_cat ON status_history(category_id)")
    _migrate_area_check_constraints(db_path)
    with _connect(db_path) as conn:
        complaint_columns = {row["name"] for row in conn.execute("PRAGMA table_info(complaints)").fetchall()}
        if "grievance_status" not in complaint_columns:
            conn.execute("ALTER TABLE complaints ADD COLUMN grievance_status TEXT NOT NULL DEFAULT 'Open'")
            category_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(categories)").fetchall()
            }
            if "status" in category_columns:
                conn.execute("""
                    UPDATE complaints
                    SET grievance_status = COALESCE(
                        (SELECT status FROM categories WHERE categories.category_id = complaints.category_id),
                        'Open'
                    )
                """)
        if "outcome" not in complaint_columns:
            conn.execute("ALTER TABLE complaints ADD COLUMN outcome TEXT NOT NULL DEFAULT ''")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS grievance_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
                old_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                changed_by TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_grievance_history_report ON grievance_status_history(complaint_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_categories_lookup ON categories(target_type, entity_name, room_number)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_categories_area ON categories(area)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_complaints_cat ON complaints(category_id)")


def normalize_area(value: str | None) -> str:
    raw = str(value or "").strip().casefold()
    if raw in VALID_AREAS:
        return raw
    aliases = {
        "exams": "exam",
        "examination": "exam",
        "examinations": "exam",
        "assessment": "exam",
        "grading": "exam",
        "marks": "exam",
        "infra": "infrastructure",
        "facilities": "infrastructure",
        "facility": "infrastructure",
        "lab": "infrastructure",
        "labs": "infrastructure",
        "maintenance": "infrastructure",
        "activity": "activities",
        "events": "activities",
        "event": "activities",
        "club": "activities",
        "clubs": "activities",
        "workshop": "activities",
        "workshops": "activities",
        "biometric": "attendance",
        "portal": "erp",
        "lms": "erp",
        "student portal": "erp",
    }
    return aliases.get(raw, "other")


def infer_area_from_text(text: str, target_type: str = "General") -> str:
    lower = str(text or "").casefold()
    if re.search(r"\b(attendance|biometric|marked absent|absent|proxy|shortage)\b", lower):
        return "attendance"
    if re.search(
        r"\b(exam|exams|exam timetable|ia|internal assessment|internal test|marks?|"
        r"results?|hall ticket|quiz|grade|grading|viva|mid-?sem|revaluation|rubric|"
        r"question bank|practical exam)\b",
        lower,
    ):
        return "exam"
    if re.search(
        r"\b(?:erp|portal|lms|learning management system)\b",
        lower,
    ) and re.search(
        r"\b(?:login|log in|sign in|error|fail(?:s|ed|ing)?|not working|not loading|"
        r"does not load|doesn't load|does not allow|cannot|can't|unable|incorrect|wrong|slow)\b",
        lower,
    ):
        return "erp"
    if re.search(r"\b(workshop|hackathon|seminar|club|fest|event|sports?|activit(?:y|ies)|extracurricular|guest lecture)\b", lower):
        return "activities"
    if (
        target_type in ("Lab", "Classroom")
        or re.search(
            r"\b(room|classroom|lab|laboratory|equipment|wi-?fi|internet|projector|fan|"
            r"ac|air conditioner|chair|bench|gpu|server|computer|pc|socket|power|washroom|"
            r"water|lift|light|mic|speaker|printer|whiteboard|network|software|cleanliness|"
            r"clean|dirty|waste|sanitation)\b",
            lower,
        )
    ):
        return "infrastructure"
    return "other"


def is_sensitive_complaint(target_type: str, complaint_text: str, issue_type: str = "", llm_sensitive: bool = False) -> bool:
    """Combine LLM sensitivity judgment with deterministic keyword matching."""
    if llm_sensitive:
        return True
    combined = f"{complaint_text or ''} {issue_type or ''}".casefold()
    if any(term in combined for term in _UNIVERSAL_SENSITIVE_TERMS):
        return True
    if str(target_type or "").strip().casefold() == "faculty":
        if any(term in combined for term in _FACULTY_SENSITIVE_TERMS):
            return True
    return False


def normalize_target_type(value: str | None) -> str:
    raw = str(value or "").strip().title()
    if raw in VALID_TARGET_TYPES:
        return raw
    return "General"


def _compute_rule_floor(current_floor: str, complaint_text: str | None) -> str:
    text = str(complaint_text or "").casefold()
    floor = category_manager.normalize_severity(current_floor, default="Low")
    if not text:
        return floor
    detected = "Low"
    if any(term in text for term in (
        "sparks", "spark", "fire", "smoke", "electric shock", "exposed wire",
        "ragging", "physical threat", "assault",
    )):
        detected = "Critical"
    elif any(term in text for term in (
        "leak", "flood", "unsafe", "hazard", "exam tomorrow", "viva tomorrow",
        "submission tomorrow", "deadline tomorrow",
    )):
        detected = "High"
    return max((floor, detected), key=SEVERITY_LEVELS.index)


def _compute_escalation(severity_base: str, rule_floor: str, unique_student_count: int) -> tuple[str, bool, str]:
    base = category_manager.normalize_severity(severity_base, default="Medium")
    floor = category_manager.normalize_severity(rule_floor, default="Low")
    effective_base = max((base, floor), key=SEVERITY_LEVELS.index)

    bumps = 0
    if unique_student_count >= ESCALATION_SECOND_UNIQUE:
        bumps = 2
    elif unique_student_count >= ESCALATION_FIRST_UNIQUE:
        bumps = 1

    idx = min(SEVERITY_LEVELS.index(effective_base) + bumps, len(SEVERITY_LEVELS) - 1)
    effective = SEVERITY_LEVELS[idx]
    if bumps > 0:
        reason = f"{unique_student_count} distinct students reported this issue (auto-escalated from {effective_base})"
    else:
        reason = ""
    return effective, bumps > 0, reason


def _next_category_id(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT category_id FROM categories").fetchall()
    highest = 0
    for row in rows:
        cid = str(row["category_id"] or "")
        if cid.startswith("C") and cid[1:].isdigit():
            highest = max(highest, int(cid[1:]))
    return f"C{highest + 1}"


def _row_to_category_dict(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["severity_escalated"] = bool(item.get("severity_escalated"))
    item["requires_review"] = bool(item.get("requires_review"))
    item["is_sensitive"] = bool(item.get("is_sensitive"))
    item["is_demo"] = bool(item.get("is_demo"))
    return item


# =====================================================================
# Backend-Enforced Access Rules
# =====================================================================

def can_user_access_category(user: dict | None, category: dict) -> bool:
    """
    Central authorization rule for lists, detail views, counts, and updates:
    - Students (None): cannot view any category.
    - HOD: sees everything.
    - Sensitive or awaiting review: HOD only.
    - Faculty: sees complaints about themselves and general (non-faculty) complaints.
    - Coordinator: faculty with area roles; also sees all non-sensitive reviewed complaints in those areas.
    """
    if not user:
        return False
    role = str(user.get("role") or "").strip().casefold()
    if role == "hod":
        return True
    if role != "faculty":
        return False

    if bool(category.get("is_sensitive")) or bool(category.get("requires_review")):
        return False

    target_type = str(category.get("target_type") or "General").strip()
    entity_name = data_clean.canonicalize_entity_name(str(category.get("entity_name") or "General")).casefold()
    area = normalize_area(category.get("area"))

    user_entities = {
        data_clean.canonicalize_entity_name(str(e)).casefold()
        for e in (user.get("entities") or [])
        if str(e).strip()
    }
    user_roles = {
        str(r).strip().casefold()
        for r in (user.get("roles") or [])
        if str(r).strip()
    }

    if target_type != "Faculty":
        return True
    if entity_name in user_entities:
        return True
    if area in user_roles:
        return True
    return False


def _matches_faculty_tab(user: dict, category: dict, tab: str | None) -> bool:
    if not tab or tab == "all":
        return True
    target_type = str(category.get("target_type") or "General").strip()
    entity_name = data_clean.canonicalize_entity_name(str(category.get("entity_name") or "General")).casefold()
    area = normalize_area(category.get("area"))
    user_entities = {
        data_clean.canonicalize_entity_name(str(e)).casefold()
        for e in (user.get("entities") or [])
        if str(e).strip()
    }
    user_roles = {
        str(r).strip().casefold()
        for r in (user.get("roles") or [])
        if str(r).strip()
    }

    if tab == "about_me":
        return target_type == "Faculty" and entity_name in user_entities
    if tab == "general":
        return target_type != "Faculty"
    if tab.startswith("role:"):
        role_area = tab.split(":", 1)[1].strip().casefold()
        return role_area in user_roles and area == role_area
    if tab in COORDINATOR_ROLES:
        return tab in user_roles and area == tab
    return False


def list_categories_for_user(
    user: dict | None,
    tab: str | None = None,
    area: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    search: str | None = None,
    review_only: bool = False,
    db_path: str | None = None,
) -> list[dict]:
    if not user:
        return []
    initialize(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM categories
            ORDER BY
                CASE severity
                    WHEN 'Critical' THEN 0
                    WHEN 'High' THEN 1
                    WHEN 'Medium' THEN 2
                    ELSE 3
                END,
                unique_student_count DESC,
                updated_at DESC,
                complaint_count DESC
            """
        ).fetchall()
        status_counts = {
            row["category_id"]: {"Open": int(row["open_count"]), "In Progress": int(row["progress_count"]), "Resolved": int(row["resolved_count"])}
            for row in conn.execute("""
                SELECT category_id,
                       SUM(CASE WHEN grievance_status = 'Open' THEN 1 ELSE 0 END) AS open_count,
                       SUM(CASE WHEN grievance_status = 'In Progress' THEN 1 ELSE 0 END) AS progress_count,
                       SUM(CASE WHEN grievance_status = 'Resolved' THEN 1 ELSE 0 END) AS resolved_count
                FROM complaints GROUP BY category_id
            """).fetchall()
        }

    results = []
    search_q = str(search or "").strip().casefold()
    matching_report_ids = set()
    if search_q:
        with _connect(db_path) as conn:
            matching_report_ids = {
                row["category_id"]
                for row in conn.execute(
                    """
                    SELECT DISTINCT category_id
                    FROM complaints
                    WHERE instr(lower(raw_text), lower(?)) > 0
                       OR instr(lower(clean_text), lower(?)) > 0
                    """,
                    (search_q, search_q),
                ).fetchall()
            }
    for row in rows:
        cat = _row_to_category_dict(row)
        counts = status_counts.get(cat["category_id"], {"Open": 0, "In Progress": 0, "Resolved": 0})
        cat["status_counts"] = counts
        cat["open_count"] = counts["Open"]
        cat["in_progress_count"] = counts["In Progress"]
        cat["resolved_count"] = counts["Resolved"]
        cat["status"] = _aggregate_grievance_status(counts, fallback=cat["status"])
        if not can_user_access_category(user, cat):
            continue
        if review_only and not (cat["requires_review"] or cat["is_sensitive"]):
            continue
        if user.get("role") == "faculty" and not _matches_faculty_tab(user, cat, tab):
            continue
        if area and normalize_area(area) != cat["area"]:
            continue
        if status:
            has_reports = sum(counts.values()) > 0
            if has_reports and counts.get(status, 0) == 0:
                continue
            if not has_reports and status != cat["status"]:
                continue
        if severity and severity != cat["severity"]:
            continue
        if search_q:
            haystack = " ".join([
                cat["category_id"],
                cat["category_name"],
                cat["issue_type"],
                cat["entity_name"],
                cat["room_number"],
                cat["description"],
            ]).casefold()
            if search_q not in haystack and cat["category_id"] not in matching_report_ids:
                continue
        results.append(cat)
    return results


def _faculty_key(value: str) -> str:
    canonical = data_clean.canonicalize_entity_name(str(value or "").strip())
    return re.sub(r"[^a-z0-9]+", " ", canonical.casefold()).strip()


def _new_faculty_entry(name: str) -> dict:
    return {
        "id": _faculty_key(name),
        "name": name,
        "usernames": set(),
        "roles": set(),
        "counts": {"Open": 0, "In Progress": 0, "Resolved": 0},
    }


def list_hod_faculty(users: list[dict] | None = None, db_path: str | None = None) -> list[dict]:
    """Combine configured faculty entities and faculty accounts without duplicate names."""
    entries = {}
    configured = data_clean.load_entities_config().get("faculty", {})
    for name in configured:
        key = _faculty_key(name)
        if key:
            entries.setdefault(key, _new_faculty_entry(str(name)))

    for user in auth.list_users() if users is None else users:
        if str(user.get("role") or "").casefold() != "faculty":
            continue
        assigned_entities = [
            data_clean.canonicalize_entity_name(str(entity).strip())
            for entity in (user.get("entities") or [])
            if str(entity).strip()
        ]
        if not assigned_entities:
            assigned_entities = [str(user.get("username") or "").strip()]
        for name in assigned_entities:
            key = _faculty_key(name)
            if not key:
                continue
            entry = entries.setdefault(key, _new_faculty_entry(name))
            entry["usernames"].add(str(user.get("username") or ""))
            entry["roles"].update(str(role).strip().casefold() for role in user.get("roles") or [])

    categories = list_categories_for_user({"role": "hod"}, db_path=db_path)
    for category in categories:
        if str(category.get("target_type") or "").casefold() != "faculty":
            continue
        key = _faculty_key(category.get("entity_name"))
        entry = entries.get(key)
        if entry is not None:
            status_counts = category.get("status_counts") or {}
            if sum(status_counts.values()):
                for status_value in entry["counts"]:
                    entry["counts"][status_value] += int(status_counts.get(status_value, 0))
            elif category.get("status") in entry["counts"]:
                entry["counts"][category["status"]] += int(category.get("complaint_count") or 1)

    result = []
    for key, entry in entries.items():
        counts = entry["counts"]
        result.append({
            "id": key,
            "name": entry["name"],
            "usernames": sorted(entry["usernames"], key=str.casefold),
            "roles": [role for role in COORDINATOR_ROLES if role in entry["roles"]],
            "counts": counts,
            "unresolved_count": counts["Open"] + counts["In Progress"],
        })
    return sorted(result, key=lambda person: (-person["unresolved_count"], person["name"].casefold()))


def get_hod_faculty_detail(
    faculty_id: str,
    users: list[dict] | None = None,
    search: str | None = None,
    db_path: str | None = None,
) -> dict | None:
    """Return separate HOD-only complaint lists about a faculty member and handled by their roles."""
    faculty = next(
        (item for item in list_hod_faculty(users=users, db_path=db_path) if item["id"] == _faculty_key(faculty_id)),
        None,
    )
    if faculty is None:
        return None

    categories = list_categories_for_user({"role": "hod"}, search=search, db_path=db_path)
    about = [
        item for item in categories
        if str(item.get("target_type") or "").casefold() == "faculty"
        and _faculty_key(item.get("entity_name")) == faculty["id"]
    ]
    about_ids = {item["category_id"] for item in about}
    coordinator_roles = set(faculty["roles"])
    handled = [
        item for item in categories
        if str(item.get("area") or "").casefold() in coordinator_roles
        and item["category_id"] not in about_ids
    ]

    def newest_first(items):
        return sorted(items, key=lambda item: (item.get("created_at") or "", item.get("category_id") or ""), reverse=True)

    return {
        "faculty": faculty,
        "about": newest_first(about),
        "handled_as_coordinator": newest_first(handled),
    }


def get_status_counts_for_user(
    user: dict | None,
    tab: str | None = None,
    db_path: str | None = None,
) -> dict:
    items = list_categories_for_user(user, tab=tab, db_path=db_path)
    total_complaints = sum(int(item.get("complaint_count") or 0) for item in items)
    counts = {"Open": 0, "In Progress": 0, "Resolved": 0, "total": total_complaints, "total_complaints": total_complaints, "total_categories": len(items)}
    for item in items:
        status_counts = item.get("status_counts") or {}
        if sum(status_counts.values()):
            for status_value in VALID_STATUSES:
                counts[status_value] += int(status_counts.get(status_value, 0))
        elif item.get("status") in VALID_STATUSES:
            counts[item["status"]] += int(item.get("complaint_count") or 1)
    return counts


def get_category_detail_for_user(
    user: dict | None,
    category_id: str,
    db_path: str | None = None,
) -> dict | None:
    if not user:
        raise PermissionError("Authentication required.")
    initialize(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM categories WHERE category_id = ?", (category_id,)).fetchone()
        if row is None:
            return None
        cat = _row_to_category_dict(row)
        if not can_user_access_category(user, cat):
            raise PermissionError("You do not have access to this complaint.")

        if str(user.get("role")).casefold() == "hod":
            complaint_rows = conn.execute(
                "SELECT id, external_id, category_id, raw_text, clean_text, area, target_type, entity_name, room_number, is_sensitive, requires_review, source_file, reported_at, grievance_status, outcome "
                "FROM complaints WHERE category_id = ? ORDER BY id DESC",
                (category_id,),
            ).fetchall()
        else:
            complaint_rows = conn.execute(
                "SELECT id, external_id, category_id, raw_text, clean_text, area, target_type, entity_name, room_number, is_sensitive, requires_review, source_file, reported_at, grievance_status, outcome "
                "FROM complaints WHERE category_id = ? AND is_sensitive = 0 AND requires_review = 0 ORDER BY id DESC",
                (category_id,),
            ).fetchall()

        history_rows = conn.execute(
            "SELECT id, old_status, new_status, note, changed_by, changed_at "
            "FROM status_history WHERE category_id = ? ORDER BY id DESC",
            (category_id,),
        ).fetchall()
        complaint_history = {
            int(r["id"]): [dict(h) for h in conn.execute(
                "SELECT id, old_status, new_status, note, changed_by, changed_at "
                "FROM grievance_status_history WHERE complaint_id = ? ORDER BY id DESC",
                (r["id"],),
            ).fetchall()]
            for r in complaint_rows
        }
        counts = {"Open": 0, "In Progress": 0, "Resolved": 0}
        for r in conn.execute("SELECT grievance_status, COUNT(*) AS n FROM complaints WHERE category_id = ? GROUP BY grievance_status", (category_id,)).fetchall():
            counts[r["grievance_status"]] = int(r["n"])
        cat["status_counts"] = counts
        cat["open_count"] = counts["Open"]
        cat["in_progress_count"] = counts["In Progress"]
        cat["resolved_count"] = counts["Resolved"]
        cat["status"] = _aggregate_grievance_status(counts, fallback=cat["status"])

    return {
        "category": cat,
        "complaints": [
            {
                **dict(r),
                "grievance_id": f"G-{int(r['id']):06d}",
                "status": r["grievance_status"],
                "status_history": complaint_history[int(r["id"])],
                "is_sensitive": bool(r["is_sensitive"]),
                "requires_review": bool(r["requires_review"]),
            }
            for r in complaint_rows
        ],
        "status_history": [],
        "legacy_status_history": [dict(h) for h in history_rows],
    }


def update_category_status_for_user(
    user: dict | None,
    category_id: str,
    new_status: str,
    note: str = "",
    db_path: str | None = None,
) -> dict | None:
    if not user:
        raise PermissionError("Authentication required.")
    initialize(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM categories WHERE category_id = ?", (category_id,)).fetchone()
        if row is None:
            return None
        if not can_user_access_category(user, _row_to_category_dict(row)):
            raise PermissionError("You do not have permission to update this complaint.")
    raise ValueError("Category status is an aggregate. Update an individual grievance instead.")


def _aggregate_grievance_status(counts: dict, fallback: str = "Open") -> str:
    total = sum(int(counts.get(status, 0)) for status in VALID_STATUSES)
    if total == 0:
        return fallback if fallback in VALID_STATUSES else "Open"
    if int(counts.get("Resolved", 0)) == total:
        return "Resolved"
    if int(counts.get("In Progress", 0)):
        return "In Progress"
    return "Open"


def update_grievance_status_for_user(
    user: dict | None,
    complaint_id: int,
    new_status: str,
    note: str = "",
    outcome: str = "",
    db_path: str | None = None,
) -> dict | None:
    if not user:
        raise PermissionError("Authentication required.")
    if new_status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{new_status}'. Allowed: {', '.join(VALID_STATUSES)}")
    clean_note = str(note or "").strip()[:500]
    clean_outcome = str(outcome or "").strip()[:1000]
    now = datetime.now().isoformat(timespec="seconds")
    initialize(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("""
            SELECT c.*, cat.* FROM complaints c
            JOIN categories cat ON cat.category_id = c.category_id
            WHERE c.id = ?
        """, (int(complaint_id),)).fetchone()
        if row is None:
            return None
        category = _row_to_category_dict(row)
        if not can_user_access_category(user, category):
            raise PermissionError("You do not have permission to update this grievance.")
        old_status = row["grievance_status"]
        saved_outcome = clean_outcome or str(row["outcome"] or "")
        if new_status == "Resolved" and not (saved_outcome or clean_note):
            raise ValueError("Add a short resolution explanation before resolving this grievance.")
        conn.execute("UPDATE complaints SET grievance_status = ?, outcome = ? WHERE id = ?", (new_status, saved_outcome, int(complaint_id)))
        if old_status != new_status or clean_note or clean_outcome:
            conn.execute("""
                INSERT INTO grievance_status_history (complaint_id, old_status, new_status, note, changed_by, changed_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (int(complaint_id), old_status, new_status, clean_note or clean_outcome, user["username"], now))
        counts = {"Open": 0, "In Progress": 0, "Resolved": 0}
        for count_row in conn.execute("SELECT grievance_status, COUNT(*) AS n FROM complaints WHERE category_id = ? GROUP BY grievance_status", (row["category_id"],)).fetchall():
            counts[count_row["grievance_status"]] = int(count_row["n"])
        aggregate_status = _aggregate_grievance_status(counts)
        conn.execute("UPDATE categories SET status = ?, updated_at = ? WHERE category_id = ?", (aggregate_status, now, row["category_id"]))
        updated = conn.execute("SELECT id, category_id, grievance_status, outcome, reported_at, raw_text FROM complaints WHERE id = ?", (int(complaint_id),)).fetchone()
        result = dict(updated)
        result["grievance_id"] = f"G-{int(complaint_id):06d}"
        result["status"] = result.pop("grievance_status")
        result["category_status"] = aggregate_status
        return result


def resolve_review_item_for_hod(
    user: dict | None,
    category_id: str,
    category_name: str,
    issue_type: str,
    area: str,
    target_type: str,
    entity_name: str,
    room_number: str,
    keep_sensitive: bool = False,
    db_path: str | None = None,
) -> dict | None:
    if not user or str(user.get("role")).casefold() != "hod":
        raise PermissionError("Only the HOD can resolve the review queue.")
    if not category_name.strip() or not issue_type.strip() or not entity_name.strip():
        raise ValueError("Title, issue type, and entity name are required.")
    if "needs review" in issue_type.casefold() or "unclear complaint" in issue_type.casefold():
        raise ValueError("Replace the unclear issue type with a specific issue before approving.")

    clean_area = normalize_area(area)
    clean_target = normalize_target_type(target_type)
    clean_entity = data_clean.canonicalize_entity_name(entity_name.strip())
    clean_room = room_number.strip() or "General"
    now = datetime.now().isoformat(timespec="seconds")

    initialize(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM categories WHERE category_id = ?", (category_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            """
            UPDATE categories
            SET category_name = ?,
                issue_type = ?,
                area = ?,
                target_type = ?,
                entity_name = ?,
                room_number = ?,
                requires_review = 0,
                is_sensitive = ?,
                reviewed_at = ?,
                reviewed_by = ?,
                updated_at = ?
            WHERE category_id = ?
            """,
            (
                category_name.strip(),
                issue_type.strip(),
                clean_area,
                clean_target,
                clean_entity,
                clean_room,
                int(bool(keep_sensitive)),
                now,
                user["username"],
                now,
                category_id,
            ),
        )
        conn.execute(
            """
            UPDATE complaints
            SET area = ?, target_type = ?, entity_name = ?, room_number = ?,
                requires_review = 0, is_sensitive = ?
            WHERE category_id = ?
            """,
            (clean_area, clean_target, clean_entity, clean_room, int(bool(keep_sensitive)), category_id),
        )
        updated = conn.execute("SELECT * FROM categories WHERE category_id = ?", (category_id,)).fetchone()
        return _row_to_category_dict(updated)


# =====================================================================
# Classification Storage Helpers
# =====================================================================

def find_matching_candidates(
    target_type: str,
    entity_name: str,
    room_number: str,
    db_path: str | None = None,
) -> list[dict]:
    """
    Return ONLY non-sensitive, reviewed, non-demo categories sharing the exact
    same target_type, entity_name, and room_number.
    """
    initialize(db_path)
    clean_target = normalize_target_type(target_type)
    clean_entity = data_clean.canonicalize_entity_name(str(entity_name or "General").strip())
    clean_room = str(room_number or "General").strip()

    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT category_id, category_name, issue_type, area, target_type, entity_name, room_number, description
            FROM categories
            WHERE LOWER(target_type) = LOWER(?)
              AND LOWER(entity_name) = LOWER(?)
              AND LOWER(room_number) = LOWER(?)
              AND requires_review = 0
              AND is_sensitive = 0
              AND is_demo = 0
            ORDER BY complaint_count DESC, updated_at DESC
            """,
            (clean_target, clean_entity, clean_room),
        ).fetchall()
    return [dict(r) for r in rows]


def record_classified_complaint(
    *,
    raw_text: str,
    clean_text: str,
    external_id: str | None = None,
    student_id: str | None = None,
    matched_category_id: str | None = None,
    category_name: str = "",
    issue_type: str = "",
    area: str = "other",
    target_type: str = "General",
    entity_name: str = "General",
    room_number: str = "General",
    description: str = "",
    severity: str = "Medium",
    severity_source: str = "llm",
    urgency_reason: str = "",
    recommended_owner: str = "",
    requires_review: bool = False,
    is_sensitive: bool = False,
    is_demo: bool = False,
    source_file: str = "",
    db_path: str | None = None,
) -> dict:
    """Persist a classified complaint (either matching a verified category or creating a new one)."""
    initialize(db_path)
    now = datetime.now().isoformat(timespec="seconds")
    clean_area = normalize_area(area)
    clean_target = normalize_target_type(target_type)
    clean_entity = data_clean.canonicalize_entity_name(str(entity_name or "General").strip()) or "General"
    clean_room = str(room_number or "General").strip() or "General"
    student_hash = category_manager._clean_student_id(student_id)

    # Sensitive or uncertain complaints must go to HOD review and never auto-merge.
    effective_sensitive = bool(is_sensitive)
    effective_review = bool(requires_review) or effective_sensitive

    with _connect(db_path) as conn:
        matched_row = None
        if matched_category_id and not effective_review:
            candidate = conn.execute(
                "SELECT * FROM categories WHERE category_id = ?",
                (matched_category_id,),
            ).fetchone()
            if candidate is not None:
                cand_dict = _row_to_category_dict(candidate)
                same_identity = (
                    cand_dict["target_type"].casefold() == clean_target.casefold()
                    and data_clean.canonicalize_entity_name(cand_dict["entity_name"]).casefold() == clean_entity.casefold()
                    and cand_dict["room_number"].strip().casefold() == clean_room.casefold()
                )
                if (
                    same_identity
                    and not cand_dict["requires_review"]
                    and not cand_dict["is_sensitive"]
                    and not cand_dict["is_demo"]
                ):
                    matched_row = cand_dict

        created = False
        if matched_row is not None:
            cat_id = matched_row["category_id"]
            if student_hash:
                conn.execute(
                    "INSERT OR IGNORE INTO category_students (category_id, student_hash, first_reported_at) VALUES (?, ?, ?)",
                    (cat_id, student_hash, now),
                )
            unique_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM category_students WHERE category_id = ?",
                    (cat_id,),
                ).fetchone()[0]
            )
            new_count = int(matched_row["complaint_count"] or 0) + 1
            new_floor = _compute_rule_floor(matched_row["severity_rule_floor"], raw_text)
            effective_sev, escalated, esc_reason = _compute_escalation(
                matched_row["severity_base"], new_floor, unique_count
            )
            conn.execute(
                """
                UPDATE categories
                SET complaint_count = ?,
                    unique_student_count = ?,
                    severity_rule_floor = ?,
                    severity = ?,
                    severity_escalated = ?,
                    severity_escalation_reason = ?,
                    updated_at = ?
                WHERE category_id = ?
                """,
                (new_count, unique_count, new_floor, effective_sev, int(escalated), esc_reason, now, cat_id),
            )
        else:
            created = True
            cat_id = _next_category_id(conn)
            formatted_name = (category_name or issue_type or f"Issue in {clean_room}").strip()
            if clean_room != "General" and clean_room.lower() not in formatted_name.lower():
                formatted_name = f"{formatted_name} - {clean_room}"
            clean_issue = (issue_type or formatted_name).strip()
            sev_base = category_manager.normalize_severity(severity, default="Medium")
            rule_floor = _compute_rule_floor("Low", raw_text)
            unique_count = 1 if student_hash else 0
            effective_sev, escalated, esc_reason = _compute_escalation(sev_base, rule_floor, unique_count)

            conn.execute(
                """
                INSERT INTO categories (
                    category_id, category_name, issue_type, area, target_type, entity_name, room_number,
                    description, status, complaint_count, unique_student_count,
                    severity_base, severity_rule_floor, severity, severity_source,
                    severity_escalated, severity_escalation_reason, urgency_reason, recommended_owner,
                    requires_review, is_sensitive, is_demo, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Open', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cat_id,
                    formatted_name,
                    clean_issue,
                    clean_area,
                    clean_target,
                    clean_entity,
                    clean_room,
                    description.strip(),
                    unique_count,
                    sev_base,
                    rule_floor,
                    effective_sev,
                    str(severity_source or "llm").strip(),
                    int(escalated),
                    esc_reason,
                    str(urgency_reason or "").strip(),
                    str(recommended_owner or "").strip(),
                    int(effective_review),
                    int(effective_sensitive),
                    int(bool(is_demo)),
                    now,
                    now,
                ),
            )
            if student_hash:
                conn.execute(
                    "INSERT OR IGNORE INTO category_students (category_id, student_hash, first_reported_at) VALUES (?, ?, ?)",
                    (cat_id, student_hash, now),
                )

        conn.execute(
            """
            INSERT INTO complaints (
                external_id, category_id, raw_text, clean_text, student_hash,
                area, target_type, entity_name, room_number,
                is_sensitive, requires_review, source_file, reported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                external_id,
                cat_id,
                str(raw_text).strip(),
                str(clean_text or "").strip(),
                student_hash,
                clean_area,
                clean_target,
                clean_entity,
                clean_room,
                int(effective_sensitive),
                int(effective_review),
                source_file,
                now,
            ),
        )
        counts = {"Open": 0, "In Progress": 0, "Resolved": 0}
        for count_row in conn.execute("SELECT grievance_status, COUNT(*) AS n FROM complaints WHERE category_id = ? GROUP BY grievance_status", (cat_id,)).fetchall():
            counts[count_row["grievance_status"]] = int(count_row["n"])
        conn.execute("UPDATE categories SET status = ? WHERE category_id = ?", (_aggregate_grievance_status(counts), cat_id))
        cat_row = conn.execute("SELECT * FROM categories WHERE category_id = ?", (cat_id,)).fetchone()
        result = _row_to_category_dict(cat_row)
        result["created"] = created
        return result


def reset_complaints_db(db_path: str | None = None) -> None:
    target = resolve_db_path(db_path)
    if os.path.exists(target):
        os.remove(target)
    initialize(target)


# =====================================================================
# JSON Registry Migration
# =====================================================================

def migrate_json_registry(
    json_path: str = category_manager.REGISTRY_FILE,
    db_path: str | None = None,
) -> dict:
    """Idempotently import categories, examples, hashed student IDs, and status audit from JSON into SQLite."""
    initialize(db_path)
    if not os.path.exists(json_path):
        return {"migrated": 0, "skipped": 0}

    registry = category_manager.load_registry(json_path)
    if not isinstance(registry, dict) or not registry:
        return {"migrated": 0, "skipped": 0}

    migrated = 0
    skipped = 0
    now = datetime.now().isoformat(timespec="seconds")

    with _connect(db_path) as conn:
        for cat_id, info in registry.items():
            if not isinstance(info, dict):
                continue
            exists = conn.execute(
                "SELECT 1 FROM categories WHERE category_id = ?",
                (cat_id,),
            ).fetchone()
            if exists:
                skipped += 1
                continue

            target_type = normalize_target_type(info.get("target_type"))
            entity_name = data_clean.canonicalize_entity_name(str(info.get("entity_name") or "General").strip()) or "General"
            room_number = str(info.get("room_number") or "General").strip() or "General"
            issue_type = str(info.get("issue_type") or info.get("category_name") or "").strip()
            category_name = str(info.get("category_name") or issue_type or cat_id).strip()
            description = str(info.get("description") or "").strip()
            area = normalize_area(info.get("area")) if info.get("area") else infer_area_from_text(
                f"{category_name} {issue_type} {description}", target_type
            )

            examples = [str(e).strip() for e in (info.get("example_complaints") or []) if str(e).strip()]
            sensitive = bool(info.get("is_sensitive")) or any(
                is_sensitive_complaint(target_type, ex, issue_type) for ex in ([category_name] + examples)
            )
            req_review = bool(info.get("requires_review")) or sensitive
            status = info.get("status") if info.get("status") in VALID_STATUSES else "Open"

            report_log = [str(x) for x in (info.get("report_log") or []) if str(x).strip()]
            created_at = min(report_log) if report_log else now
            updated_at = max(report_log) if report_log else now

            student_hashes = [str(s).strip() for s in (info.get("unique_students") or []) if str(s).strip()]
            unique_count = int(info.get("unique_student_count") or len(student_hashes) or 0)
            sev_base = category_manager.normalize_severity(info.get("severity_base") or info.get("severity"))
            rule_floor = category_manager.normalize_severity(info.get("severity_rule_floor"), default="Low")
            effective_sev, escalated, esc_reason = _compute_escalation(sev_base, rule_floor, unique_count)

            conn.execute(
                """
                INSERT INTO categories (
                    category_id, category_name, issue_type, area, target_type, entity_name, room_number,
                    description, status, complaint_count, unique_student_count,
                    severity_base, severity_rule_floor, severity, severity_source,
                    severity_escalated, severity_escalation_reason, urgency_reason, recommended_owner,
                    requires_review, is_sensitive, is_demo, reviewed_at, reviewed_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cat_id,
                    category_name,
                    issue_type,
                    area,
                    target_type,
                    entity_name,
                    room_number,
                    description,
                    status,
                    int(info.get("complaint_count") or len(examples) or 1),
                    unique_count,
                    sev_base,
                    rule_floor,
                    effective_sev,
                    str(info.get("severity_source") or "llm").strip(),
                    int(escalated),
                    esc_reason,
                    str(info.get("urgency_reason") or "").strip(),
                    str(info.get("recommended_owner") or "").strip(),
                    int(req_review),
                    int(sensitive),
                    int(bool(info.get("is_demo"))),
                    info.get("reviewed_at"),
                    info.get("reviewed_by"),
                    created_at,
                    updated_at,
                ),
            )

            for sh in student_hashes:
                conn.execute(
                    "INSERT OR IGNORE INTO category_students (category_id, student_hash, first_reported_at) VALUES (?, ?, ?)",
                    (cat_id, sh, created_at),
                )

            for idx, ex in enumerate(examples):
                rep_time = report_log[idx] if idx < len(report_log) else updated_at
                conn.execute(
                    """
                    INSERT INTO complaints (
                        external_id, category_id, raw_text, clean_text, student_hash,
                        area, target_type, entity_name, room_number,
                        is_sensitive, requires_review, source_file, reported_at,
                        grievance_status, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                    """,
                    (
                        f"MIG-{cat_id}-{idx + 1}",
                        cat_id,
                        ex,
                        data_clean.clean_text(ex) or ex,
                        None,
                        area,
                        target_type,
                        entity_name,
                        room_number,
                        int(sensitive),
                        int(req_review),
                        "category_registry.json",
                        rep_time,
                        status,
                    ),
                )

            for audit in info.get("status_audit") or []:
                if not isinstance(audit, dict):
                    continue
                conn.execute(
                    """
                    INSERT INTO status_history (category_id, old_status, new_status, note, changed_by, changed_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cat_id,
                        str(audit.get("old_status") or "Open"),
                        str(audit.get("new_status") or status),
                        str(audit.get("note") or ""),
                        str(audit.get("actor") or "migrated"),
                        str(audit.get("changed_at") or updated_at),
                    ),
                )
            migrated += 1

    return {"migrated": migrated, "skipped": skipped}


if __name__ == "__main__":
    summary = migrate_json_registry()
    print(f"SQLite initialized at {resolve_db_path()}. Migration summary: {summary}")
