"""
synthesis.py
Second-pass "Executive Synthesis & Audit" LLM stage.

Runs AFTER the classification pipeline and reads only the compact category list:
  (id, entity, location, issue, count, severity, status)

It produces three outputs:
  1. HOD executive briefing: top immediate blockers, systemic patterns,
     quick wins vs. capital decisions.
  2. Neutral 3-bullet digests per entity (faculty / lab / room).
  3. Cross-batch duplicate audit: merge PAIRS that are only proposed when both
     categories share the same entity_name AND room_number.

This stage NEVER edits the registry. Merge pairs are saved as `pending` proposals
and only applied when the HOD approves them (dashboard -> Executive Briefing tab,
or synthesis.approve_merge()).
"""

import json
import os
import re
from datetime import datetime

import category_manager
import llm_pass

REPORT_FILE = "synthesis_report.json"
MAX_ENTITY_DIGESTS = int(os.getenv("SYNTHESIS_MAX_ENTITY_DIGESTS", "25"))
MAX_MERGE_PROPOSALS = int(os.getenv("SYNTHESIS_MAX_MERGE_PROPOSALS", "15"))
MAX_BLOCKERS = 5

_SEVERITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}


# =====================================================================
# Report persistence
# =====================================================================

def load_report(filepath: str = REPORT_FILE) -> dict:
    """Loads the last saved synthesis report, or an empty dict."""
    if not os.path.exists(filepath):
        return {}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[Synthesis Warning] Could not load report from {filepath}: {e}")
        return {}


def save_report(report: dict, filepath: str = REPORT_FILE) -> None:
    """Persists the synthesis report (briefing, digests, audit proposals)."""
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[Synthesis Error] Failed to save report to {filepath}: {e}")


# =====================================================================
# Compact category list
# =====================================================================

def _compact_entry(cat_id: str, info: dict) -> dict:
    """Exactly the compact fields the synthesis stage is allowed to reason over."""
    return {
        "id": cat_id,
        "entity": info.get("entity_name", "General"),
        "location": info.get("room_number", "General"),
        "issue": info.get("issue_type") or info.get("category_name", ""),
        "count": int(info.get("complaint_count", 0) or 0),
        "severity": info.get("severity", "Medium"),
        "status": info.get("status", "Open"),
    }


def build_compact_list(registry: dict) -> list[dict]:
    """Compact list sorted worst-first so the model sees the most urgent items first."""
    items = [_compact_entry(cid, info) for cid, info in registry.items() if isinstance(info, dict)]
    items.sort(
        key=lambda item: (
            _SEVERITY_ORDER.get(item["severity"], 2),
            item["status"] == "Resolved",
            -item["count"],
        )
    )
    return items


def _severity_counts(compact: list[dict]) -> dict:
    counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}
    for item in compact:
        counts[item["severity"]] = counts.get(item["severity"], 0) + 1
    return counts


def _build_entity_groups(compact: list[dict]) -> list[dict]:
    """Groups compact categories by entity_name, busiest entities first."""
    groups: dict[str, dict] = {}
    for item in compact:
        key = str(item["entity"] or "General").strip()
        group = groups.setdefault(
            key,
            {"entity": key, "location": item["location"], "categories": [], "reports": 0},
        )
        group["categories"].append(
            {
                "id": item["id"],
                "issue": item["issue"],
                "count": item["count"],
                "severity": item["severity"],
                "status": item["status"],
            }
        )
        group["reports"] += item["count"]

    ordered = sorted(groups.values(), key=lambda g: g["reports"], reverse=True)
    return ordered[:MAX_ENTITY_DIGESTS]


# =====================================================================
# LLM call
# =====================================================================

def _extract_json(raw: str):
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw)


def _call_llm(prompt: str, system: str) -> tuple[dict | None, str, str]:
    """Returns (parsed_json, provider, model). (None, "", "") when the LLM is unavailable."""
    client, provider, model = llm_pass.get_llm_client()
    if not client:
        return None, "", ""

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
        )
        print(f"[Synthesis] Second pass completed using {provider} ({model}).")
        return _extract_json(response.choices[0].message.content), provider, model
    except Exception as e:
        print(f"[Synthesis Warning] {provider or 'LLM'} synthesis call failed ({e}). Using rule-based fallback.")
        return None, "", ""


