"""
main.py
AI-Powered Student Complaint Classification System (Entity-Safe Buffered Batch Hybrid)

Accuracy Architecture:
1. Retrieves candidate categories but never assigns on FAISS similarity alone.
2. Grounds the issue in the complaint and verifies room, faculty, target, issue, and text before matching.
3. Routes uncertain and sensitive faculty reports to HOD review.
4. Persists registry and vectors across runs (use '--reset' to clear old data and rebuild).
"""

import sys
import os
from dotenv import load_dotenv

import data_clean
import category_manager
import embeddings
import vector_store
import llm_pass
import synthesis
import unclassified_log

load_dotenv()
SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.80"))
MATCH_TEXT_SIMILARITY_THRESHOLD = float(os.getenv("MATCH_TEXT_SIMILARITY_THRESHOLD", "0.68"))
UNMATCHED_BATCH_SIZE = 10

REGISTRY_JSON = "category_registry.json"
FAISS_INDEX_FILE = "faiss_index.bin"
VECTOR_METADATA_FILE = "vector_metadata.json"
UNCLASSIFIED_LOG = "unclassified_log.jsonl"

RESET_INDEX = "--reset" in sys.argv

DATASET_CSV = None
for arg in sys.argv[1:]:
    if arg.endswith(".csv"):
        DATASET_CSV = arg
        break

if not DATASET_CSV:
    DATASET_CSV = os.getenv("DATASET_PATH", "demo_faculty_complaints.csv")
    if not DATASET_CSV.endswith(".csv") and os.path.exists(f"{DATASET_CSV}.csv"):
        DATASET_CSV = f"{DATASET_CSV}.csv"


def _resolve_entity(pre_val: str, llm_val: str) -> str:
    """Prefer canonical pre-extracted entity if found; otherwise accept LLM-discovered entity."""
    pre = str(pre_val or "General").strip()
    llm_v = str(llm_val or "General").strip()
    if pre != "General":
        return pre
    return llm_v if llm_v else "General"


