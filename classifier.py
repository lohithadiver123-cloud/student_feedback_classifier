"""
classifier.py
Unified LLM-only complaint classification pipeline backed by SQLite (no embeddings or FAISS).
"""

import uuid
import data_clean
import db
import llm_pass
import unclassified_log


def _resolve_and_store_item(
    *,
    raw_text: str,
    clean_text: str,
    pre_room: str,
    pre_entity: str,
    pre_type: str,
    extracted: dict,
    external_id: str | None = None,
    student_id: str | None = None,
    source_file: str = "",
    is_demo: bool = False,
    db_path: str | None = None,
) -> dict:
    target_type = db.normalize_target_type(extracted.get("target_type") or pre_type)
    room_number = str(extracted.get("room_number") or "").strip() or pre_room or "General"
    if pre_room and pre_room != "General" and room_number.casefold() == "general":
        room_number = pre_room

    entity_name = str(extracted.get("entity_name") or pre_entity or "General").strip() or "General"
    if pre_entity and pre_entity != "General" and entity_name.casefold() == "general" and target_type != "Faculty":
        entity_name = pre_entity
    entity_name = data_clean.canonicalize_entity_name(entity_name)

    faculty_whitelist_review = False
    if target_type == "Faculty":
        entity_name, faculty_whitelist_review = data_clean.resolve_faculty_entity(raw_text, entity_name)

    issue_type = str(extracted.get("issue_type") or extracted.get("proposed_name") or "Unclear Complaint - Needs Review").strip()
    area = db.normalize_area(extracted.get("area"))
    is_sensitive = db.is_sensitive_complaint(
        target_type,
        raw_text,
        issue_type,
        llm_sensitive=bool(extracted.get("is_sensitive")),
    )
    requires_review = (
        bool(extracted.get("requires_review"))
        or bool(extracted.get("unsure"))
        or faculty_whitelist_review
        or is_sensitive
        or ("unclear complaint" in issue_type.casefold())
    )

    matched_category_id = None
    decision_method = "HOD Review Queue" if requires_review else "LLM New Category"

    if not requires_review:
        candidates = db.find_matching_candidates(target_type, entity_name, room_number, db_path=db_path)
        if candidates:
            match_res = llm_pass.decide_match_or_new(
                clean_text or raw_text,
                issue_type,
                target_type,
                entity_name,
                room_number,
                candidates,
            )
            if match_res.get("requires_review"):
                requires_review = True
                decision_method = "HOD Review Queue (Match Uncertain)"
            elif match_res.get("action") == "MATCH" and match_res.get("category_id"):
                matched_category_id = match_res["category_id"]
                decision_method = f"LLM Match [{matched_category_id}]"

    stored = db.record_classified_complaint(
        raw_text=raw_text,
        clean_text=clean_text,
        external_id=external_id,
        student_id=student_id,
        matched_category_id=matched_category_id,
        category_name=str(extracted.get("proposed_name") or issue_type),
        issue_type=issue_type,
        area=area,
        target_type=target_type,
        entity_name=entity_name,
        room_number=room_number,
        description=str(extracted.get("proposed_description") or f"Complaints regarding {issue_type}."),
        severity=str(extracted.get("severity") or "Medium"),
        severity_source=str(extracted.get("severity_source") or "llm"),
        urgency_reason=str(extracted.get("urgency_reason") or ""),
        recommended_owner=str(extracted.get("recommended_owner") or ""),
        requires_review=requires_review,
        is_sensitive=is_sensitive,
        is_demo=is_demo,
        source_file=source_file,
        db_path=db_path,
    )
    stored["decision_method"] = decision_method
    return stored


def classify_and_store_text(
    raw_text: str,
    *,
    room_hint: str = "",
    student_id: str | None = None,
    external_id: str | None = None,
    source_file: str = "live_submission",
    is_demo: bool = False,
    db_path: str | None = None,
    log_noise: bool = True,
) -> dict:
    """Clean, split, noise-filter, classify with LLM-only pipeline, and store in SQLite."""
    cleaned = data_clean.clean_text(raw_text)
    fragments = data_clean.split_complaints(cleaned) if cleaned else []
    if not fragments:
        fragments = [str(raw_text or "").strip()]

    results = []
    noise_records = []
    base_ext_id = external_id or f"LIVE-{uuid.uuid4().hex[:10]}"

    for idx, fragment in enumerate(fragments, start=1):
        noise_reason = data_clean.classify_noise(fragment)
        if noise_reason:
            noise_records.append({
                "complaint_id": f"{base_ext_id}.{idx}" if len(fragments) > 1 else base_ext_id,
                "student_id": student_id,
                "raw_text": fragment,
                "reason": noise_reason,
                "source_file": source_file,
            })
            continue

        frag_clean = data_clean.clean_text(fragment) or fragment
        pre_room = data_clean.extract_room_number(fragment, default_room=room_hint)
        pre_entity, pre_type = data_clean.extract_entity_and_type(fragment, pre_room)
        extracted = llm_pass.extract_complaint_details(
            frag_clean, pre_room, entity_name=pre_entity, target_type=pre_type
        )
        stored = _resolve_and_store_item(
            raw_text=fragment if len(fragments) > 1 else str(raw_text).strip(),
            clean_text=frag_clean,
            pre_room=pre_room,
            pre_entity=pre_entity,
            pre_type=pre_type,
            extracted=extracted,
            external_id=f"{base_ext_id}.{idx}" if len(fragments) > 1 else base_ext_id,
            student_id=student_id,
            source_file=source_file,
            is_demo=is_demo,
            db_path=db_path,
        )
        results.append(stored)

    if noise_records and log_noise:
        unclassified_log.append_noise(noise_records)

    if not results:
        return {
            "skipped": True,
            "reason": noise_records[0]["reason"] if noise_records else "empty_or_unusable",
            "items": [],
        }

    return {
        "skipped": False,
        "count": len(results),
        "requires_review": any(item.get("requires_review") for item in results),
        "is_sensitive": any(item.get("is_sensitive") for item in results),
        "items": results,
    }


def classify_and_store_batch(
    records: list[dict],
    *,
    source_file: str = "",
    db_path: str | None = None,
    batch_size: int = 5,
) -> list[dict]:
    """Classify pre-cleaned CSV records in batches of `batch_size` and store in SQLite."""
    stored_items = []
    for start in range(0, len(records), batch_size):
        chunk = records[start:start + batch_size]
        extracted_list = llm_pass.extract_complaints_batch(chunk)
        for comp, extracted in zip(chunk, extracted_list):
            stored = _resolve_and_store_item(
                raw_text=comp["complaint_text"],
                clean_text=comp.get("clean_text") or comp["complaint_text"],
                pre_room=comp.get("room_number", "General"),
                pre_entity=comp.get("entity_name", "General"),
                pre_type=comp.get("target_type", "General"),
                extracted=extracted,
                external_id=str(comp.get("complaint_id") or ""),
                student_id=comp.get("student_id"),
                source_file=source_file,
                is_demo=bool(comp.get("is_demo")),
                db_path=db_path,
            )
            stored_items.append(stored)
    return stored_items
