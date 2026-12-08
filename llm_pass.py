"""
llm_pass.py
LLM-only category, area, entity, and sensitivity classification for student complaints.
Supports Groq, xAI Grok, and OpenAI (no embeddings or FAISS).
"""

import json
import os
import re
import time
from dotenv import load_dotenv

import data_clean
import db

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROK_API_KEY = os.getenv("GROK_API_KEY", "").strip()
XAI_API_KEY = os.getenv("XAI_API_KEY", "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
CUSTOM_MODEL = os.getenv("LLM_MODEL", "").strip() or os.getenv("OPENAI_MODEL", "").strip()

SEVERITY_LEVELS = ["Low", "Medium", "High", "Critical"]
VALID_AREAS = db.VALID_AREAS
VALID_TARGET_TYPES = ("Faculty", "Lab", "Classroom", "General")

_CLIENT = None
_PROVIDER = None
_MODEL = None


def get_llm_client():
    """
    Initializes and returns (client, provider_name, model_name).
    Dynamically verifies available models on Groq to prevent 404 errors.
    """
    global _CLIENT, _PROVIDER, _MODEL
    if _CLIENT is not None:
        return _CLIENT, _PROVIDER, _MODEL

    groq_key = GROQ_API_KEY
    if not groq_key and GROK_API_KEY.startswith("gsk_"):
        groq_key = GROK_API_KEY

    if groq_key:
        try:
            from groq import Groq
            # Use our own rate-limit wait below instead of the SDK's opaque retries.
            client = Groq(api_key=groq_key, max_retries=0)

            try:
                available_models = [
                    m.id for m in client.models.list().data
                    if "whisper" not in m.id and "guard" not in m.id
                ]
            except Exception:
                available_models = []

            selected_model = None
            if CUSTOM_MODEL and CUSTOM_MODEL in available_models:
                selected_model = CUSTOM_MODEL
            else:
                preferred = [
                    "openai/gpt-oss-120b",
                    "openai/gpt-oss-20b",
                    "llama-3.3-70b-versatile",
                    "llama-3.1-8b-instant",
                    "qwen/qwen3.8-27b",
                    "mixtral-8x7b-32768",
                ]
                for p in preferred:
                    if p in available_models:
                        selected_model = p
                        break
                if not selected_model and available_models:
                    selected_model = available_models[0]
                elif not selected_model:
                    selected_model = CUSTOM_MODEL or "openai/gpt-oss-120b"

            _CLIENT = client
            _PROVIDER = "Groq"
            _MODEL = selected_model
            print(f"[LLM Provider] Connected to Groq API. Active Model: {_MODEL}")
            return _CLIENT, _PROVIDER, _MODEL

        except Exception as e:
            print(f"[LLM Warning] Could not initialize Groq client: {e}")

    xai_key = XAI_API_KEY or (GROK_API_KEY if not GROK_API_KEY.startswith("gsk_") else "")
    if xai_key:
        try:
            from openai import OpenAI
            _CLIENT = OpenAI(api_key=xai_key, base_url="https://api.x.ai/v1", max_retries=0)
            _PROVIDER = "xAI Grok"
            _MODEL = CUSTOM_MODEL or "grok-beta"
            print(f"[LLM Provider] Connected to xAI Grok API. Model: {_MODEL}")
            return _CLIENT, _PROVIDER, _MODEL
        except Exception as e:
            print(f"[LLM Warning] Could not initialize xAI Grok client: {e}")

    if OPENAI_API_KEY:
        try:
            from openai import OpenAI
            _CLIENT = OpenAI(api_key=OPENAI_API_KEY, max_retries=0)
            _PROVIDER = "OpenAI"
            _MODEL = CUSTOM_MODEL or "gpt-4o-mini"
            print(f"[LLM Provider] Connected to OpenAI API. Model: {_MODEL}")
            return _CLIENT, _PROVIDER, _MODEL
        except Exception as e:
            print(f"[LLM Warning] Could not initialize OpenAI client: {e}")

    return None, None, None


def _is_rate_limit_error(error: Exception) -> bool:
    if getattr(error, "status_code", None) == 429:
        return True
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) == 429