def process_unmatched_batch(
    unmatched_buffer: list[tuple[dict, any]],
    registry: dict,
    faiss_index,
    vector_metadata: dict
) -> int:
    """
    Sends up to 10 unmatched complaints to the LLM in ONE single API call.
    Assigns/creates categories with structured Entity + Location metadata and indexes vectors into FAISS.
    """
    if not unmatched_buffer:
        return 0

    batch_complaints = [item[0] for item in unmatched_buffer]
    batch_embeddings = [item[1] for item in unmatched_buffer]

    print("\n" + "-" * 75)
    print(f"🧠 BATCH LLM DISCOVERY: Sending {len(batch_complaints)} unmatched complaints to LLM in a SINGLE call...")
    print("-" * 75)

    decisions = llm_pass.discover_categories_batch(
        batch_complaints,
        registry,
        candidate_registry=llm_pass.build_candidate_registry(
            registry,
            faiss_index,
            vector_metadata,
            [
                {
                    "embedding": batch_embeddings[i],
                    "entity_name": comp.get("entity_name", "General"),
                    "room_number": comp.get("room_number", "General")
                }
                for i, comp in enumerate(batch_complaints)
            ],
            max_total=llm_pass.MAX_BATCH_LLM_CANDIDATES
        )
    )

    decisions_by_id = {
        str(decision.get("complaint_id")): decision
        for decision in decisions
        if isinstance(decision, dict) and decision.get("complaint_id") is not None
    }

    for i, comp in enumerate(batch_complaints):
        emb = batch_embeddings[i]
        cid = comp["complaint_id"]
        raw_text = comp["complaint_text"]
        decision = decisions_by_id.get(str(cid))
        if decision is None:
            # Never shift a later model result onto this complaint. Retry only this ID.
            fallback_room = comp.get("room_number", "General")
            fallback_entity = comp.get("entity_name", "General")
            single = llm_pass.classify_or_propose_category(
                comp.get("clean_text") or raw_text, fallback_room, registry,
                entity_name=fallback_entity, target_type=comp.get("target_type", "General"),
                candidate_registry=llm_pass.build_candidate_registry(
                    registry, faiss_index, vector_metadata,
                    [{"embedding": emb, "entity_name": fallback_entity, "room_number": fallback_room}]
                )
            )
            decision = {
                **single,
                "complaint_id": cid,
                "matched_category_id": single.get("matched_category_id") or single.get("category_id"),
            }

        room = str(comp.get("room_number") or decision.get("room_number") or "General")
        entity_name = data_clean.canonicalize_entity_name(
            _resolve_entity(comp.get("entity_name", "General"), decision.get("entity_name", "General"))
        )
        target_type = comp.get("target_type", "General")
        proposed_target = str(decision.get("target_type") or "").strip()
        if proposed_target in {"Faculty", "Lab", "Classroom", "General"}:
            target_type = proposed_target
        faculty_whitelist_review = False
        if str(target_type).casefold() == "faculty":
            entity_name, faculty_whitelist_review = data_clean.resolve_faculty_entity(raw_text, entity_name)

        action = decision.get("action")
        matched_id = decision.get("matched_category_id")
        issue_type = decision.get("issue_type") or decision.get("proposed_name") or f"Issue in {room}"
        proposed_name = decision.get("proposed_name") or issue_type
        proposed_desc = decision.get("proposed_description") or f"Complaints regarding {proposed_name}."

        assigned_cat_id = None
        method = None

        # Verify LLM match respects BOTH room and entity isolation
        requires_review = bool(decision.get("requires_review")) or faculty_whitelist_review or category_manager.requires_sensitive_review(
            target_type, raw_text, issue_type
        )
        if action == "MATCH" and matched_id and matched_id in registry and not requires_review:
            if category_manager.category_match_is_safe(
                registry, matched_id, room, entity_name, target_type, issue_type,
                faiss_index, vector_metadata, emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
            ):
                assigned_cat_id = matched_id
                method = f"🧠 LLM MATCH [{assigned_cat_id}]"
                category_manager.increment_category_count(
                    registry, assigned_cat_id, raw_text, REGISTRY_JSON,
                    student_id=comp.get("student_id")
                )

        if action == "MATCH" and not assigned_cat_id and not requires_review:
            # The model's selected category failed a deterministic safety gate.
            # Retry without candidates; if the model remains uncertain, keep it in review.
            retry = llm_pass.classify_or_propose_category(
                comp.get("clean_text") or raw_text, room, registry,
                entity_name=entity_name, target_type=target_type,
                candidate_registry={}, _grounding_retry=True,
            )
            decision = retry
            requires_review = bool(retry.get("requires_review")) or category_manager.requires_sensitive_review(
                target_type, raw_text, retry.get("issue_type", issue_type)
            )
            if str(target_type).casefold() == "faculty":
                entity_name, whitelist_review = data_clean.resolve_faculty_entity(
                    raw_text, retry.get("entity_name", entity_name)
                )
                requires_review = requires_review or whitelist_review
            issue_type = retry.get("issue_type") or "Unclear Complaint - Needs Review"
            proposed_name = retry.get("proposed_name") or issue_type
            proposed_desc = retry.get("proposed_description") or f"Complaints regarding {proposed_name}."

        if not assigned_cat_id:
            direct_match = None if requires_review else category_manager.find_category_by_room_and_issue(
                registry, room, proposed_name, entity_name=entity_name,
                issue_type=issue_type
            )
            if direct_match and category_manager.category_match_is_safe(
                registry, direct_match, room, entity_name, target_type, issue_type,
                faiss_index, vector_metadata, emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
            ):
                assigned_cat_id = direct_match
                method = f"🧠 BATCH MATCH [{assigned_cat_id}]"
                category_manager.increment_category_count(
                    registry, assigned_cat_id, raw_text, REGISTRY_JSON,
                    student_id=comp.get("student_id")
                )
            if not assigned_cat_id:
                assigned_cat_id = category_manager.add_category(
                    registry=registry,
                    category_name=proposed_name,
                    room_number=room,
                    description=proposed_desc,
                    example_complaint=raw_text,
                    entity_name=entity_name,
                    target_type=target_type,
                    issue_type=issue_type,
                    severity=decision.get("severity", "Medium"),
                    urgency_reason=decision.get("urgency_reason", ""),
                    recommended_owner=decision.get("recommended_owner", ""),
                    severity_source=decision.get("severity_source", "llm"),
                    student_id=comp.get("student_id"),
                    requires_review=requires_review,
                    is_demo=bool(comp.get("is_demo")),
                    filepath=REGISTRY_JSON
                )
                method = f"🧠 LLM NEW CATEGORY [{assigned_cat_id}]"

        vector_store.add_complaint_vector(
            index=faiss_index,
            metadata=vector_metadata,
            embedding=emb,
            category_id=assigned_cat_id,
            room_number=room,
            complaint_text=raw_text,
            entity_name=entity_name,
            target_type=target_type
        )

        print(f"  • [{cid}] {method} ({target_type}: {entity_name}): '{registry[assigned_cat_id]['category_name']}' "
              f"[{registry[assigned_cat_id].get('severity', 'Medium')}]")

    # Dynamic severity escalation is already applied per increment; persist once at batch end.
    category_manager.save_registry(registry, REGISTRY_JSON)
    return len(batch_complaints)


