"""
classify_single.py
Interactive single-complaint classifier showing Entity + Room + FAISS + LLM steps!

Usage:
  python classify_single.py
  python classify_single.py "Prof. Basva teaches too fast in Room 5A"
"""

import sys
from dotenv import load_dotenv
import os

import data_clean
import category_manager
import embeddings
import vector_store
import llm_pass

load_dotenv()
SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.80"))
MATCH_TEXT_SIMILARITY_THRESHOLD = float(os.getenv("MATCH_TEXT_SIMILARITY_THRESHOLD", "0.68"))
REGISTRY_JSON = "category_registry.json"
FAISS_INDEX_FILE = "faiss_index.bin"
VECTOR_METADATA_FILE = "vector_metadata.json"


def classify_single(text: str, room: str = None):
    print("\n" + "=" * 70)
    print("        STEP-BY-STEP ENTITY & COMPLAINT CLASSIFICATION")
    print("=" * 70)

    noise_reason = data_clean.classify_noise(text)
    if noise_reason:
        print(f"\n[Noise Filter] Skipped as '{noise_reason}'.")
        print("  Pure praise, greetings and meaningless text are logged as unclassified and")
        print("  never create a category or FAISS vector.")
        print("=" * 70 + "\n")
        return

    # STEP 1: Text Cleaning, Room & Entity Extraction
    print("\n[Step 1] Text Cleaning, Location & Entity Extraction:")
    cleaned_text = data_clean.clean_text(text)
    detected_room = data_clean.extract_room_number(text, default_room=room or "")
    detected_entity, target_type = data_clean.extract_entity_and_type(text, detected_room)
    print(f"  • Original Input:  '{text}'")
    print(f"  • Cleaned Text:    '{cleaned_text}'")
    print(f"  • Room / Venue:    '{detected_room}'")
    print(f"  • Entity Detected: '{detected_entity}' (Type: {target_type})")

    # STEP 2: Load Index and Registry
    print("\n[Step 2] Loading FAISS Vector Store & Category Registry:")
    registry = category_manager.load_registry(REGISTRY_JSON)
    if category_manager.normalize_registry_entities(registry):
        category_manager.save_registry(registry, REGISTRY_JSON)
    faiss_index = vector_store.create_or_load_index(FAISS_INDEX_FILE)
    vector_metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
    print(f"  • Registry Categories Loaded: {len(registry)}")
    print(f"  • FAISS Vectors in Index:    {faiss_index.ntotal}")

    # STEP 3: Generate Embedding
    print("\n[Step 3] Generating L2-Normalized Embedding Vector:")
    query_emb = embeddings.generate_single_embedding(cleaned_text or text)
    print(f"  • Embedding Shape: {query_emb.shape} (Dimension: 384)")

    # STEP 4: Retrieve possible categories for the LLM; similarity alone never assigns.
    assigned_cat_id = None
    decision_reason = None

    # STEP 6: LLM Evaluation if FAISS missed
    if not assigned_cat_id:
        print("\n[Step 6] Routing to LLM for Entity, Issue & Severity Decision:")
        candidate_registry = llm_pass.build_candidate_registry(
            registry,
            faiss_index,
            vector_metadata,
            [{
                "embedding": query_emb,
                "entity_name": detected_entity,
                "room_number": detected_room
            }]
        )
        print(f"  • Top-K Candidates Sent to LLM: {len(candidate_registry)} of {len(registry)} categories")
        llm_decision = llm_pass.classify_or_propose_category(
            cleaned_text or text, detected_room, registry,
            entity_name=detected_entity, target_type=target_type,
            candidate_registry=candidate_registry
        )
        action = llm_decision.get("action")
        final_entity = detected_entity if detected_entity != "General" else llm_decision.get("entity_name", "General")
        proposed_target = str(llm_decision.get("target_type") or "").strip()
        final_type = proposed_target if proposed_target in {"Faculty", "Lab", "Classroom", "General"} else target_type

        requires_review = bool(llm_decision.get("requires_review"))
        issue_type = llm_decision.get("issue_type") or llm_decision.get("proposed_name") or "Unclear Complaint - Needs Review"
        requires_review = requires_review or category_manager.requires_sensitive_review(
            final_type, text, issue_type
        )
        if action == "MATCH" and llm_decision.get("category_id") in registry and not requires_review:
            cand_id = llm_decision["category_id"]
            if category_manager.category_match_is_safe(
                registry, cand_id, detected_room, final_entity, final_type, issue_type,
                faiss_index, vector_metadata, query_emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
            ):
                assigned_cat_id = cand_id
                decision_reason = f"LLM Matched existing category for {final_entity} ({detected_room})"
                print(f"  • LLM Action: MATCH to existing category {assigned_cat_id}")

        if action == "MATCH" and not assigned_cat_id and not requires_review:
            llm_decision = llm_pass.classify_or_propose_category(
                cleaned_text or text, detected_room, registry, entity_name=final_entity,
                target_type=final_type, candidate_registry={}, _grounding_retry=True,
            )
            requires_review = bool(llm_decision.get("requires_review")) or category_manager.requires_sensitive_review(
                final_type, text, llm_decision.get("issue_type", issue_type)
            )
            issue_type = llm_decision.get("issue_type") or "Unclear Complaint - Needs Review"

        if not assigned_cat_id:
            new_name = llm_decision.get("proposed_name", f"Issue in {detected_room}")
            new_desc = llm_decision.get("proposed_description", f"Complaints regarding {final_entity}")
            issue_type = llm_decision.get("issue_type", new_name)
            direct_id = None if requires_review else category_manager.find_category_by_room_and_issue(
                registry, detected_room, new_name, entity_name=final_entity, issue_type=issue_type
            )
            if direct_id and category_manager.category_match_is_safe(
                registry, direct_id, detected_room, final_entity, final_type, issue_type,
                faiss_index, vector_metadata, query_emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
            ):
                assigned_cat_id = direct_id
                decision_reason = f"Verified exact-label match [{direct_id}]"
            else:
                assigned_cat_id = category_manager.add_category(
                    registry=registry,
                    category_name=new_name,
                    room_number=detected_room,
                    description=new_desc,
                    example_complaint=text,
                    entity_name=final_entity,
                    target_type=final_type,
                    issue_type=issue_type,
                    severity=llm_decision.get("severity", "Medium"),
                    urgency_reason=llm_decision.get("urgency_reason", ""),
                    recommended_owner=llm_decision.get("recommended_owner", ""),
                    severity_source=llm_decision.get("severity_source", "llm"),
                    requires_review=requires_review,
                    filepath=REGISTRY_JSON
                )
                decision_reason = f"LLM Created NEW Category for {final_entity} ({detected_room})"
                print(f"  • LLM Action: CREATE NEW [{assigned_cat_id}]: '{registry[assigned_cat_id]['category_name']}'")
        detected_entity = final_entity
        target_type = final_type

    # STEP 7: Update Counts & FAISS Index
    print("\n[Step 7] Updating Category Counts & Vector Store:")
    if decision_reason.startswith("FAISS Direct Match") or "Matched existing" in decision_reason or "Verified exact-label match" in decision_reason:
        category_manager.increment_category_count(
            registry, assigned_cat_id, text, REGISTRY_JSON
        )
        print(f"  • Incremented complaint count for [{assigned_cat_id}].")

    vector_store.add_complaint_vector(
        index=faiss_index,
        metadata=vector_metadata,
        embedding=query_emb,
        category_id=assigned_cat_id,
        room_number=detected_room,
        complaint_text=text,
        entity_name=detected_entity,
        target_type=target_type
    )
    vector_store.save_vector_store(faiss_index, vector_metadata, FAISS_INDEX_FILE, VECTOR_METADATA_FILE)

    cat_details = registry.get(assigned_cat_id, {})
    print("\n" + "=" * 70)
    print("                       FINAL CLASSIFICATION")
    print("=" * 70)
    print(f"Category ID:   {assigned_cat_id}")
    print(f"Category Name: {cat_details.get('category_name')}")
    print(f"Target Entity: {cat_details.get('entity_name')} ({cat_details.get('target_type')})")
    print(f"Location:      {cat_details.get('room_number')}")
    print(f"Total Count:   {cat_details.get('complaint_count')}")
    print(f"Unique Students: {category_manager.get_unique_student_count(cat_details)}")
    print(f"Severity:      {cat_details.get('severity')} (LLM base: {cat_details.get('severity_base')})")
    print(f"Why Urgent:    {cat_details.get('urgency_reason') or 'n/a'}")
    print(f"Owner:         {cat_details.get('recommended_owner') or 'n/a'}")
    print(f"Method:        {decision_reason}")
    print("=" * 70 + "\n")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        classify_single(" ".join(sys.argv[1:]))
    else:
        print("Enter a student complaint to test classification (or press Ctrl+C to exit):")
        try:
            user_input = input("Complaint text > ").strip()
            if user_input:
                classify_single(user_input)
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
