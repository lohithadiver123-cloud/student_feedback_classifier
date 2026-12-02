"""
category_manager.py
Manages category IDs, multi-dimensional metadata (Entity, Location, Issue Type, Status),
JSON persistence, complaint counts, and severity.

Severity is assigned by the LLM when a category is created (stored as `severity_base`)
and may be escalated upward by the backend volume rule when many reports arrive in a
short window (stored as the effective `severity`).
"""

import json
import os
import hashlib
import hmac
import secrets
import re
from datetime import datetime, timedelta


REGISTRY_FILE = "category_registry.json"

SEVERITY_LEVELS = ["Low", "Medium", "High", "Critical"]
SEVERITY_WEIGHTS = {"Low": 1, "Medium": 2, "High": 3, "Critical": 4}

# Escalate by distinct reporters so bulk rows or duplicate reports cannot raise severity.
ESCALATION_WINDOW_DAYS = int(os.getenv("ESCALATION_WINDOW_DAYS", "7"))
ESCALATION_FIRST_UNIQUE = int(os.getenv("ESCALATION_FIRST_UNIQUE", "3"))
ESCALATION_SECOND_UNIQUE = int(os.getenv("ESCALATION_SECOND_UNIQUE", "6"))

MAX_REPORT_LOG = 200
MAX_UNIQUE_STUDENTS = 1000
ISSUE_TYPE_SIMILARITY_THRESHOLD = float(os.getenv("ISSUE_TYPE_SIMILARITY_THRESHOLD", "0.76"))
_HMAC_KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".student_hmac_key")
_HMAC_KEY = None


def _student_hmac_key() -> bytes:
    """Load a stable local HMAC key, creating a private ignored key file if needed."""
    global _HMAC_KEY
    if _HMAC_KEY is not None:
        return _HMAC_KEY
    configured = os.getenv("STUDENT_ID_HMAC_KEY")
    if configured:
        _HMAC_KEY = configured.encode("utf-8")
        return _HMAC_KEY
    try:
        with open(_HMAC_KEY_FILE, "rb") as key_file:
            _HMAC_KEY = key_file.read()
    except FileNotFoundError:
        _HMAC_KEY = secrets.token_bytes(32)
        try:
            with open(_HMAC_KEY_FILE, "xb") as key_file:
                key_file.write(_HMAC_KEY)
        except FileExistsError:
            with open(_HMAC_KEY_FILE, "rb") as key_file:
                _HMAC_KEY = key_file.read()
    if len(_HMAC_KEY) < 32:
        raise ValueError("STUDENT_ID_HMAC_KEY or .student_hmac_key must contain at least 32 bytes.")
    return _HMAC_KEY