def run_pipeline():
    print("=" * 80)
    print("   AI-POWERED STUDENT COMPLAINT CLASSIFICATION SYSTEM (ENTITY-AWARE)")
    print(f"   Target Dataset:          {DATASET_CSV}")
    print(f"   Cosine Sim Threshold:    {SIMILARITY_THRESHOLD}")
    print(f"   Buffer Batch Size:       {UNMATCHED_BATCH_SIZE} (Waits for 10 misses before calling LLM)")
    print(f"   Reset Mode:              {'ENABLED (Clean slate)' if RESET_INDEX else 'DISABLED (Persistent)'}")
    print("=" * 80)

    if RESET_INDEX:
        print("\n[Notice] '--reset' flag detected. Clearing old FAISS index, metadata, and category registry...")
        for stale_file in [REGISTRY_JSON, FAISS_INDEX_FILE, VECTOR_METADATA_FILE]:
            if os.path.exists(stale_file):
                try:
                    os.remove(stale_file)
                except Exception:
                    pass

    registry = category_manager.load_registry(REGISTRY_JSON)
    if category_manager.normalize_registry_entities(registry):
        category_manager.save_registry(registry, REGISTRY_JSON)
    faiss_index = vector_store.create_or_load_index(FAISS_INDEX_FILE)
    vector_metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
    merged_duplicates = False
    for keep_id, merge_id in category_manager.find_exact_duplicate_pairs(registry):
        if category_manager.merge_categories(
            registry, merge_id, keep_id, REGISTRY_JSON, allow_unanchored=True
        ):
            vector_store.remap_category_vectors(vector_metadata, merge_id, keep_id)
            merged_duplicates = True
            print(f"[Registry] Merged exact duplicate {merge_id} into {keep_id}.")
    if merged_duplicates:
        vector_store.save_vector_metadata(vector_metadata, VECTOR_METADATA_FILE)

    print(f"[State] Currently loaded: {len(registry)} categories, {faiss_index.ntotal} FAISS vectors.")

    print(f"\n[STAGE 1] Loading and cleaning dataset from '{DATASET_CSV}'...")
    if not os.path.exists(DATASET_CSV):
        print(f"[Error] Dataset file '{DATASET_CSV}' not found! Please check the file path.")
        return

    complaints, noise_records = data_clean.load_complaints_with_noise(DATASET_CSV)
    demo_dataset = os.path.basename(DATASET_CSV).casefold() == "demo_faculty_complaints.csv"
    for complaint in complaints:
        complaint["is_demo"] = demo_dataset or str(complaint.get("complaint_id", "")).casefold().startswith("demo-")
    logged_noise = unclassified_log.append_noise(noise_records, UNCLASSIFIED_LOG)
    print(f"✓ Successfully loaded and cleaned {len(complaints)} actionable complaints.")
    if noise_records:
        print(
            f"🧹 Noise filter: {len(noise_records)} item(s) skipped (praise/greetings/meaningless) "
            f"and logged to '{UNCLASSIFIED_LOG}' ({logged_noise} written). "
            "No categories or FAISS vectors were created for them."
        )
    split_messages = sum(1 for c in complaints if int(c.get("fragments_in_message", 1) or 1) > 1)
    if split_messages:
        print(f"✂️  Multi-complaint splitting: {split_messages} fragment(s) came from multi-issue messages.")
    students_seen = {c.get("student_id") for c in complaints if c.get("student_id")}
    if students_seen:
        print(f"👥 Unique students detected in dataset: {len(students_seen)}")

    if not complaints:
        print("[Error] No valid complaints found to process. Exiting.")
        return

    print("\n[STAGE 2] Processing Complaints (LLM Classification with Verified Match Gates)...")

    faiss_hit_count = 0
    llm_batch_call_count = 0
    unmatched_buffer = []

    for idx, item in enumerate(complaints, start=1):
        cid = item["complaint_id"]
        raw_text = item["complaint_text"]
        clean_text = item["clean_text"]
        room = item["room_number"]
        entity_name = item.get("entity_name", "General")
        target_type = item.get("target_type", "General")

        query_emb = embeddings.generate_single_embedding(clean_text)
        unmatched_buffer.append((item, query_emb))
        print(f"[{idx}/{len(complaints)}] [{cid}] Queued for grounded classification - '{clean_text[:45]}...' [{target_type}: {entity_name} | {room}]")

        if len(unmatched_buffer) >= UNMATCHED_BATCH_SIZE:
            llm_batch_call_count += 1
            process_unmatched_batch(unmatched_buffer, registry, faiss_index, vector_metadata)
            unmatched_buffer.clear()

    if len(unmatched_buffer) > 0:
        llm_batch_call_count += 1
        print(f"\n[Flushing Buffer] Processing final {len(unmatched_buffer)} unmatched complaints with LLM...")
        process_unmatched_batch(unmatched_buffer, registry, faiss_index, vector_metadata)
        unmatched_buffer.clear()

    vector_store.save_vector_store(faiss_index, vector_metadata, FAISS_INDEX_FILE, VECTOR_METADATA_FILE)

    print("\n" + "=" * 80)
    print("                     EFFICIENCY & PERFORMANCE SUMMARY")
    print("=" * 80)
    total_processed = len(complaints)
    total_misses = total_processed - faiss_hit_count
    faiss_pct = (faiss_hit_count / total_processed * 100) if total_processed else 0

    print(f"Total Complaints Processed:        {total_processed}")
    print(f"Reports processed with FAISS search only: {faiss_hit_count} (must remain 0)")
    print(f"Reports sent for grounded classification: {total_misses}")
    print(f"🧠 Total LLM Batch API Calls:      {llm_batch_call_count}  (Grouped in batches of {UNMATCHED_BATCH_SIZE})")
    print(f"Total Categories in Registry:      {len(registry)}")
    print(f"Total Vectors in FAISS Store:      {faiss_index.ntotal}")
    print(f"Unique Student Reports (sum/cat):  {sum(category_manager.get_unique_student_count(c) for c in registry.values())}")
    print("=" * 80)

    print("\n[FINAL REGISTRY STATE]:")
    category_manager.display_registry(registry)

    if "--no-synthesis" not in sys.argv:
        print("\n[STAGE 3] Second-pass executive synthesis (HOD briefing, entity digests, duplicate audit)...")
        synthesis.run_synthesis(registry)
        print("Duplicate merges are proposals only — approve or reject them in the HOD dashboard.")

    print("Pipeline run completed successfully!")


if __name__ == "__main__":
    run_pipeline()