# =====================================================================
# Validation: merge pairs must share entity AND location
# =====================================================================

def _same_identity(reg_a: dict, reg_b: dict) -> bool:
    entity_a = str(reg_a.get("entity_name", "General")).strip().lower()
    entity_b = str(reg_b.get("entity_name", "General")).strip().lower()
    room_a = str(reg_a.get("room_number", "General")).strip().lower()
    room_b = str(reg_b.get("room_number", "General")).strip().lower()
    if entity_a != entity_b or room_a != room_b:
        return False
    # Refuse merges anchored on nothing but "General".
    return not (entity_a == "general" and room_a == "general")


def _build_proposals(raw_pairs: list[dict], registry: dict, start_index: int = 1) -> list[dict]:
    """
    Validates LLM merge suggestions. Anything that is not a same-entity,
    same-location pair of real categories is dropped.
    """
    proposals = []
    seen_pairs = set()
    index = start_index

    for pair in raw_pairs or []:
        if not isinstance(pair, dict):
            continue
        keep_id = str(pair.get("keep_category_id") or pair.get("target_category_id") or "").strip()
        merge_id = str(pair.get("merge_category_id") or pair.get("source_category_id") or "").strip()
        if keep_id == merge_id or keep_id not in registry or merge_id not in registry:
            continue

        keep_info = registry[keep_id]
        merge_info = registry[merge_id]
        if not _same_identity(keep_info, merge_info):
            print(f"[Synthesis] Dropped unsafe merge {merge_id} -> {keep_id} (entity/location differ).")
            continue

        pair_key = tuple(sorted((keep_id, merge_id)))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        proposals.append({
            "proposal_id": f"M{index}",
            "keep_category_id": keep_id,
            "merge_category_id": merge_id,
            "entity_name": keep_info.get("entity_name", "General"),
            "room_number": keep_info.get("room_number", "General"),
            "keep_issue": keep_info.get("issue_type") or keep_info.get("category_name", ""),
            "merge_issue": merge_info.get("issue_type") or merge_info.get("category_name", ""),
            "keep_count": int(keep_info.get("complaint_count", 0) or 0),
            "merge_count": int(merge_info.get("complaint_count", 0) or 0),
            "reason": str(pair.get("reason") or "Near-duplicate categories for the same entity and location.").strip(),
            "status": "pending",
            "created_at": datetime.now().isoformat(timespec="seconds"),
        })
        index += 1

        if len(proposals) >= MAX_MERGE_PROPOSALS:
            break

    return proposals


# =====================================================================
# Rule-based fallback (no LLM key / API failure)
# =====================================================================

def _fallback_briefing(compact: list[dict], registry: dict) -> dict:
    open_items = [item for item in compact if item["status"] != "Resolved"]
    ranked = sorted(
        open_items,
        key=lambda item: (_SEVERITY_ORDER.get(item["severity"], 2), -item["count"]),
    )

    blockers = []
    for item in ranked[:MAX_BLOCKERS]:
        blockers.append({
            "category_id": item["id"],
            "issue": item["issue"],
            "entity": item["entity"],
            "location": item["location"],
            "severity": item["severity"],
            "count": item["count"],
            "why_now": f"{item['count']} report(s), {item['severity']} severity, still {item['status']}.",
        })

    by_issue: dict[str, list[dict]] = {}
    for item in compact:
        key = re.sub(r"\s*-\s*room.*$", "", str(item["issue"])).strip().lower()
        by_issue.setdefault(key, []).append(item)

    patterns = []
    for key, items in by_issue.items():
        rooms = {str(item["location"]).strip().lower() for item in items}
        if len(items) >= 2 and len(rooms) >= 2:
            patterns.append({
                "pattern": f"{items[0]['issue']} reported in {len(rooms)} different locations.",
                "category_ids": [item["id"] for item in items],
                "recommended_action": "Inspect the recurring root cause once instead of fixing each room separately.",
            })
    patterns = patterns[:5]

    quick_wins, capital = [], []
    for item in ranked:
        enriched = {
            "action": f"Resolve: {item['issue']} ({item['location']}).",
            "category_ids": [item["id"]],
            "reason": f"{item['severity']} severity with {item['count']} report(s).",
        }
        if item["severity"] in ("Medium", "Low") and item["count"] <= 3 and len(quick_wins) < 5:
            quick_wins.append(enriched)
        elif item["severity"] in ("Critical", "High") and item["count"] >= 5 and len(capital) < 5:
            capital.append(enriched)

    return {
        "headline": (
            f"{len(compact)} categories across {len({str(i['entity']) for i in compact})} entities; "
            f"{len(open_items)} open, {_severity_counts(compact)['Critical']} critical."
        ),
        "immediate_blockers": blockers,
        "systemic_patterns": patterns,
        "quick_wins": quick_wins,
        "capital_decisions": capital,
    }