def hash_student_id(value: str) -> str:
    """Return a stable keyed digest; raw student identifiers are never persisted."""
    normalized = str(value).strip().casefold()
    return hmac.new(_student_hmac_key(), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def normalize_registry_entities(registry: dict) -> bool:
    """Canonicalize only configured aliases in existing registry rows and display names."""
    import data_clean
    changed = False
    for info in registry.values():
        if not isinstance(info, dict):
            continue
        old_name = str(info.get("entity_name") or "").strip()
        canonical = data_clean.canonicalize_entity_name(old_name)
        if canonical and canonical != old_name:
            info["entity_name"] = canonical
            category_name = str(info.get("category_name") or "")
            if old_name:
                info["category_name"] = re.sub(re.escape(old_name), canonical, category_name, flags=re.I)
                issue_type = str(info.get("issue_type") or "")
                info["issue_type"] = re.sub(re.escape(old_name), canonical, issue_type, flags=re.I)
            changed = True
    return changed


def issue_types_compatible(left: str, right: str) -> bool:
    """Require a strong issue-label match before two categories can be combined."""
    clean_left = re.sub(r"[^a-z0-9]+", " ", str(left or "").casefold()).strip()
    clean_right = re.sub(r"[^a-z0-9]+", " ", str(right or "").casefold()).strip()
    if not clean_left or not clean_right:
        return False
    if clean_left == clean_right:
        return True
    try:
        import numpy as np
        import embeddings
        vectors = embeddings.generate_embeddings([clean_left, clean_right])
        similarity = float(np.dot(vectors[0], vectors[1]))
        return similarity >= ISSUE_TYPE_SIMILARITY_THRESHOLD
    except Exception as exc:
        print(f"[Match Safety] Could not compare issue labels ({exc}); requiring exact text.")
        return False


def requires_sensitive_review(target_type: str, complaint_text: str, issue_type: str = "") -> bool:
    """Require a human gate for allegations where a false attribution could harm someone."""
    if str(target_type or "").strip().casefold() != "faculty":
        return False
    text = f"{complaint_text or ''} {issue_type or ''}".casefold()
    sensitive_terms = (
        "conduct", "politic", "joke", "sentiment", "harass", "discriminat",
        "bias", "insult", "abuse", "sexual", "relig", "threat", "humiliat",
    )
    return any(term in text for term in sensitive_terms)


def category_match_is_safe(
    registry: dict, category_id: str, room_number: str, entity_name: str,
    target_type: str, issue_type: str, index, metadata: dict, query_embedding,
    text_threshold: float = 0.68,
) -> bool:
    """Fail-closed validation before attaching a complaint to an existing category."""
    info = registry.get(category_id)
    if not isinstance(info, dict) or info.get("requires_review") or info.get("is_demo"):
        return False
    import data_clean
    expected_entity = data_clean.canonicalize_entity_name(entity_name)
    stored_entity = data_clean.canonicalize_entity_name(info.get("entity_name", "General"))
    if str(info.get("room_number", "General")).strip().casefold() != str(room_number or "General").strip().casefold():
        return False
    if str(stored_entity).strip().casefold() != str(expected_entity).strip().casefold():
        return False
    if str(info.get("target_type", "General")).strip().casefold() != str(target_type or "General").strip().casefold():
        return False
    if not issue_types_compatible(issue_type, info.get("issue_type") or info.get("category_name", "")):
        return False
    similarity = vector_store_similarity(index, metadata, query_embedding, category_id, room_number, stored_entity)
    return similarity is not None and similarity >= text_threshold


def vector_store_similarity(index, metadata, query_embedding, category_id, room_number, entity_name):
    import vector_store
    return vector_store.category_similarity(
        index, metadata, query_embedding, category_id,
        room_number=room_number, entity_name=entity_name,
    )


def load_registry(filepath: str = REGISTRY_FILE) -> dict:
    """
    Loads category registry from a JSON file.
    If the file does not exist, returns an empty dictionary.
    """
    if not os.path.exists(filepath):
        return {}

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            registry = json.load(f)
        changed = False
        if isinstance(registry, dict):
            for info in registry.values():
                if not isinstance(info, dict) or info.get("student_ids_hmac"):
                    continue
                raw_ids = info.get("unique_students", []) or []
                info["unique_students"] = sorted({
                    hash_student_id(value) for value in raw_ids
                    if _clean_student_id_placeholder(value)
                })
                info["unique_student_count"] = len(info["unique_students"])
                info["student_ids_hmac"] = True
                changed = True
        if changed:
            save_registry(registry, filepath)
        return registry
    except Exception as e:
        print(f"[Warning] Could not load registry from {filepath}: {e}. Starting fresh.")
        return {}


def save_registry(registry: dict, filepath: str = REGISTRY_FILE) -> None:
    """
    Saves the category registry to a JSON file.
    """
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(registry, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[Error] Failed to save category registry to {filepath}: {e}")


def get_next_category_id(registry: dict) -> str:
    """
    Generates a unique category ID like C1, C2, C3.
    Extracts the highest existing number and increments it by 1.
    """
    highest = 0
    for cat_id in registry.keys():
        if cat_id.startswith("C") and cat_id[1:].isdigit():
            val = int(cat_id[1:])
            if val > highest:
                highest = val
    return f"C{highest + 1}"


# =====================================================================
# Severity Helpers
# =====================================================================

def normalize_severity(value, default: str = "Medium") -> str:
    """Normalizes any LLM output ("high", "P1", ...) into a known severity level."""
    text = str(value or "").strip().title()
    if text in SEVERITY_LEVELS:
        return text
    aliases = {
        "Urgent": "Critical",
        "P0": "Critical",
        "P1": "High",
        "P2": "Medium",
        "P3": "Low",
        "Minor": "Low",
        "Moderate": "Medium",
        "Severe": "Critical",
        "Blocker": "Critical",
    }
    if text in aliases:
        return aliases[text]
    if text:
        print(f"[Severity Warning] Unknown severity {value!r}; using {default}.")
    return default


def severity_weight(severity: str) -> int:
    """Maps a severity label to its dashboard impact weight."""
    return SEVERITY_WEIGHTS.get(normalize_severity(severity), 2)


def _parse_report_date(value) -> datetime | None:
    """Parses an ISO date/datetime string from the report log. Returns None if unusable."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None


def _clean_student_id(value) -> str | None:
    """Normalizes a student identifier; returns None for missing/placeholder values."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "null", "na", "n/a"):
        return None
    return hash_student_id(text)


def _clean_student_id_placeholder(value) -> bool:
    """Check legacy stored identifiers for blanks without hashing twice."""
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "nan", "none", "null", "na", "n/a")


def get_unique_student_count(category: dict) -> int:
    """
    Number of distinct students behind a category (falls back to 0 for legacy data).
    This is the HOD's primary prioritisation signal.
    """
    stored = category.get("unique_student_count")
    if stored is None:
        return len(category.get("unique_students", []) or [])
    try:
        return int(stored)
    except (TypeError, ValueError):
        return len(category.get("unique_students", []) or [])


def count_recent_reports(category: dict, now: datetime | None = None) -> int:
    """
    Counts reports logged inside the escalation window.
    Falls back to 0 for legacy categories that have no report log yet.
    """
    now = now or datetime.now()
    window_start = now - timedelta(days=ESCALATION_WINDOW_DAYS)
    recent = 0
    for entry in category.get("report_log", []) or []:
        parsed = _parse_report_date(entry)
        if parsed is not None and parsed >= window_start:
            recent += 1
    return recent


def apply_dynamic_escalation(category: dict, now: datetime | None = None) -> bool:
    """
    Applies the stored safety/deadline floor and distinct-student escalation.

    The LLM base severity is never overwritten.

    Returns True when the effective severity changed.
    """
    llm_base = normalize_severity(category.get("severity_base") or category.get("severity"))
    floor = normalize_severity(category.get("severity_rule_floor"), default="Low")
    effective_base = max((llm_base, floor), key=SEVERITY_LEVELS.index)
    distinct_students = get_unique_student_count(category)

    bumps = 0
    if distinct_students >= ESCALATION_SECOND_UNIQUE:
        bumps = 2
    elif distinct_students >= ESCALATION_FIRST_UNIQUE:
        bumps = 1

    level_index = min(SEVERITY_LEVELS.index(effective_base) + bumps, len(SEVERITY_LEVELS) - 1)
    effective = SEVERITY_LEVELS[level_index]

    changed = effective != category.get("severity")
    category["severity_base"] = llm_base
    category["severity"] = effective
    category["unique_student_count"] = distinct_students
    category["severity_escalated"] = bumps > 0
    if bumps > 0:
        category["severity_escalation_reason"] = (
            f"{distinct_students} distinct students reported this issue "
            f"(auto-escalated from {effective_base})"
        )
    else:
        category.pop("severity_escalation_reason", None)
    return changed


def _apply_rule_floor(category: dict, complaint_text: str | None) -> None:
    """Raise, never lower, the stored safety/deadline severity floor."""
    text = str(complaint_text or "").casefold()
    if not text:
        return
    if any(term in text for term in (
        "sparks", "spark", "fire", "smoke", "electric shock", "exposed wire",
        "ragging", "physical threat", "assault",
    )):
        floor = "Critical"
    elif any(term in text for term in (
        "leak", "flood", "unsafe", "hazard", "exam tomorrow", "viva tomorrow",
        "submission tomorrow", "deadline tomorrow",
    )):
        floor = "High"
    else:
        return
    current = normalize_severity(category.get("severity_rule_floor"), default="Low")
    category["severity_rule_floor"] = max((current, floor), key=SEVERITY_LEVELS.index)


def refresh_all_escalations(registry: dict, filepath: str | None = None) -> list[str]:
    """
    Recomputes effective severity for every category (e.g. after loading the dashboard).
    Saves only when changes occurred and a filepath is supplied.
    """
    changed = []
    for cat_id, info in registry.items():
        if not isinstance(info, dict):
            continue
        if apply_dynamic_escalation(info):
            changed.append(cat_id)
    if changed and filepath:
        save_registry(registry, filepath)
    return changed


def find_category_by_room_and_issue(
    registry: dict,
    room_number: str,
    category_name: str,
    entity_name: str = "General",
    issue_type: str | None = None,
) -> str | None:
    """
    Checks if an existing category in the registry has the same room number,
    same target entity (e.g., Prof. Basva vs Prof. Iyer), and matching topic.
    Returns the category_id if found, or None.
    """
    clean_room = str(room_number).strip().lower()
    clean_entity = str(entity_name or "General").strip().lower()
    clean_name = str(category_name).strip().lower()
    clean_issue = str(issue_type or "").strip().lower()

    for cat_id, cat_info in registry.items():
        if not isinstance(cat_info, dict) or cat_info.get("requires_review") or cat_info.get("is_demo"):
            continue
        existing_room = str(cat_info.get("room_number", "General")).strip().lower()
        existing_entity = str(cat_info.get("entity_name", "General")).strip().lower()
        existing_name = str(cat_info.get("category_name", "")).strip().lower()
        existing_issue = str(cat_info.get("issue_type", "")).strip().lower()

        # Both location AND entity must match so different teachers/rooms never merge
        if clean_room != existing_room or clean_entity != existing_entity:
            continue

        # Substring matches merge distinct issues (for example, a fan and its
        # regulator). Let the classifier decide semantic matches; this fallback
        # only accepts an exact normalized label.
        if (
            clean_name == existing_name
            or (existing_issue and clean_name == existing_issue)
            or (clean_issue and clean_issue == existing_issue)
        ):
            return cat_id
    return None


def find_exact_duplicate_pairs(registry: dict) -> list[tuple[str, str]]:
    """Find exact category duplicates that can be merged without model judgment."""
    groups: dict[tuple[str, ...], list[str]] = {}
    for cat_id, info in registry.items():
        if not isinstance(info, dict):
            continue
        if info.get("requires_review") or info.get("is_demo"):
            continue
        issue = str(info.get("issue_type") or "").strip().casefold()
        name = str(info.get("category_name") or "").strip().casefold()
        if not issue or not name:
            continue
        key = (
            str(info.get("target_type") or "General").strip().casefold(),
            str(info.get("entity_name") or "General").strip().casefold(),
            str(info.get("room_number") or "General").strip().casefold(),
            issue,
            name,
        )
        groups.setdefault(key, []).append(cat_id)
    return [
        (ids[0], duplicate_id)
        for ids in groups.values() if len(ids) > 1
        for duplicate_id in ids[1:]
    ]


def add_category(
    registry: dict,
    category_name: str,
    room_number: str,
    description: str,
    example_complaint: str,
    entity_name: str = "General",
    target_type: str = "General",
    issue_type: str = "",
    severity: str = "Medium",
    urgency_reason: str = "",
    recommended_owner: str = "",
    severity_source: str = "llm",
    student_id: str | None = None,
    requires_review: bool = False,
    is_demo: bool = False,
    filepath: str = REGISTRY_FILE
) -> str:
    """
    Creates and records a new category in the registry with structured entity metadata
    and the LLM-assigned severity context.
    Returns the newly assigned category_id.
    """
    cat_id = get_next_category_id(registry)

    formatted_name = category_name.strip()
    clean_room = str(room_number or "General").strip()
    clean_entity = str(entity_name or "General").strip()
    clean_target = str(target_type or "General").strip()
    clean_issue = str(issue_type or formatted_name).strip()
    clean_severity = normalize_severity(severity)
    clean_student = _clean_student_id(student_id)
    today = datetime.now().date().isoformat()

    if clean_room != "General" and clean_room.lower() not in formatted_name.lower():
        formatted_name = f"{formatted_name} - {clean_room}"

    registry[cat_id] = {
        "category_id": cat_id,
        "category_name": formatted_name,
        "issue_type": clean_issue,
        "target_type": clean_target,
        "entity_name": clean_entity,
        "room_number": clean_room,
        "description": description.strip(),
        "status": "Open",
        "complaint_count": 1,
        "example_complaints": [example_complaint.strip()] if example_complaint else [],
        "severity_base": clean_severity,
        "severity_rule_floor": "Low",
        "severity": clean_severity,
        "severity_source": str(severity_source or "llm").strip(),
        "requires_review": bool(requires_review),
        "is_demo": bool(is_demo),
        "urgency_reason": str(urgency_reason or "").strip(),
        "recommended_owner": str(recommended_owner or "").strip(),
        "report_log": [today],
        "unique_students": [clean_student] if clean_student else [],
        "student_ids_hmac": True,
        "unique_student_count": 1 if clean_student else 0,
    }
    _apply_rule_floor(registry[cat_id], example_complaint)
    apply_dynamic_escalation(registry[cat_id])

    save_registry(registry, filepath)
    return cat_id


def increment_category_count(
    registry: dict,
    category_id: str,
    new_example: str = None,
    filepath: str = REGISTRY_FILE,
    reported_at: datetime | None = None,
    student_id: str | None = None
) -> None:
    """
    Increments the complaint count for an existing category, logs the report date,
    records the reporting student (for unique-student prioritisation), re-applies dynamic
    severity escalation, and saves the registry.
    Optionally appends a new example complaint (keeps up to 5 examples).
    """
    if category_id not in registry:
        print(f"[Warning] Category ID {category_id} not found in registry.")
        return

    info = registry[category_id]
    info["complaint_count"] = int(info.get("complaint_count", 0)) + 1

    timestamp = (reported_at or datetime.now()).isoformat(timespec="seconds")
    report_log = list(info.get("report_log", []) or [])
    report_log.append(timestamp)
    info["report_log"] = report_log[-MAX_REPORT_LOG:]

    sid = _clean_student_id(student_id)
    if sid:
        students = list(info.get("unique_students", []) or [])
        if sid not in students and len(students) < MAX_UNIQUE_STUDENTS:
            students.append(sid)
        info["unique_students"] = students
    info["unique_student_count"] = len(info.get("unique_students", []) or [])

    if new_example:
        examples = info.get("example_complaints", [])
        if new_example.strip() not in examples:
            if len(examples) < 5:
                examples.append(new_example.strip())
            info["example_complaints"] = examples

    _apply_rule_floor(info, new_example)
    apply_dynamic_escalation(info, now=reported_at)

    save_registry(registry, filepath)


def merge_categories(
    registry: dict,
    merge_id: str,
    keep_id: str,
    filepath: str = REGISTRY_FILE,
    allow_unanchored: bool = False,
) -> bool:
    """
    Merges `merge_id` into `keep_id` (HOD-approved deduplication).

    Only categories with the same entity_name AND room_number may merge, and only when
    at least one of those values is specific (not the bare "General" anchor).
    Counts, report log, examples and severity are folded into the kept category; the
    absorbed category is removed from the registry.
    """
    if merge_id == keep_id or merge_id not in registry or keep_id not in registry:
        return False

    source = registry[merge_id]
    target = registry[keep_id]

    source_entity = str(source.get("entity_name", "General")).strip().lower()
    target_entity = str(target.get("entity_name", "General")).strip().lower()
    source_room = str(source.get("room_number", "General")).strip().lower()
    target_room = str(target.get("room_number", "General")).strip().lower()

    same_identity = source_entity == target_entity and source_room == target_room
    anchored = not (source_entity == "general" and source_room == "general")
    if not same_identity or (not anchored and not allow_unanchored):
        print(f"[Merge Blocked] {merge_id} and {keep_id} do not share a specific entity and room.")
        return False

    target["complaint_count"] = int(target.get("complaint_count", 0) or 0) + int(
        source.get("complaint_count", 0) or 0
    )
    status_rank = {"Resolved": 0, "In Progress": 1, "Open": 2}
    target_status = target.get("status", "Open")
    source_status = source.get("status", "Open")
    if status_rank.get(source_status, 2) > status_rank.get(target_status, 2):
        target["status"] = source_status

    merged_students = list(target.get("unique_students", []) or [])
    for sid in source.get("unique_students", []) or []:
        if sid not in merged_students and len(merged_students) < MAX_UNIQUE_STUDENTS:
            merged_students.append(sid)
    target["unique_students"] = merged_students
    target["unique_student_count"] = len(merged_students)

    merged_log = list(target.get("report_log", []) or []) + list(source.get("report_log", []) or [])
    target["report_log"] = sorted(merged_log)[-MAX_REPORT_LOG:]

    examples = list(target.get("example_complaints", []) or [])
    for example in source.get("example_complaints", []) or []:
        if example not in examples and len(examples) < 5:
            examples.append(example)
    target["example_complaints"] = examples

    # Keep the stricter of the two base severities; re-run the volume rule on combined reports.
    source_base = normalize_severity(source.get("severity_base") or source.get("severity"))
    target_base = normalize_severity(target.get("severity_base") or target.get("severity"))
    target["severity_base"] = max(
        [source_base, target_base], key=lambda level: SEVERITY_LEVELS.index(level)
    )
    if not target.get("urgency_reason") and source.get("urgency_reason"):
        target["urgency_reason"] = source["urgency_reason"]
    if not target.get("recommended_owner") and source.get("recommended_owner"):
        target["recommended_owner"] = source["recommended_owner"]
    target.setdefault("merged_from", [])
    target["merged_from"] = sorted(set(target["merged_from"] + [merge_id]))
    target["merge_history"] = list(target.get("merge_history", []) or []) + [{
        "merged_category_id": merge_id,
        "merged_category_name": source.get("category_name"),
        "merged_count": int(source.get("complaint_count", 0) or 0),
        "merged_at": datetime.now().isoformat(timespec="seconds"),
    }]

    apply_dynamic_escalation(target)
    del registry[merge_id]
    save_registry(registry, filepath)
    return True


def update_category_status(
    registry: dict,
    category_id: str,
    new_status: str,
    filepath: str = REGISTRY_FILE,
    actor: str = "unknown",
) -> bool:
    """Updates ticket workflow status ('Open', 'In Progress', 'Resolved') for the HOD."""
    if category_id not in registry:
        return False
    if new_status not in {"Open", "In Progress", "Resolved"}:
        return False
    old_status = registry[category_id].get("status", "Open")
    if old_status != new_status:
        audit = list(registry[category_id].get("status_audit", []) or [])
        audit.append({
            "actor": str(actor),
            "changed_at": datetime.now().isoformat(timespec="seconds"),
            "old_status": old_status,
            "new_status": new_status,
        })
        registry[category_id]["status_audit"] = audit[-100:]
    registry[category_id]["status"] = new_status
    save_registry(registry, filepath)
    return True


def display_registry(registry: dict) -> None:
    """
    Prints a formatted, beginner-friendly view of the category registry.
    """
    print("\n" + "=" * 80)
    print("                      CATEGORY REGISTRY SUMMARY")
    print("=" * 80)
    if not registry:
        print("Registry is currently empty.")
        print("=" * 80 + "\n")
        return

    for cat_id, info in registry.items():
        print(f"[{cat_id}] {info.get('category_name')}")
        print(f"    Entity:      {info.get('entity_name', 'General')} ({info.get('target_type', 'General')})")
        print(f"    Room:        {info.get('room_number', 'N/A')}")
        print(f"    Status:      {info.get('status', 'Open')} | Count: {info.get('complaint_count', 0)}"
              f" | Unique Students: {get_unique_student_count(info)}")
        print(f"    Severity:    {info.get('severity', 'Medium')} (base: {info.get('severity_base', 'n/a')})")
        if info.get("urgency_reason"):
            print(f"    Urgency:     {info.get('urgency_reason')}")
        if info.get("recommended_owner"):
            print(f"    Owner:       {info.get('recommended_owner')}")
        print(f"    Description: {info.get('description', '')}")
        examples = info.get("example_complaints", [])
        if examples:
            print("    Examples:")
            for ex in examples[:3]:
                print(f"      - {ex}")
        print("-" * 80)
    print("=" * 80 + "\n")
