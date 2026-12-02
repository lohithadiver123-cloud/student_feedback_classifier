"""
unclassified_log.py
Lightweight append-only log for complaints that were deliberately NOT classified:
pure praise, greetings, and meaningless text ("test", "hi", "nothing works").

Keeping these in a separate JSONL file means the registry and FAISS index stay free of
junk vectors, while the HOD can still audit what was skipped and why.
"""

import json
import os
from datetime import datetime

import category_manager

LOG_FILE = "unclassified_log.jsonl"


def append_noise(records: list[dict], filepath: str = LOG_FILE) -> int:
    """
    Appends noise records to the unclassified log.
    Each entry gets a logged_at timestamp; returns the number of entries written.
    """
    if not records:
        return 0

    written = 0
    try:
        with open(filepath, "a", encoding="utf-8") as f:
            for record in records:
                entry = {
                    "logged_at": datetime.now().isoformat(timespec="seconds"),
                    "complaint_id": record.get("complaint_id"),
                    "student_id": (
                        category_manager.hash_student_id(record["student_id"])
                        if record.get("student_id") else None
                    ),
                    "reason": record.get("reason", "unclassified"),
                    "source_file": record.get("source_file", ""),
                    "raw_text": str(record.get("raw_text", "")).strip(),
                }
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                written += 1
    except Exception as e:
        print(f"[Noise Log Error] Failed to write {filepath}: {e}")

    return written


def load_noise(filepath: str = LOG_FILE) -> list[dict]:
    """Loads all logged noise records (newest last). Missing file returns an empty list."""
    if not os.path.exists(filepath):
        return []

    entries = []
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except Exception as e:
        print(f"[Noise Log Error] Failed to read {filepath}: {e}")

    return entries


def noise_summary(filepath: str = LOG_FILE) -> dict:
    """Counts skipped records by reason, for dashboard/report display."""
    summary: dict[str, int] = {}
    for entry in load_noise(filepath):
        reason = str(entry.get("reason") or "unclassified")
        summary[reason] = summary.get(reason, 0) + 1
    return summary
