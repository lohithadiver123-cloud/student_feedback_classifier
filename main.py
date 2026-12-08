"""
main.py
Batch CSV complaint classification pipeline (LLM-only, SQLite-backed).

Usage:
  python main.py aiml_college_complaints_50.csv --reset
  python main.py demo_faculty_complaints.csv
"""

import os
import sys
from dotenv import load_dotenv

import classifier
import data_clean
import db
import unclassified_log

load_dotenv()

UNCLASSIFIED_LOG = "unclassified_log.jsonl"
RESET_DB = "--reset" in sys.argv

DATASET_CSV = None
for arg in sys.argv[1:]:
    if arg.endswith(".csv"):
        DATASET_CSV = arg
        break

if not DATASET_CSV:
    DATASET_CSV = os.getenv("DATASET_PATH", "demo_faculty_complaints.csv")
    if not DATASET_CSV.endswith(".csv") and os.path.exists(f"{DATASET_CSV}.csv"):
        DATASET_CSV = f"{DATASET_CSV}.csv"


def run_pipeline():
    print("=" * 80)
    print("   STUDENT COMPLAINT CLASSIFICATION PIPELINE (LLM-ONLY + SQLITE)")
    print(f"   Target Dataset: {DATASET_CSV}")
    print(f"   Reset Mode:     {'ENABLED (Clean SQLite)' if RESET_DB else 'DISABLED (Persistent)'}")
    print("=" * 80)

    if RESET_DB:
        db.reset_complaints_db()
    else:
        db.initialize()

    if not os.path.exists(DATASET_CSV):
        print(f"[Error] Dataset file '{DATASET_CSV}' not found.")
        return

    complaints, noise_records = data_clean.load_complaints_with_noise(DATASET_CSV)
    demo_dataset = os.path.basename(DATASET_CSV).casefold() == "demo_faculty_complaints.csv"
    for comp in complaints:
        comp["is_demo"] = demo_dataset or str(comp.get("complaint_id", "")).casefold().startswith("demo-")

    if noise_records:
        written = unclassified_log.append_noise(noise_records, UNCLASSIFIED_LOG)
        print(f"[Noise Filter] Skipped {len(noise_records)} item(s), wrote {written} to '{UNCLASSIFIED_LOG}'.")

    if not complaints:
        print("[Notice] No actionable complaints found.")
        return

    print(f"[Pipeline] Classifying {len(complaints)} actionable complaints...")
    results = classifier.classify_and_store_batch(
        complaints,
        source_file=os.path.basename(DATASET_CSV),
        batch_size=5,
    )

    for comp, item in zip(complaints, results):
        flags = []
        if item.get("is_sensitive"):
            flags.append("SENSITIVE")
        if item.get("requires_review"):
            flags.append("REVIEW")
        flag_str = f" [{' '.join(flags)}]" if flags else ""
        print(
            f"  • [{comp['complaint_id']}] {item['decision_method']} -> "
            f"[{item['category_id']}] ({item['area']} | {item['target_type']}: {item['entity_name']} | {item['room_number']}) "
            f"[{item['severity']}]{flag_str}"
        )

    hod_view = db.list_categories_for_user({"username": "cli", "role": "hod"})
    print("\n" + "=" * 80)
    print(f"Done. Processed {len(results)} complaints across {len(hod_view)} total categories in SQLite.")
    print("=" * 80)


if __name__ == "__main__":
    run_pipeline()