def _rate_limit_wait_seconds(error: Exception, attempt: int) -> float:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", {}) or {}
    retry_after_ms = headers.get("retry-after-ms")
    if retry_after_ms:
        try:
            return max(0.5, float(retry_after_ms) / 1000)
        except (TypeError, ValueError):
            pass
    retry_after = headers.get("retry-after")
    if retry_after:
        try:
            return max(0.5, float(retry_after))
        except (TypeError, ValueError):
            pass

    reset = headers.get("x-ratelimit-reset-tokens", "")
    if reset:
        units = {"ms": 0.001, "s": 1.0, "m": 60.0}
        matches = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m)", str(reset).casefold())
        if matches:
            return max(0.5, sum(float(value) * units[unit] for value, unit in matches))

    return float(min(60, 2 ** (attempt + 1)))


def _chat_completion_with_rate_limit_retry(client, *, max_attempts: int = 10, **request):
    """Retry temporary provider throttling, honoring reset headers when available."""
    for attempt in range(max_attempts):
        try:
            return client.chat.completions.create(**request)
        except Exception as error:
            if not _is_rate_limit_error(error) or attempt == max_attempts - 1:
                raise
            delay = _rate_limit_wait_seconds(error, attempt)
            print(f"[LLM Rate Limit] Waiting {delay:.1f}s for provider capacity, then retrying.")
            time.sleep(delay)


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _normalize_severity(value, default: str = "Medium") -> str:
    text = str(value or "").strip().title()
    if text in SEVERITY_LEVELS:
        return text
    aliases = {
        "Urgent": "Critical",
        "P0": "Critical",
        "P1": "High",
        "P2": "Medium",
        "P3": "Low",
        "Severe": "Critical",
        "Minor": "Low",
    }
    return aliases.get(text, default)


def _normalize_area(value) -> str:
    return db.normalize_area(value)


def _fill_fields(item: dict) -> dict:
    item["severity"] = _normalize_severity(item.get("severity"))
    item["area"] = _normalize_area(item.get("area"))
    item["urgency_reason"] = str(item.get("urgency_reason") or "").strip()
    item["recommended_owner"] = str(item.get("recommended_owner") or "").strip()
    item["severity_source"] = str(item.get("severity_source") or "llm")
    item["is_sensitive"] = bool(item.get("is_sensitive", False))
    item["unsure"] = bool(item.get("unsure", False))
    return item


def evidence_is_grounded(complaint_text: str, evidence: str, entity_name: str = "") -> bool:
    """Verify the LLM cited an exact non-trivial substring from the complaint (no embeddings)."""
    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()
    source = normalize(complaint_text)
    excerpt = normalize(evidence)
    entity = normalize(entity_name)
    if not source or len(excerpt) < 3 or excerpt not in source:
        return False
    if entity and entity != "general" and excerpt == entity:
        return False
    return True


def _build_known_entities_hint() -> str:
    cfg = data_clean.load_entities_config()
    faculty_list = list(cfg.get("faculty", {}).keys())
    labs_list = list(cfg.get("labs", {}).keys())
    return (
        f"Known Faculty Names (only these exact canonical faculty may be selected): {faculty_list}\n"
        "If a faculty complaint does not explicitly name exactly one listed person, do not guess: "
        "set entity_name to 'Unconfirmed faculty' (or 'Multiple faculty (review)') and unsure=true.\n"
        f"Known Labs: {labs_list}\n"
        "Classroom format examples: Room 101, Room 107, Room 204, Room 5A, Room 5DS, Room 1F02."
    )


def _needs_review_decision(
    complaint_id: str | None,
    complaint_text: str,
    entity_name: str,
    target_type: str,
    room_number: str,
    reason: str = "Classifier could not verify issue; HOD review required.",
) -> dict:
    entity = data_clean.canonicalize_entity_name(entity_name or "General")
    issue = "Unclear Complaint - Needs Review"
    proposed = f"{entity} - {issue}" if entity != "General" else issue
    return {
        "complaint_id": complaint_id,
        "entity_name": entity,
        "target_type": target_type if target_type in VALID_TARGET_TYPES else "General",
        "room_number": room_number or "General",
        "area": db.infer_area_from_text(complaint_text, target_type),
        "issue_type": issue,
        "proposed_name": proposed,
        "proposed_description": reason,
        "severity": "Medium",
        "urgency_reason": "Requires HOD classification review.",
        "recommended_owner": "Head of Department (HOD)",
        "severity_source": "needs_review",
        "is_sensitive": False,
        "unsure": True,
        "requires_review": True,
    }