def _fallback_digests(compact: list[dict]) -> list[dict]:
    digests = []
    for group in _build_entity_groups(compact):
        cats = sorted(
            group["categories"],
            key=lambda c: (_SEVERITY_ORDER.get(c["severity"], 2), -c["count"]),
        )
        top = cats[0]
        open_items = [c for c in cats if c["status"] != "Resolved"]
        digests.append({
            "entity": group["entity"],
            "headline": f"{len(cats)} tracked issue(s), {group['reports']} report(s).",
            "bullets": [
                f"Most reported: {top['issue']} ({top['count']} report(s), {top['severity']} severity).",
                f"Open items: {len(open_items)} of {len(cats)}; highest severity is "
                f"{min((c['severity'] for c in cats), key=lambda s: _SEVERITY_ORDER.get(s, 2))}.",
                "Suggested next step: review the highest-severity open item first and note the action taken.",
            ],
            "category_ids": [c["id"] for c in cats],
        })
    return digests


def _fallback_merge_pairs(registry: dict) -> list[dict]:
    """Safe deterministic audit: same entity + same location + overlapping issue text."""
    pairs = []
    ids = list(registry.keys())
    for i, first_id in enumerate(ids):
        first = registry[first_id]
        for second_id in ids[i + 1:]:
            second = registry[second_id]
            if not _same_identity(first, second):
                continue
            issue_a = str(first.get("issue_type") or first.get("category_name") or "").strip().lower()
            issue_b = str(second.get("issue_type") or second.get("category_name") or "").strip().lower()
            if not issue_a or not issue_b:
                continue
            if issue_a in issue_b or issue_b in issue_a:
                keep_id, merge_id = (
                    (first_id, second_id)
                    if int(first.get("complaint_count", 0) or 0) >= int(second.get("complaint_count", 0) or 0)
                    else (second_id, first_id)
                )
                pairs.append({
                    "keep_category_id": keep_id,
                    "merge_category_id": merge_id,
                    "reason": "Same entity and location with overlapping issue wording (rule-based audit).",
                })
    return pairs


# =====================================================================
# LLM prompting
# =====================================================================

def _briefing_prompt(compact: list[dict]) -> str:
    return f"""You are preparing a one-page executive briefing for a department HOD from student complaint categories.

Each category below is compact: id, entity, location, issue, count, severity, status.
Treat counts as total reports. Severity was already judged by an earlier pass; respect it.

{json.dumps(compact, indent=2)}

Return ONE valid JSON object (no Markdown) with exactly this shape:

{{
  "headline": "One sentence on the overall department state",
  "immediate_blockers": [
    {{
      "category_id": "C..",
      "why_now": "One sentence: the exam / credit / safety reason this cannot wait"
    }}
  ],
  "systemic_patterns": [
    {{
      "pattern": "One sentence naming the repeated failure across locations",
      "category_ids": ["C..", "C.."],
      "recommended_action": "One concrete cross-cutting action (e.g. campus-wide AV check)"
    }}
  ],
  "quick_wins": [
    {{"action": "Cheap, fast fix", "category_ids": ["C.."], "reason": "Why it is low effort"}}
  ],
  "capital_decisions": [
    {{"action": "Expensive or procurement-level change", "category_ids": ["C.."], "reason": "Why it needs budget/approval"}}
  ],
  "merge_pairs": [
    {{
      "keep_category_id": "C..",
      "merge_category_id": "C..",
      "reason": "Why these two describe the same issue"
    }}
  ]
}}

HARD RULES:
1. `immediate_blockers`: at most {MAX_BLOCKERS}, only categories whose status is NOT "Resolved". Prefer genuine exam/credit/safety risk over volume.
2. `systemic_patterns`: cite at least 2 real category ids from the list; never invent ids.
3. `quick_wins` vs `capital_decisions`: split by cost/procurement effort (soap, adapters, single-room fixes are quick wins; GPU workstations, rewiring, new hardware are capital).
4. `merge_pairs`: ONLY propose a pair when both categories have the SAME entity and the SAME location AND describe the same underlying issue. NEVER merge different teachers, different labs or different rooms. Skip anything uncertain; an empty list is a valid answer.
5. Keep ids exactly as given (e.g. "C12"). Do not create categories.
6. No raw student quotes and no blame; write for an executive audience."""


