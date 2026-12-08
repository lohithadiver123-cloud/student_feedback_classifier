"""
evaluate_50.py
Runs the 50 sample complaints (aiml_college_complaints_50.csv) through the LLM-only
classifier in an isolated temporary SQLite database and compares the predictions
against a ground-truth CSV you fill in.

Usage:
  1. Generate blank label template (only needed once):
       python evaluate_50.py --init-template
     Then fill in expected_area, expected_target_type, expected_entity_name,
     expected_room_number, and expected_is_sensitive in ground_truth_50.csv.
  2. Run evaluation and print accuracy:
       python evaluate_50.py
       python evaluate_50.py --labels ground_truth_50.csv
"""

import argparse
import csv
import os
import tempfile

import classifier
import data_clean
import db

DEFAULT_INPUT = "aiml_college_complaints_50.csv"
DEFAULT_LABELS = "ground_truth_50.csv"
DEFAULT_OUTPUT = "predictions_50.csv"


def init_template(input_csv: str, labels_csv: str) -> None:
    if os.path.exists(labels_csv):
        print(f"[Notice] '{labels_csv}' already exists. Delete it first if you want a fresh template.")
        return
    with open(input_csv, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    fieldnames = [
        "complaint_id",
        "complaint",
        "expected_area",
        "expected_target_type",
        "expected_entity_name",
        "expected_room_number",
        "expected_is_sensitive",
    ]
    with open(labels_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "complaint_id": r.get("complaint_id", ""),
                "complaint": r.get("complaint") or r.get("complaint_text") or "",
                "expected_area": "",
                "expected_target_type": "",
                "expected_entity_name": "",
                "expected_room_number": "",
                "expected_is_sensitive": "",
            })
    print(f"Created ground-truth template '{labels_csv}' with {len(rows)} rows.")
    print(f"Allowed expected_area: {', '.join(db.VALID_AREAS)}")
    print("Allowed expected_target_type: Faculty, Lab, Classroom, General")
    print("Allowed expected_is_sensitive: true, false")


def _norm(val: str) -> str:
    return str(val or "").strip().casefold()


def _norm_bool(val: str) -> str:
    v = _norm(val)
    if v in {"1", "true", "yes", "y"}:
        return "true"
    if v in {"0", "false", "no", "n"}:
        return "false"
    return ""


def run_evaluation(input_csv: str, labels_csv: str, output_csv: str) -> None:
    records, noise = data_clean.load_complaints_with_noise(input_csv)
    print(f"Loaded {len(records)} actionable rows ({len(noise)} noise rows) from '{input_csv}'.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = os.path.join(tmp, "eval.sqlite")
        db.initialize(tmp_db)
        results = classifier.classify_and_store_batch(
            records,
            source_file=os.path.basename(input_csv),
            db_path=tmp_db,
            batch_size=10,
        )

    preds_by_id = {}
    with open(output_csv, "w", encoding="utf-8", newline="") as f:
        fieldnames = [
            "complaint_id",
            "complaint_text",
            "predicted_category_id",
            "predicted_area",
            "predicted_target_type",
            "predicted_entity_name",
            "predicted_room_number",
            "predicted_is_sensitive",
            "predicted_requires_review",
            "predicted_severity",
            "decision_method",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rec, res in zip(records, results):
            cid = str(rec.get("parent_complaint_id") or rec.get("complaint_id"))
            row = {
                "complaint_id": cid,
                "complaint_text": rec["complaint_text"],
                "predicted_category_id": res["category_id"],
                "predicted_area": res["area"],
                "predicted_target_type": res["target_type"],
                "predicted_entity_name": res["entity_name"],
                "predicted_room_number": res["room_number"],
                "predicted_is_sensitive": str(bool(res["is_sensitive"])).lower(),
                "predicted_requires_review": str(bool(res["requires_review"])).lower(),
                "predicted_severity": res["severity"],
                "decision_method": res["decision_method"],
            }
            writer.writerow(row)
            preds_by_id.setdefault(cid, row)

    print(f"Wrote predictions to '{output_csv}'.")

    if not os.path.exists(labels_csv):
        print(f"\nNo ground-truth file found at '{labels_csv}'.")
        print("Run `python evaluate_50.py --init-template` to create a template to fill in.")
        return

    with open(labels_csv, "r", encoding="utf-8") as f:
        truth_rows = list(csv.DictReader(f))

    fields = [
        ("expected_area", "predicted_area", False),
        ("expected_target_type", "predicted_target_type", False),
        ("expected_entity_name", "predicted_entity_name", False),
        ("expected_room_number", "predicted_room_number", False),
        ("expected_is_sensitive", "predicted_is_sensitive", True),
    ]
    stats = {exp_col: {"total": 0, "correct": 0, "misses": []} for exp_col, _, _ in fields}
    exact_total = 0
    exact_correct = 0

    for truth in truth_rows:
        cid = str(truth.get("complaint_id") or "").strip()
        pred = preds_by_id.get(cid)
        if not pred:
            continue

        checked_any = False
        all_ok = True
        for exp_col, pred_col, is_bool in fields:
            raw_exp = truth.get(exp_col, "")
            exp_val = _norm_bool(raw_exp) if is_bool else _norm(raw_exp)
            if not exp_val:
                continue
            checked_any = True
            pred_val = _norm_bool(pred[pred_col]) if is_bool else _norm(pred[pred_col])
            stats[exp_col]["total"] += 1
            if exp_val == pred_val:
                stats[exp_col]["correct"] += 1
            else:
                all_ok = False
                stats[exp_col]["misses"].append((cid, exp_val, pred_val))

        if checked_any:
            exact_total += 1
            if all_ok:
                exact_correct += 1

    print("\n" + "=" * 70)
    print("                    50-COMPLAINT ACCURACY REPORT")
    print("=" * 70)
    if exact_total == 0:
        print(f"No filled labels found in '{labels_csv}' yet. Fill in expected_* columns and re-run.")
        return

    for exp_col, _, _ in fields:
        s = stats[exp_col]
        if s["total"] == 0:
            continue
        pct = (s["correct"] / s["total"]) * 100
        print(f"{exp_col:24s}: {s['correct']:2d}/{s['total']:2d} ({pct:5.1f}%)")
        for cid, exp_val, pred_val in s["misses"][:5]:
            print(f"   - [{cid}] expected '{exp_val}', got '{pred_val}'")

    exact_pct = (exact_correct / exact_total) * 100
    print("-" * 70)
    print(f"Exact match (all filled) : {exact_correct:2d}/{exact_total:2d} ({exact_pct:5.1f}%)")
    print("=" * 70)


def main():
    parser = argparse.ArgumentParser(description="Evaluate LLM-only classifier on 50 sample complaints.")
    parser.add_argument("--input", default=DEFAULT_INPUT, help="Input CSV (default: aiml_college_complaints_50.csv)")
    parser.add_argument("--labels", default=DEFAULT_LABELS, help="Ground-truth CSV (default: ground_truth_50.csv)")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Output predictions CSV (default: predictions_50.csv)")
    parser.add_argument("--init-template", action="store_true", help="Create blank ground_truth_50.csv template")
    args = parser.parse_args()

    if args.init_template:
        init_template(args.input, args.labels)
    else:
        run_evaluation(args.input, args.labels, args.output)


if __name__ == "__main__":
    main()
