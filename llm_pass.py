"""
llm_pass.py
Handles LLM-powered category & entity discovery for College / Academic Grievances.
Supports Groq (Auto-detects active models), xAI Grok, and OpenAI.
Separates Issue Type + Specific Entity (Faculty / Lab / Room) so HOD & Faculty views work seamlessly.
"""

import json
import os
import re
from dotenv import load_dotenv

import data_clean

# Load environment variables from .env
load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROK_API_KEY = os.getenv("GROK_API_KEY", "").strip()
XAI_API_KEY = os.getenv("XAI_API_KEY", "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
CUSTOM_MODEL = os.getenv("LLM_MODEL", "").strip() or os.getenv("OPENAI_MODEL", "").strip()

# Top-K category retrieval: only the closest existing categories (plus same entity/room
# matches) are sent to the LLM, so prompt size stays flat as the registry grows.
TOP_K_LLM_CANDIDATES = int(os.getenv("LLM_TOP_K_CANDIDATES", "15"))
MAX_BATCH_LLM_CANDIDATES = int(os.getenv("LLM_MAX_BATCH_CANDIDATES", "40"))
SEVERITY_LEVELS = ["Low", "Medium", "High", "Critical"]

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
            client = Groq(api_key=groq_key)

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
                    "mixtral-8x7b-32768"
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
            _CLIENT = OpenAI(api_key=xai_key, base_url="https://api.x.ai/v1")
            _PROVIDER = "xAI Grok"
            _MODEL = CUSTOM_MODEL or "grok-beta"
            print(f"[LLM Provider] Connected to xAI Grok API. Model: {_MODEL}")
            return _CLIENT, _PROVIDER, _MODEL
        except Exception as e:
            print(f"[LLM Warning] Could not initialize xAI Grok client: {e}")

    if OPENAI_API_KEY:
        try:
            from openai import OpenAI
            _CLIENT = OpenAI(api_key=OPENAI_API_KEY)
            _PROVIDER = "OpenAI"
            _MODEL = CUSTOM_MODEL or "gpt-4o-mini"
            print(f"[LLM Provider] Connected to OpenAI API. Model: {_MODEL}")
            return _CLIENT, _PROVIDER, _MODEL
        except Exception as e:
            print(f"[LLM Warning] Could not initialize OpenAI client: {e}")

    return None, None, None


# =====================================================================
# Academic Taxonomy Fallback (Runs if API is unavailable)
# =====================================================================

ACADEMIC_TAXONOMY = [
    (r"\b(?:gpu|cuda|vram|workstation|cnn|training|deep learning lab)\b",
     "GPU & Computing Resource Bottleneck",
     "Students reporting insufficient GPUs, CUDA errors, or training queue delays."),
    (r"\b(?:pip\s+install|package|library|dependencies|filters? block)\b",
     "Lab Network Blocking Python Packages",
     "Firewall or network filtering preventing pip package installation."),
    (r"\b(?:ram|hangs|restart|crash|slow|8\s*gb|boot)\b",
     "Lab PC Slow Boot & System Crashes",
     "Lab computers freezing, restarting during experiments, or booting slowly."),
    (r"\b(?:socket|plug|charging|extension\s+board|power)\b",
     "Dead Electrical Sockets / Charging Ports",
     "Insufficient or non-functioning power outlets at student workstations."),
    (r"\b(?:close|timing|5\s*pm|evening\s+access|night\s+access|weekend)\b",
     "Early Lab Closure Restricting Work",
     "Labs closing before long-running training or project sessions finish."),
    (r"\b(?:quiz|marks|internal\s+test|uploaded|mid-sem|viva)\b",
     "Delayed Quiz & Assessment Marks",
     "Marks for quizzes, viva, or lab records not uploaded on time."),
    (r"\b(?:coding\s+style|arbitrary|random|rubric|transparent)\b",
     "Unclear Grading Rubric & Style Deductions",
     "Students losing marks due to unannounced grading criteria."),
    (r"\b(?:revaluation|paper\s+check|review\s+marks)\b",
     "Unresponsive Revaluation Process",
     "Unclear revaluation workflow and unanswered student queries."),
    (r"\b(?:lab\s+record|ta|teaching\s+assistant|corrections?)\b",
     "Delayed Lab Record Verification",
     "Delays in lab record evaluation and feedback."),
    (r"\b(?:guide|mentor|travelling|meet|guidance|co-guide)\b",
     "Project Guide Inaccessibility",
     "Faculty mentor unavailable or missing co-guide assignment."),
    (r"\b(?:review\s+slots?|postponed|schedule|rescheduled)\b",
     "Postponed Project Review Schedules",
     "Project evaluation dates rescheduled without prior notice."),
    (r"\b(?:fast|pace|theory|hands-on|coding\s+examples?|derivations?|practical)\b",
     "Teaching Pace & Lack of Hands-on Coding",
     "Lectures moving too fast or lacking practical coding examples."),
    (r"\b(?:skipped|question\s+bank|portions?|syllabus)\b",
     "Skipped Syllabus Topics in Exams",
     "Topics skipped during classes appearing in exam question banks."),
    (r"\b(?:elective|llm|prompt\s+design|mlops|docker|workshops?)\b",
     "Demand for Modern AI Electives & Workshops",
     "Requests for electives and workshops on LLMs, MLOps, and deployment."),
    (r"\b(?:projector|dim|flicker|screen|hdmi|digital\s+board)\b",
     "Projector / Display Malfunction",
     "Classroom projector or digital board dim, flickering, or missing adapters."),
    (r"\b(?:mic|microphone|sound|speaker|audio)\b",
     "Audio & Microphone Malfunction",
     "Classroom or seminar hall audio systems malfunctioning."),
    (r"\b(?:fan|ac|air\s+conditioner|cooling|heat)\b",
     "Fan / AC & Ventilation Issue",
     "Non-working ceiling fans, AC cooling issues, or excessive classroom heat."),
    (r"\b(?:water\s+dispenser|drinking\s+water|cooler|tap|leak|pipe)\b",
     "Drinking Water / Plumbing Issue",
     "Water dispensers empty/warm or leaking pipes and taps."),
    (r"\b(?:chairs?|seats?|benches|broken\s+chair)\b",
     "Broken Seating & Classroom Furniture",
     "Damaged chairs or overcrowded benches in classrooms."),
    (r"\b(?:wi-fi|wifi|disconnect|bandwidth|portal|login|jupyterhub|github)\b",
     "Campus Wi-Fi & Portal Connectivity Issue",
     "Wi-Fi disconnects, blocked GitHub, or LMS/JupyterHub login errors.")
]


def _rule_based_topic_and_description(
    complaint_text: str,
    room_number: str,
    entity_name: str = "General",
    target_type: str = "General"
) -> tuple[str, str, str]:
    """
    Returns (proposed_name, issue_type, description).
    Ensures specific entity & room names are preserved cleanly.
    """
    t_lower = complaint_text.lower()
    issue_type = "Unclear Complaint - Needs Review"
    desc = "Student feedback requires manual review to identify the concrete issue."

    for pattern, title, base_desc in ACADEMIC_TAXONOMY:
        if re.search(pattern, t_lower):
            issue_type = title
            desc = base_desc
            break

    if entity_name and entity_name != "General" and target_type == "Faculty":
        if room_number and room_number != "General":
            name = f"{entity_name} - {issue_type} - {room_number}"
            desc = f"{desc} Specifically involves {entity_name} in {room_number}."
        else:
            name = f"{entity_name} - {issue_type}"
            desc = f"{desc} Specifically involves {entity_name}."
    elif room_number and room_number != "General":
        name = f"{issue_type} - {room_number}"
        desc = f"{desc} Located at {room_number}."
    else:
        name = issue_type

    return name, issue_type, desc


def _build_known_entities_hint() -> str:
    cfg = data_clean.load_entities_config()
    faculty_list = list(cfg.get("faculty", {}).keys())
    labs_list = list(cfg.get("labs", {}).keys())
    return (
        f"Known Faculty Names (only these exact canonical faculty may be selected): {faculty_list}\n"
        "Faculty name examples: 'Mrs Surabhi' -> 'Prof. Surabhi'; 'Mohammed Thair Mirji' -> 'Prof. Mohamed Thair Mirji'; 'Jovian Deglus' -> 'Prof. Jovian Deglus'; 'Sanjay sir' -> 'Prof. Sanjay'; 'Ms Vinutha' -> 'Prof. Vinutha'; 'Syed sir' -> 'Prof. Syed'; 'Nanda sir' -> 'Prof. Nanda'.\n"
        "If a faculty complaint does not explicitly name exactly one listed person, do not guess or choose another person: use entity_name 'Unconfirmed faculty' (or 'Multiple faculty (review)' if several listed people are named) and action CREATE_NEW. This routes the complaint to HOD review.\n"
        f"Known Labs: {labs_list}\n"
        f"Classroom format examples: Room 101, Room 102, Room 201, Room 5A, Room 5B, Room 5DS, Room 3A, Room 6DS, Room 1F02, Room 2F02."
    )


# =====================================================================
# Severity, Ownership & Top-K Candidate Retrieval
# =====================================================================

OWNER_IT_DEPT = "IT Systems & Hardware Lab Administrator"
OWNER_EXAM_DEPT = "Department Examination & Evaluation Committee"
OWNER_MAINTENANCE = "Campus Maintenance & Estate Operations"
OWNER_CURRICULUM = "Academic Curriculum & Faculty Coordinator"
OWNER_ADMIN = "Department Administration"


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
    if text in aliases:
        return aliases[text]
    if text:
        print(f"[Severity Warning] Unknown model severity {value!r}; using {default}.")
    return default


def _fill_severity_fields(item: dict) -> dict:
    """Ensures the LLM output always carries severity, urgency reason, owner and source."""
    item["severity"] = _normalize_severity(item.get("severity"))
    item["urgency_reason"] = str(item.get("urgency_reason") or "").strip()
    item["recommended_owner"] = str(item.get("recommended_owner") or "").strip()
    item["severity_source"] = str(item.get("severity_source") or "llm")
    return item


def evidence_is_grounded(complaint_text: str, evidence: str, issue_type: str) -> bool:
    """Require an exact excerpt that is semantically related to the issue label."""
    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()
    source, excerpt, topic = normalize(complaint_text), normalize(evidence), normalize(issue_type)
    if not source or not excerpt or not topic or excerpt not in source:
        return False
    try:
        import numpy as np
        import embeddings
        vectors = embeddings.generate_embeddings([excerpt, topic])
        return float(np.dot(vectors[0], vectors[1])) >= float(
            os.getenv("EVIDENCE_TOPIC_SIMILARITY_THRESHOLD", "0.38")
        )
    except Exception as exc:
        print(f"[Grounding Warning] Could not verify evidence semantics ({exc}).")
        return False


def _needs_review_decision(
    complaint_id: str | None,
    entity_name: str,
    target_type: str,
    room_number: str,
) -> dict:
    """Safe fallback when the model cannot ground a specific issue in the text."""
    entity = data_clean.canonicalize_entity_name(entity_name or "General")
    issue = "Unclear Complaint - Needs Review"
    proposed = f"{entity} - {issue}" if entity != "General" else issue
    return {
        "complaint_id": complaint_id,
        "action": "CREATE_NEW",
        "category_id": None,
        "matched_category_id": None,
        "entity_name": entity,
        "target_type": target_type or "General",
        "room_number": room_number or "General",
        "issue_type": issue,
        "proposed_name": proposed,
        "proposed_description": "The classifier could not verify a specific issue from the complaint. HOD review is required.",
        "severity": "Medium",
        "urgency_reason": "Classification needs human review before prioritization.",
        "recommended_owner": "Head of Department (HOD)",
        "severity_source": "needs_review",
        "requires_review": True,
    }


def _fallback_severity_fields(complaint_text: str) -> tuple[str, str, str]:
    """Rule-based severity used only when no LLM is reachable."""
    text = str(complaint_text or "").lower()
    if re.search(r"\b(hazard|fire|shock|live\s+wire|injur|unsafe|slippery|safety)\b", text):
        return (
            "Critical",
            "Potential safety hazard, so it needs same-day campus action.",
            OWNER_MAINTENANCE,
        )
    if re.search(r"\b(exam|exams|tomorrow|today|deadline|viva|result|results|credit|credits|graduat)\b", text):
        return (
            "High",
            "Tied to an exam, result or credit deadline, so delay has academic consequences.",
            OWNER_EXAM_DEPT,
        )
    if re.search(r"\b(gpu|server|wifi|wi-fi|internet|socket|power|portal|login|package|pip)\b", text):
        return (
            "High",
            "Blocks routine lab or academic work until it is fixed.",
            OWNER_IT_DEPT,
        )
    if re.search(r"\b(projector|mic|microphone|audio|fan|ac|water|chair|bench|light|lift)\b", text):
        return (
            "Medium",
            "Facility issue that degrades classes or lab sessions but has a workaround.",
            OWNER_MAINTENANCE,
        )
    return (
        "Low",
        "General feedback without an immediate academic or safety impact.",
        OWNER_ADMIN,
    )


def _candidate_entry(cat_id: str, info: dict) -> dict:
    """Compact prompt representation of a registry category."""
    return {
        "category_id": cat_id,
        "category_name": info.get("category_name"),
        "issue_type": info.get("issue_type", ""),
        "target_type": info.get("target_type", "General"),
        "entity_name": info.get("entity_name", "General"),
        "room_number": info.get("room_number", "General"),
        "description": info.get("description"),
    }


def build_candidate_registry(
    existing_registry: dict,
    faiss_index,
    vector_metadata: dict,
    queries: list[dict],
    k: int | None = None,
    max_total: int | None = None
) -> dict:
    """
    Builds the compact candidate set used in an LLM prompt.

    Each query is a dict with `embedding`, `entity_name` and `room_number`. For every query
    we take the Top-K closest existing categories from FAISS and add every category that
    shares the same entity_name or room_number, so the LLM can still match on identity even
    when the embedding is weak.
    """
    import vector_store  # local import keeps llm_pass usable without FAISS installed

    k = k or TOP_K_LLM_CANDIDATES
    ordered_ids: list[str] = []
    seen: set[str] = set()

    def _add(cat_id: str) -> None:
        if (
            cat_id in existing_registry
            and not existing_registry[cat_id].get("is_demo")
            and cat_id not in seen
        ):
            seen.add(cat_id)
            ordered_ids.append(cat_id)

    for query in queries:
        embedding = query.get("embedding")
        if embedding is not None:
            for hit in vector_store.search_top_k_categories(
                faiss_index, vector_metadata, embedding, k=k
            ):
                _add(hit["category_id"])

        entity = str(query.get("entity_name") or "General").strip().lower()
        room = str(query.get("room_number") or "General").strip().lower()
        for cat_id, info in existing_registry.items():
            same_entity = entity != "general" and str(
                info.get("entity_name", "General")
            ).strip().lower() == entity
            same_room = room != "general" and str(
                info.get("room_number", "General")
            ).strip().lower() == room
            if same_entity or same_room:
                _add(cat_id)

    if not ordered_ids and existing_registry:
        # No FAISS vectors yet (e.g. fresh index): fall back to a small slice of the registry.
        ordered_ids = [
            cat_id for cat_id, info in existing_registry.items()
            if isinstance(info, dict) and not info.get("is_demo")
        ][:k]

    if max_total:
        ordered_ids = ordered_ids[:max_total]

    return {cat_id: existing_registry[cat_id] for cat_id in ordered_ids}


# =====================================================================
# LLM Category Discovery (Batches of up to 10)
# =====================================================================

def discover_categories_batch(
    batch_complaints: list[dict],
    existing_registry: dict,
    candidate_registry: dict | None = None
) -> list[dict]:
    """
    Processes up to 10 complaints in ONE LLM call.
    Extracts structured (issue_type, target_type, entity_name, room_number, proposed_name,
    proposed_description, severity, urgency_reason, recommended_owner).

    `candidate_registry` is the Top-K subset returned by build_candidate_registry(); when it
    is omitted the full registry is used (small registries only).
    """
    client, provider, model = get_llm_client()
    prompt_registry = candidate_registry if candidate_registry is not None else existing_registry

    if client:
        try:
            existing_summary = [
                _candidate_entry(cid, cinfo)
                for cid, cinfo in prompt_registry.items()
            ]

            entities_hint = _build_known_entities_hint()

            prompt = f"""You are classifying student complaints into structured, actionable issue categories for an HOD and Faculty dashboard.

{entities_hint}

CLASSIFICATION RULES:
1. Ignore greetings, signatures, urgency labels ("[High]"), typos, and slang. Classify the real underlying problem.
2. Separate ISSUE from ENTITY and LOCATION:
   - `issue_type`: Short, concrete problem name (e.g., "Teaching Pace Too Fast", "Delayed Quiz Marks", "Unresponsive to Project Emails", "Broken Ceiling Fan", "Insufficient Charging Ports", "GPU Queue Bottleneck").
   - `target_type`: One of `"Faculty"`, `"Lab"`, `"Classroom"`, or `"General"`.
   - `entity_name`: Specific person, lab, or classroom (e.g. `"Prof. Basva"`, `"Prof. Kulkarni"`, `"AI Lab 1"`, `"Room 5A"`, or `"General"`).
   - `room_number`: Exact room/lab from input or text (e.g. `"Room 5A"`, `"AI Lab 1"`, `"Room 1F02"`, or `"General"`).
3. FACULTY / PERSON RULE:
   - Set `target_type` to `"Faculty"` only when the complaint is about that person's teaching, communication, supervision, or conduct.
   - If a person is only mentioned as context for a lab, room, or equipment issue, target the actual issue and its location instead.
   - Normalize faculty names using the known entity hints when possible.
   - NEVER merge complaints about two DIFFERENT teachers (e.g. Prof. Basva vs Prof. Iyer)!
4. LOCATION RULE:
   - Complaints in different rooms/labs (e.g. Room 101 vs Room 102, Room 5A vs Room 5DS, AI Lab 1 vs AI Lab 2) MUST NEVER be merged!
5. MATCH an existing category ONLY when ALL match:
   a. Same `entity_name` (exact same person/lab/room); AND
   b. Same `room_number`; AND
   c. Same specific `issue_type` / corrective action.
6. NEVER use umbrella names like "General Maintenance", "Miscellaneous", or "General Academic Grievance". For vague junk ("too many problems", "test"), use `issue_type`: "Unclear Complaint - Needs Review".
7. Format `proposed_name` cleanly:
   - For Faculty: `"<Entity> - <Issue Type>"` (or `"<Entity> - <Issue Type> - <Room>"` if room is given)
   - For Room/Lab: `"<Issue Type> - <Room>"`
   - For General: `"<Issue Type>"`
8. Preserve input order and return exactly one object per input complaint.
9. SEVERITY (true urgency, judged from meaning, never from keywords):
   - `Critical`: safety hazard, or an exam / credit / graduation deadline is blocked right now.
   - `High`: imminent academic deadline (exam, viva, submission within days) or core lab/teaching infrastructure unusable.
   - `Medium`: recurring problem that degrades learning but has a workaround.
   - `Low`: cosmetic, comfort, or optional improvement.
   `urgency_reason` must be ONE short sentence citing the actual deadline/risk (e.g. "Exam is tomorrow and the marks portal is blocked"), never a list of keywords.
   `recommended_owner` must name the single role/committee best placed to act (e.g. "IT Systems & Hardware Lab Administrator", "Department Examination & Evaluation Committee", or the faculty name for teaching issues).
10. Add `evidence` as an exact short phrase copied from this complaint that directly supports `issue_type`. Never use a person's name alone as issue evidence.

Existing Categories (Top {len(existing_summary)} candidates retrieved for this batch, out of {len(existing_registry)} total; only these may be matched):
{json.dumps(existing_summary, indent=2)}

Batch of Complaints to Process:
{json.dumps(batch_complaints, indent=2)}

Respond strictly with a valid JSON array only (no Markdown):
[
  {{
    "complaint_id": "string",
    "room_number": "string",
    "entity_name": "string",
    "target_type": "Faculty" | "Lab" | "Classroom" | "General",
    "issue_type": "Short Specific Issue Title",
    "evidence": "Exact short phrase from the complaint supporting the issue_type",
    "action": "MATCH" or "CREATE_NEW",
    "matched_category_id": "C1" or null,
    "proposed_name": "Clean Executive Category Title",
    "proposed_description": "Clear 1-2 sentence explanation for the HOD",
    "severity": "Critical" | "High" | "Medium" | "Low",
    "urgency_reason": "One sentence explaining the real-world urgency",
    "recommended_owner": "Role / committee best placed to fix it"
  }}
]"""

            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "You are a precise academic complaint classifier. Always output valid JSON array only."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.0
            )

            raw_content = response.choices[0].message.content.strip()
            if raw_content.startswith("```"):
                raw_content = re.sub(r"^```(?:json)?\s*", "", raw_content)
                raw_content = re.sub(r"\s*```$", "", raw_content)

            parsed = json.loads(raw_content)
            if isinstance(parsed, dict):
                parsed = [parsed]
            parsed = [_fill_severity_fields(item) for item in parsed if isinstance(item, dict)]
            decisions_by_id = {
                str(item.get("complaint_id")): item
                for item in parsed if item.get("complaint_id") is not None
            }
            safe_results = []
            for source in batch_complaints:
                complaint_id = str(source.get("complaint_id"))
                decision = decisions_by_id.get(complaint_id)
                text = source.get("clean_text") or source.get("complaint_text", "")
                if decision is not None:
                    decision["entity_name"] = data_clean.canonicalize_entity_name(
                        decision.get("entity_name") or source.get("entity_name", "General")
                    )
                if decision is None or not evidence_is_grounded(
                    text,
                    (decision or {}).get("evidence", ""),
                    (decision or {}).get("issue_type", ""),
                ):
                    print(f"[Grounding] Reclassifying {complaint_id} without category suggestions.")
                    single = classify_or_propose_category(
                        text,
                        source.get("room_number", "General"),
                        existing_registry,
                        entity_name=source.get("entity_name", "General"),
                        target_type=source.get("target_type", "General"),
                        candidate_registry={},
                        _grounding_retry=True,
                    )
                    decision = {
                        **single,
                        "complaint_id": source.get("complaint_id"),
                        "matched_category_id": single.get("matched_category_id") or single.get("category_id"),
                    }
                else:
                    decision["complaint_id"] = source.get("complaint_id")
                    decision["matched_category_id"] = decision.get("matched_category_id")
                safe_results.append(decision)
            print(f"[LLM API] Successfully processed batch using {provider} ({model}).")
            return safe_results

        except Exception as e:
            print(f"[LLM Warning] {provider or 'API'} call failed ({e}). Falling back to local taxonomy logic.")

    # Local Rule-based Discovery Fallback
    results = []
    for item in batch_complaints:
        cid = item.get("complaint_id")
        text = item.get("clean_text") or item.get("complaint_text")
        room = item.get("room_number", "General")
        entity = item.get("entity_name", "General")
        t_type = item.get("target_type", "General")

        prop_name, issue_type, prop_desc = _rule_based_topic_and_description(text, room, entity, t_type)
        fb_severity, fb_reason, fb_owner = _fallback_severity_fields(text)

        results.append({
            "complaint_id": cid,
            "room_number": room,
            "entity_name": entity,
            "target_type": t_type,
            "issue_type": issue_type,
            "action": "CREATE_NEW",
            "matched_category_id": None,
            "proposed_name": prop_name,
            "proposed_description": prop_desc,
            "severity": fb_severity,
            "urgency_reason": fb_reason,
            "recommended_owner": fb_owner,
            "severity_source": "rule_fallback",
            "requires_review": True,
        })

    return results