def _digest_prompt(groups: list[dict]) -> str:
    return f"""You write neutral, constructive digests for faculty and lab in-charges from student complaint data.

Categories are grouped by the entity they belong to. For EACH group produce exactly 3 bullet points:
- What students are reporting, in neutral professional language.
- The current state (counts, severity, open vs resolved) without exaggeration.
- One constructive suggested next step the faculty member or lab in-charge can take.

Never quote or paraphrase raw student anger, never assign personal blame, never invent facts.

Groups:
{json.dumps(groups, indent=2)}

Return ONE valid JSON object (no Markdown):

{{
  "digests": [
    {{
      "entity": "Exactly the entity name from the input",
      "headline": "One neutral sentence",
      "bullets": ["bullet 1", "bullet 2", "bullet 3"]
    }}
  ]
}}

Include every input entity exactly once, with exactly 3 bullets each."""


# =====================================================================
# Result normalization
# =====================================================================

def _normalize_blockers(raw: list, registry: dict) -> list[dict]:
    blockers = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        cat_id = str(item.get("category_id") or "").strip()
        info = registry.get(cat_id)
        if not info or info.get("status") == "Resolved":
            continue
        blockers.append({
            "category_id": cat_id,
            "issue": info.get("issue_type") or info.get("category_name", ""),
            "entity": info.get("entity_name", "General"),
            "location": info.get("room_number", "General"),
            "severity": info.get("severity", "Medium"),
            "count": int(info.get("complaint_count", 0) or 0),
            "why_now": str(item.get("why_now") or "").strip(),
        })
        if len(blockers) >= MAX_BLOCKERS:
            break
    return blockers


def _normalize_patterns(raw: list, registry: dict) -> list[dict]:
    patterns = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        ids = [str(cid).strip() for cid in item.get("category_ids", []) if str(cid).strip() in registry]
        if len(ids) < 2:
            continue
        patterns.append({
            "pattern": str(item.get("pattern") or "").strip(),
            "category_ids": ids[:8],
            "recommended_action": str(item.get("recommended_action") or "").strip(),
        })
    return patterns[:6]


def _normalize_actions(raw: list, registry: dict, limit: int = 6) -> list[dict]:
    actions = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        ids = [str(cid).strip() for cid in item.get("category_ids", []) if str(cid).strip() in registry]
        action = str(item.get("action") or "").strip()
        if not action or not ids:
            continue
        actions.append({
            "action": action,
            "category_ids": ids[:6],
            "reason": str(item.get("reason") or "").strip(),
        })
        if len(actions) >= limit:
            break
    return actions


def _normalize_digests(raw: list, groups: list[dict]) -> list[dict]:
    """Keeps only entities that exist, forces 3 non-empty bullets, preserves input grouping."""
    by_entity = {}
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        entity = str(item.get("entity") or "").strip().lower()
        bullets = [str(b).strip() for b in item.get("bullets", []) if str(b).strip()]
        if entity and len(bullets) >= 3:
            by_entity[entity] = {
                "headline": str(item.get("headline") or "").strip(),
                "bullets": bullets[:3],
            }

    digests = []
    for group in groups:
        match = by_entity.get(str(group["entity"]).strip().lower())
        if not match:
            continue
        digests.append({
            "entity": group["entity"],
            "headline": match["headline"],
            "bullets": match["bullets"],
            "category_ids": [c["id"] for c in group["categories"]],
        })
    return digests