def extract_complaint_details(
    complaint_text: str,
    room_number: str = "General",
    entity_name: str = "General",
    target_type: str = "General",
) -> dict:
    """
    Extract structured fields (target_type, entity_name, room_number, area,
    is_sensitive, issue_type, severity, evidence, unsure) for one complaint.
    If the LLM fails or is unsure, returns requires_review=True.
    """
    client, provider, model = get_llm_client()
    if not client:
        return _needs_review_decision(
            None, complaint_text, entity_name, target_type, room_number,
            reason="LLM unavailable; queued for HOD classification review.",
        )

    entities_hint = _build_known_entities_hint()
    prompt = f"""You are classifying one student complaint for an AIML department dashboard.

{entities_hint}

Student Complaint: "{complaint_text}"
Pre-extracted Location / Room: "{room_number}"
Pre-extracted Entity: "{entity_name}" (Type: {target_type})

Rules:
1. Ignore greetings, signatures, urgency labels, typos, and slang.
2. Separate ISSUE from ENTITY and LOCATION:
   - `target_type`: One of "Faculty", "Lab", "Classroom", or "General".
     Set "Faculty" ONLY when the complaint is about that teacher's teaching, grading, availability, communication, or conduct.
     If a teacher is only mentioned as context for equipment/room/Wi-Fi/exam scheduling, target the actual issue/location instead.
   - `entity_name`: Specific canonical faculty name, lab name, room name, or "General".
   - `room_number`: Exact room/lab (e.g. "Room 107", "AI Lab 1") or "General".
3. `area`: Choose the single best area from:
   - "attendance": attendance marking, updates, or shortage. Choose attendance even when ERP or a portal is mentioned.
   - "exam": exams and exam timetables, IA/internal tests, internal marks, results, or hall tickets. Choose exam even when ERP or a portal is mentioned.
   - "erp": ERP/student portal login, errors, pages not loading, or wrong portal data, except attendance and exam marks covered above.
   - "infrastructure": rooms, labs, equipment, internet, water, cleanliness, and facilities such as projectors, fans, AC, lights, chairs, PCs, power, washrooms, lifts, and printers.
   - "activities": events, clubs, fests, sports, and workshops.
   - "other": anything else, including teaching quality.
4. `is_sensitive`: Set true if the complaint alleges harassment, bias, abuse, discrimination, misconduct, bullying, threats, or insulting/offensive behavior. Otherwise false.
5. `unsure`: Set true if the complaint is too vague, ambiguous, or contradictory to classify reliably.
6. `issue_type`: Short concrete problem title (3-6 words). Never use "Miscellaneous" or "General Maintenance".
7. `evidence`: Exact short phrase copied verbatim from the complaint supporting `issue_type` (never just a person's name).
8. `severity`:
   - "Critical": safety hazard or blocked exam/graduation right now.
   - "High": imminent exam/submission deadline or core lab/teaching infrastructure unusable.
   - "Medium": recurring issue degrading learning with a workaround.
   - "Low": minor/cosmetic/comfort improvement.

Return strictly valid JSON only (no Markdown):
{{
  "target_type": "Faculty" | "Lab" | "Classroom" | "General",
  "entity_name": "string",
  "room_number": "string",
  "area": "attendance" | "exam" | "erp" | "infrastructure" | "activities" | "other",
  "is_sensitive": true | false,
  "unsure": true | false,
  "issue_type": "Short Specific Issue Title",
  "evidence": "Exact phrase from complaint",
  "proposed_name": "Clean Category Title",
  "proposed_description": "Clear 1-2 sentence summary",
  "severity": "Critical" | "High" | "Medium" | "Low",
  "urgency_reason": "One sentence explaining urgency",
  "recommended_owner": "Role/committee best placed to fix it"
}}"""

    try:
        response = _chat_completion_with_rate_limit_retry(
            client,
            model=model,
            messages=[
                {"role": "system", "content": "You are a precise academic complaint classifier. Respond with valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        parsed = json.loads(_strip_json_fences(response.choices[0].message.content))
        if not isinstance(parsed, dict):
            return _needs_review_decision(None, complaint_text, entity_name, target_type, room_number)

        parsed = _fill_fields(parsed)
        resolved_entity = data_clean.canonicalize_entity_name(parsed.get("entity_name") or entity_name or "General")
        parsed["entity_name"] = resolved_entity
        if parsed.get("target_type") not in VALID_TARGET_TYPES:
            parsed["target_type"] = target_type if target_type in VALID_TARGET_TYPES else "General"
        if not str(parsed.get("room_number") or "").strip():
            parsed["room_number"] = room_number or "General"

        grounded = evidence_is_grounded(complaint_text, parsed.get("evidence", ""), resolved_entity)
        parsed["requires_review"] = bool(parsed["unsure"]) or (not grounded)
        if not grounded:
            parsed["unsure"] = True
        return parsed
    except Exception as e:
        print(f"[LLM Warning] {provider or 'API'} extraction failed ({e}). Routing to HOD review.")
        return _needs_review_decision(
            None, complaint_text, entity_name, target_type, room_number,
            reason="LLM call failed; queued for HOD classification review.",
        )


def extract_complaints_batch(batch_complaints: list[dict]) -> list[dict]:
    """
    Extract structured fields for up to 10 complaints in ONE LLM call.
    Any item that fails parsing or grounding falls back to single extraction / HOD review.
    """
    if not batch_complaints:
        return []

    client, provider, model = get_llm_client()
    if not client:
        return [
            _needs_review_decision(
                item.get("complaint_id"),
                item.get("clean_text") or item.get("complaint_text", ""),
                item.get("entity_name", "General"),
                item.get("target_type", "General"),
                item.get("room_number", "General"),
                reason="LLM unavailable; queued for HOD classification review.",
            )
            for item in batch_complaints
        ]

    entities_hint = _build_known_entities_hint()
    compact_inputs = [
        {
            "complaint_id": item.get("complaint_id"),
            "text": item.get("clean_text") or item.get("complaint_text", ""),
            "pre_room": item.get("room_number", "General"),
            "pre_entity": item.get("entity_name", "General"),
            "pre_target_type": item.get("target_type", "General"),
        }
        for item in batch_complaints
    ]

    prompt = f"""You are classifying a batch of student complaints for an AIML department dashboard.

{entities_hint}

Rules:
1. Ignore greetings, signatures, urgency labels, typos, and slang.
2. Set `target_type` to "Faculty", "Lab", "Classroom", or "General".
   Set "Faculty" ONLY when the complaint is about that teacher's teaching, grading, availability, communication, or conduct.
   If a teacher is only context for equipment/room/Wi-Fi/scheduling, target the actual issue/location.
3. `area` MUST be one of: "attendance", "exam", "erp", "infrastructure", "activities", "other".
   Attendance marking, updates, and shortages always use "attendance", even if ERP is mentioned.
   Exams and exam timetables, IA/internal tests, internal marks, results, and hall tickets always use "exam", even if ERP is mentioned.
   Use "erp" for portal login/errors/pages not loading/wrong portal data, except attendance and exam marks.
   Use "infrastructure" for rooms, labs, equipment, internet, water, and cleanliness;
   "activities" for events, clubs, fests, sports, and workshops; "other" for anything else, including teaching quality.
4. `is_sensitive`: true if the complaint alleges harassment, bias, abuse, discrimination, misconduct, bullying, threats, or insulting behavior; otherwise false.
5. `unsure`: true if the complaint is vague, ambiguous, or uncertain; otherwise false.
6. `evidence`: exact short phrase copied from that complaint's text supporting `issue_type` (never just a person's name).
7. Preserve input order and return one JSON object per `complaint_id`.

Batch Inputs:
{json.dumps(compact_inputs, indent=2)}

Respond strictly with a valid JSON array only (no Markdown):
[
  {{
    "complaint_id": "string",
    "target_type": "Faculty" | "Lab" | "Classroom" | "General",
    "entity_name": "string",
    "room_number": "string",
    "area": "attendance" | "exam" | "erp" | "infrastructure" | "activities" | "other",
    "is_sensitive": true | false,
    "unsure": true | false,
    "issue_type": "Short Specific Issue Title",
    "evidence": "Exact short phrase from text",
    "proposed_name": "Clean Category Title",
    "proposed_description": "Clear 1-2 sentence summary",
    "severity": "Critical" | "High" | "Medium" | "Low",
    "urgency_reason": "One sentence explaining urgency",
    "recommended_owner": "Role/committee best placed to fix it"
  }}
]"""

    try:
        response = _chat_completion_with_rate_limit_retry(
            client,
            model=model,
            messages=[
                {"role": "system", "content": "You are a precise academic complaint classifier. Output a valid JSON array only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        parsed = json.loads(_strip_json_fences(response.choices[0].message.content))
        if isinstance(parsed, dict):
            parsed = [parsed]
        by_id = {
            str(item.get("complaint_id")): _fill_fields(item)
            for item in parsed
            if isinstance(item, dict) and item.get("complaint_id") is not None
        }
    except Exception as e:
        if getattr(e, "status_code", None) == 429:
            print(f"[LLM Warning] {provider or 'API'} rate limit reached. Sending this batch to HOD review.")
            return [
                _needs_review_decision(
                    item.get("complaint_id"),
                    item.get("clean_text") or item.get("complaint_text", ""),
                    item.get("entity_name", "General"),
                    item.get("target_type", "General"),
                    item.get("room_number", "General"),
                    reason="LLM provider rate limit reached; queued for HOD classification review.",
                )
                for item in batch_complaints
            ]
        print(f"[LLM Warning] {provider or 'API'} batch extraction failed ({e}). Falling back per item.")
        by_id = {}

    results = []
    for source in batch_complaints:
        cid = str(source.get("complaint_id"))
        text = source.get("clean_text") or source.get("complaint_text", "")
        pre_room = source.get("room_number", "General")
        pre_entity = source.get("entity_name", "General")
        pre_type = source.get("target_type", "General")

        decision = by_id.get(cid)
        if decision is None:
            decision = extract_complaint_details(text, pre_room, pre_entity, pre_type)
            decision["complaint_id"] = source.get("complaint_id")
        else:
            resolved_entity = data_clean.canonicalize_entity_name(decision.get("entity_name") or pre_entity or "General")
            decision["entity_name"] = resolved_entity
            if decision.get("target_type") not in VALID_TARGET_TYPES:
                decision["target_type"] = pre_type if pre_type in VALID_TARGET_TYPES else "General"
            if not str(decision.get("room_number") or "").strip():
                decision["room_number"] = pre_room or "General"
            grounded = evidence_is_grounded(text, decision.get("evidence", ""), resolved_entity)
            if not grounded:
                decision = extract_complaint_details(text, pre_room, pre_entity, pre_type)
                decision["complaint_id"] = source.get("complaint_id")
            else:
                decision["requires_review"] = bool(decision.get("unsure"))
        results.append(decision)
    return results


def decide_match_or_new(
    complaint_text: str,
    issue_type: str,
    target_type: str,
    entity_name: str,
    room_number: str,
    candidates: list[dict],
) -> dict:
    """
    Given ONLY existing categories with the same target_type, entity_name, and room_number,
    ask the LLM whether this complaint should MATCH one of them or create a NEW category.
    If the LLM fails or is unsure, returns requires_review=True (never auto-merges).
    """
    if not candidates:
        return {"action": "NEW", "category_id": None, "requires_review": False}

    client, provider, model = get_llm_client()
    if not client:
        return {"action": "NEW", "category_id": None, "requires_review": True}

    compact_candidates = [
        {
            "category_id": c["category_id"],
            "category_name": c["category_name"],
            "issue_type": c["issue_type"],
            "area": c["area"],
            "description": c["description"],
        }
        for c in candidates
    ]
    valid_ids = {c["category_id"] for c in candidates}

    prompt = f"""Decide if this student complaint is the SAME specific problem as one of the existing categories below.
All categories listed already share the same target_type ({target_type}), entity ({entity_name}), and room ({room_number}).

Student Complaint: "{complaint_text}"
Extracted Issue: "{issue_type}"

Existing Categories for ({target_type}, {entity_name}, {room_number}):
{json.dumps(compact_candidates, indent=2)}

Rules:
- Return action "MATCH" and the matching `category_id` ONLY if it is genuinely the same underlying issue / corrective action.
- Return action "NEW" and `category_id`: null if it is a distinct issue.
- Set `unsure`: true if you cannot tell confidently.

Return strictly valid JSON only (no Markdown):
{{
  "action": "MATCH" | "NEW",
  "category_id": "C..." | null,
  "unsure": true | false
}}"""

    try:
        response = _chat_completion_with_rate_limit_retry(
            client,
            model=model,
            messages=[
                {"role": "system", "content": "You match complaints to exact existing issue categories. Respond with valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        parsed = json.loads(_strip_json_fences(response.choices[0].message.content))
        if not isinstance(parsed, dict) or parsed.get("unsure"):
            return {"action": "NEW", "category_id": None, "requires_review": True}
        action = str(parsed.get("action") or "").strip().upper()
        cat_id = parsed.get("category_id")
        if action == "MATCH" and cat_id in valid_ids:
            return {"action": "MATCH", "category_id": cat_id, "requires_review": False}
        if action == "NEW":
            return {"action": "NEW", "category_id": None, "requires_review": False}
        return {"action": "NEW", "category_id": None, "requires_review": True}
    except Exception as e:
        print(f"[LLM Warning] {provider or 'API'} match decision failed ({e}). Routing to HOD review.")
        return {"action": "NEW", "category_id": None, "requires_review": True}