# =====================================================================
# LLM Single Complaint Classification
# =====================================================================

def classify_or_propose_category(
    complaint_text: str,
    room_number: str,
    existing_registry: dict,
    entity_name: str = "General",
    target_type: str = "General",
    candidate_registry: dict | None = None,
    _grounding_retry: bool = False,
) -> dict:
    """
    Classifies a single complaint when FAISS misses or entities differ.

    `candidate_registry` is the Top-K subset returned by build_candidate_registry(); when it
    is omitted the full registry is used (small registries only).
    """
    client, provider, model = get_llm_client()
    prompt_registry = candidate_registry if candidate_registry is not None else existing_registry

    if client:
        try:
            candidates = [
                _candidate_entry(cid, cinfo)
                for cid, cinfo in prompt_registry.items()
            ]

            entities_hint = _build_known_entities_hint()

            prompt = f"""You are classifying one student complaint into a structured, actionable category for an HOD and Faculty dashboard.

{entities_hint}

Student Complaint: "{complaint_text}"
Pre-extracted Location / Room: "{room_number}"
Pre-extracted Entity: "{entity_name}" (Type: {target_type})

Existing Categories (Top {len(candidates)} closest candidates out of {len(existing_registry)} total; only these may be matched):
{json.dumps(candidates, indent=2)}

Rules:
1. Ignore greetings, signatures, urgency labels, typos, and slang.
2. Set `target_type="Faculty"` only when the complaint is about that person's teaching, communication, supervision, or conduct. If a person is only mentioned as context for a lab, room, or equipment issue, target that actual issue and location instead. Normalize faculty names using the known entity hints. Never merge complaints about two different teachers.
3. Never merge complaints from different rooms/labs (e.g. 101 vs 102, 5A vs 5DS, AI Lab 1 vs AI Lab 2).
4. Choose MATCH only if an existing category has the EXACT SAME `entity_name`, SAME `room_number`, AND SAME `issue_type`.
5. If no match, choose CREATE_NEW with a short, specific `issue_type` and clean `proposed_name`.
6. For vague complaints ("too many problems", "test"), use `issue_type`: "Unclear Complaint - Needs Review".
7. SEVERITY (true urgency, judged from meaning, never from keywords):
   - `Critical`: safety hazard, or an exam / credit / graduation deadline blocked right now.
   - `High`: imminent academic deadline (exam, viva, submission within days) or core lab/teaching infrastructure unusable.
   - `Medium`: recurring problem that degrades learning but has a workaround.
   - `Low`: cosmetic, comfort, or optional improvement.
   `urgency_reason` must be ONE short sentence citing the actual deadline/risk, not a keyword list.
   `recommended_owner` must name the single role/committee best placed to act.
8. Add `evidence` as an exact short phrase copied from this complaint that directly supports `issue_type`. Never use a person's name alone as issue evidence.

Return strictly valid JSON only:
{{
  "action": "MATCH" or "CREATE_NEW",
  "category_id": "C..." or null,
  "entity_name": "string",
  "target_type": "Faculty" | "Lab" | "Classroom" | "General",
  "issue_type": "Short Specific Issue Title",
  "evidence": "Exact short phrase from the complaint supporting the issue_type",
  "proposed_name": "Clean Executive Category Title",
  "proposed_description": "Clear 1-2 sentence explanation for the HOD",
  "severity": "Critical" | "High" | "Medium" | "Low",
  "urgency_reason": "One sentence explaining the real-world urgency",
  "recommended_owner": "Role / committee best placed to fix it"
}}"""

            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "You are a precise complaint classification assistant. Always respond strictly in valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.0
            )

            raw = response.choices[0].message.content.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw)

            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return _needs_review_decision(None, entity_name, target_type, room_number)
            parsed = _fill_severity_fields(parsed)
            parsed["entity_name"] = data_clean.canonicalize_entity_name(
                parsed.get("entity_name") or entity_name
            )
            if (
                candidate_registry is not None
                and parsed.get("action") == "MATCH"
                and parsed.get("category_id") not in candidate_registry
            ):
                parsed["action"] = "CREATE_NEW"
                parsed["category_id"] = None
            if evidence_is_grounded(
                complaint_text, parsed.get("evidence", ""), parsed.get("issue_type", "")
            ):
                return parsed
            if not _grounding_retry:
                print("[Grounding] Retrying without category suggestions.")
                return classify_or_propose_category(
                    complaint_text, room_number, existing_registry,
                    entity_name=entity_name, target_type=target_type,
                    candidate_registry={}, _grounding_retry=True,
                )
            return _needs_review_decision(
                None, parsed.get("entity_name", entity_name),
                parsed.get("target_type", target_type),
                parsed.get("room_number", room_number),
            )

        except Exception as e:
            print(f"[LLM Warning] {provider or 'API'} call failed ({e}). Using local fallback.")

    prop_name, issue_type, prop_desc = _rule_based_topic_and_description(
        complaint_text, room_number, entity_name, target_type
    )
    fb_severity, fb_reason, fb_owner = _fallback_severity_fields(complaint_text)
    return {
        "action": "CREATE_NEW",
        "category_id": None,
        "entity_name": entity_name,
        "target_type": target_type,
        "issue_type": issue_type,
        "proposed_name": prop_name,
        "proposed_description": prop_desc,
        "severity": fb_severity,
        "urgency_reason": fb_reason,
        "recommended_owner": fb_owner,
        "severity_source": "rule_fallback",
        "requires_review": True,
    }