# =====================================================================
# Main entry point
# =====================================================================

def run_synthesis(
    registry: dict,
    report_file: str = REPORT_FILE,
    use_llm: bool = True
) -> dict:
    """
    Runs the post-pipeline synthesis stage and saves the report.

    Read-only with respect to the registry: duplicate pairs are stored as pending
    proposals for HOD approval, never applied automatically.
    """
    previous = load_report(report_file)
    if not registry:
        report = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "method": "empty",
            "category_count": 0,
            "message": "No categories in the registry yet.",
            "hod_briefing": {},
            "entity_digests": [],
            "dedup_audit": {"pending_count": 0, "proposals": []},
        }
        save_report(report, report_file)
        return report

    compact = build_compact_list(registry)
    groups = _build_entity_groups(compact)
    method = "rule_fallback"
    provider = model = ""

    briefing_raw, digests_raw, merge_pairs_raw = None, None, None

    if use_llm:
        briefing_raw, provider, model = _call_llm(
            _briefing_prompt(compact),
            "You are a precise academic operations analyst. Respond with valid JSON only.",
        )
        if briefing_raw is not None:
            digests_raw, digest_provider, digest_model = _call_llm(
                _digest_prompt(groups),
                "You write neutral, constructive academic digests. Respond with valid JSON only.",
            )
            provider = digest_provider or provider
            model = digest_model or model
            method = "llm"

    if briefing_raw is not None:
        briefing = {
            "headline": str(briefing_raw.get("headline") or "").strip(),
            "immediate_blockers": _normalize_blockers(briefing_raw.get("immediate_blockers"), registry),
            "systemic_patterns": _normalize_patterns(briefing_raw.get("systemic_patterns"), registry),
            "quick_wins": _normalize_actions(briefing_raw.get("quick_wins"), registry),
            "capital_decisions": _normalize_actions(briefing_raw.get("capital_decisions"), registry),
        }
        merge_pairs_raw = briefing_raw.get("merge_pairs", [])
        digests = _normalize_digests((digests_raw or {}).get("digests", []), groups)
        if not digests:
            digests = _fallback_digests(compact)
    else:
        briefing = _fallback_briefing(compact, registry)
        digests = _fallback_digests(compact)
        merge_pairs_raw = _fallback_merge_pairs(registry)

    # Preserve earlier decided proposals for the audit trail; pending ones are superseded.
    prior_decided = [
        p for p in (previous.get("dedup_audit", {}).get("proposals", []) or [])
        if p.get("status") in ("approved", "rejected")
    ]
    prior_ids = []
    for proposal in prior_decided:
        digits = re.sub(r"\D", "", str(proposal.get("proposal_id") or ""))
        if digits:
            prior_ids.append(int(digits))
    proposals = _build_proposals(
        merge_pairs_raw, registry, start_index=(max(prior_ids) + 1 if prior_ids else 1)
    )
    for proposal in prior_decided:
        if not any(
            {proposal.get("keep_category_id"), proposal.get("merge_category_id")}
            == {p.get("keep_category_id"), p.get("merge_category_id")}
            for p in proposals
        ):
            proposals.append(proposal)

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "method": method,
        "provider": provider,
        "model": model,
        "category_count": len(registry),
        "severity_counts": _severity_counts(compact),
        "total_reports": sum(item["count"] for item in compact),
        "hod_briefing": briefing,
        "entity_digests": digests,
        "dedup_audit": {
            "scanned": len(registry),
            "pending_count": sum(1 for p in proposals if p.get("status") == "pending"),
            "proposals": proposals,
        },
    }

    save_report(report, report_file)

    pending = report["dedup_audit"]["pending_count"]
    print("\n" + "=" * 80)
    print("                 EXECUTIVE SYNTHESIS REPORT (SECOND PASS)")
    print("=" * 80)
    print(f"Method:                 {method.upper()}" + (f" ({provider} / {model})" if provider else ""))
    print(f"Categories analysed:    {len(registry)}")
    print(f"Immediate blockers:     {len(briefing['immediate_blockers'])}")
    print(f"Systemic patterns:      {len(briefing['systemic_patterns'])}")
    print(f"Entity digests:         {len(digests)}")
    print(f"Merge proposals:        {pending} pending HOD approval")
    print(f"Report saved to:        {report_file}")
    print("=" * 80)
    return report


