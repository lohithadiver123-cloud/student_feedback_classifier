"""
classify_single.py
Interactive single-complaint classifier (LLM-only + SQLite).

Usage:
  python classify_single.py "Prof. Basva teaches too fast in Room 5A"
"""

import sys
import classifier
import db


def classify_single(text: str, room: str = ""):
    db.initialize()
    res = classifier.classify_and_store_text(
        text,
        room_hint=room,
        source_file="cli_single",
    )
    if res.get("skipped"):
        print(f"\n[Noise Filter] Skipped as '{res.get('reason')}'.")
        return

    print("\n" + "=" * 70)
    print("                 LLM-ONLY CLASSIFICATION RESULT")
    print("=" * 70)
    for item in res["items"]:
        print(f"Category ID:    {item['category_id']}")
        print(f"Category Name:  {item['category_name']}")
        print(f"Area:           {item['area']}")
        print(f"Target Entity:  {item['entity_name']} ({item['target_type']})")
        print(f"Location:       {item['room_number']}")
        print(f"Severity:       {item['severity']} (base: {item['severity_base']})")
        print(f"Sensitive:      {item['is_sensitive']}")
        print(f"HOD Review:     {item['requires_review']}")
        print(f"Method:         {item['decision_method']}")
        print("-" * 70)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        classify_single(" ".join(sys.argv[1:]))
    else:
        try:
            user_input = input("Complaint text > ").strip()
            if user_input:
                classify_single(user_input)
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