def get_entity_digest(entity_name: str, report: dict | None = None) -> dict | None:
    """Returns the saved digest for one entity (used by the Faculty view)."""
    report = report if report is not None else load_report()
    target = str(entity_name or "").strip().lower()
    for digest in report.get("entity_digests", []) or []:
        if str(digest.get("entity", "")).strip().lower() == target:
            return digest
    return None


# =====================================================================
# HOD approval flow (the ONLY place merges are applied)
# =====================================================================

def _find_proposal(report: dict, proposal_id: str) -> dict | None:
    for proposal in report.get("dedup_audit", {}).get("proposals", []) or []:
        if proposal.get("proposal_id") == proposal_id:
            return proposal
    return None


def approve_merge(
    report: dict,
    proposal_id: str,
    registry: dict,
    vector_metadata: dict | None = None,
    registry_file: str = category_manager.REGISTRY_FILE,
    metadata_file: str = "vector_metadata.json",
    report_file: str = REPORT_FILE
) -> tuple[bool, str]:
    """
    Applies an approved merge: moves counts/logs/examples into the kept category,
    remaps FAISS metadata, then marks the proposal approved.

    Re-validates entity_name and room_number at approval time, so stale or tampered
    proposals can never merge unrelated people, labs or rooms.
    """
    proposal = _find_proposal(report, proposal_id)
    if not proposal:
        return False, f"Proposal {proposal_id} not found."
    if proposal.get("status") != "pending":
        return False, f"Proposal {proposal_id} is already {proposal.get('status')}."

    keep_id = str(proposal.get("keep_category_id") or "")
    merge_id = str(proposal.get("merge_category_id") or "")
    if keep_id not in registry or merge_id not in registry:
        return False, "One of the categories no longer exists in the registry."

    if not _same_identity(registry[keep_id], registry[merge_id]):
        proposal["status"] = "rejected"
        proposal["decided_at"] = datetime.now().isoformat(timespec="seconds")
        proposal["decision_note"] = "Entity/location changed since proposal, so the merge was blocked."
        save_report(report, report_file)
        return False, "Blocked: the two categories no longer share the same entity and location."

    if not category_manager.merge_categories(registry, merge_id, keep_id, filepath=registry_file):
        return False, "Merge failed."

    if vector_metadata is not None:
        import vector_store
        remapped = vector_store.remap_category_vectors(vector_metadata, merge_id, keep_id)
        if remapped:
            vector_store.save_vector_metadata(vector_metadata, metadata_file)
        proposal["remapped_vectors"] = remapped

    proposal["status"] = "approved"
    proposal["decided_at"] = datetime.now().isoformat(timespec="seconds")
    report["dedup_audit"]["pending_count"] = sum(
        1 for p in report["dedup_audit"]["proposals"] if p.get("status") == "pending"
    )
    save_report(report, report_file)
    return True, f"Merged {merge_id} into {keep_id}."


def reject_merge(
    report: dict,
    proposal_id: str,
    report_file: str = REPORT_FILE
) -> tuple[bool, str]:
    """Marks a pending merge proposal rejected without touching the registry."""
    proposal = _find_proposal(report, proposal_id)
    if not proposal:
        return False, f"Proposal {proposal_id} not found."
    if proposal.get("status") != "pending":
        return False, f"Proposal {proposal_id} is already {proposal.get('status')}."

    proposal["status"] = "rejected"
    proposal["decided_at"] = datetime.now().isoformat(timespec="seconds")
    report["dedup_audit"]["pending_count"] = sum(
        1 for p in report["dedup_audit"]["proposals"] if p.get("status") == "pending"
    )
    save_report(report, report_file)
    return True, f"Rejected merge proposal {proposal_id}."


if __name__ == "__main__":
    reg = category_manager.load_registry()
    if not reg:
        print("Registry is empty. Run `python main.py <dataset.csv>` first.")
    else:
        run_synthesis(reg)
