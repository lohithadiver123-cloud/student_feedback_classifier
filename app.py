"""
app.py
Executive HOD & Faculty Grievance Intelligence Dashboard
Supports:
- HOD View: Entity Roll-Ups (By Faculty, Lab, Classroom), Impact Ranking, Ticket Status Management
- Faculty / Lab In-Charge View: Focused dashboard showing only issues relevant to a selected teacher or lab
- Live Single Complaint Classifier

Run Command:
  python -m streamlit run app.py
"""

import os
import re
import uuid
import hashlib
from datetime import datetime
import pandas as pd
import plotly.express as px
import streamlit as st
from streamlit_autorefresh import st_autorefresh
from streamlit_cookies_manager import EncryptedCookieManager
from dotenv import load_dotenv

import auth
import category_manager
import data_clean
import embeddings
import llm_pass
import synthesis
import unclassified_log
import vector_store

load_dotenv()
REGISTRY_JSON = "category_registry.json"
FAISS_INDEX_FILE = "faiss_index.bin"
VECTOR_METADATA_FILE = "vector_metadata.json"
SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.80"))
MATCH_TEXT_SIMILARITY_THRESHOLD = float(os.getenv("MATCH_TEXT_SIMILARITY_THRESHOLD", "0.68"))


@st.cache_resource
def scrub_legacy_vector_text():
    """Remove legacy raw complaint text from FAISS metadata once per app process."""
    vector_store.load_vector_metadata(VECTOR_METADATA_FILE)


st.set_page_config(
    page_title="HOD & Faculty Grievance Intelligence",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded"
)

COOKIES = EncryptedCookieManager(
    prefix="aiml-complaints/",
    password=auth.cookie_password(),
)
if not COOKIES.ready():
    st.stop()

st.markdown("""
<style>
    :root {
        --ink: #101828;
        --muted: #667085;
        --line: #e4e9f2;
        --brand: #4f46e5;
    }

    .block-container {
        padding-top: 1.6rem;
        padding-bottom: 3rem;
        max-width: 1500px;
    }

    .hero {
        background: linear-gradient(120deg, #4338ca 0%, #4f46e5 48%, #6366f1 100%);
        color: #ffffff;
        border-radius: 18px;
        padding: 26px 30px;
        margin-bottom: 20px;
        box-shadow: 0 12px 30px rgba(67, 56, 202, 0.18);
    }
    .hero .eyebrow {
        font-size: 12px;
        letter-spacing: 0.16em;
        text-transform: uppercase;
        font-weight: 700;
        opacity: 0.85;
    }
    .hero h1 {
        color: #ffffff;
        font-size: 33px;
        line-height: 1.15;
        margin: 8px 0 6px;
        letter-spacing: -0.02em;
        font-weight: 700;
    }
    .hero p {
        margin: 0;
        font-size: 15px;
        opacity: 0.9;
    }

    [data-testid="stMetric"] {
        background: #ffffff;
        border: 1px solid var(--line);
        border-radius: 14px;
        padding: 16px 18px;
        box-shadow: 0 1px 3px rgba(16, 24, 40, 0.06);
    }
    [data-testid="stMetricLabel"] p {
        font-size: 13px;
        font-weight: 600;
        color: var(--muted);
    }
    [data-testid="stMetricValue"] {
        color: var(--ink);
    }

    .stTabs [data-baseweb="tab-list"] {
        gap: 6px;
        flex-wrap: wrap;
        border-bottom: 1px solid var(--line);
    }
    .stTabs [data-baseweb="tab"] {
        height: 44px;
        padding: 0 15px;
        font-weight: 600;
        font-size: 14px;
        border-radius: 10px 10px 0 0;
    }
    .stTabs [data-baseweb="tab"]:hover {
        background: #eef2ff;
    }

    section[data-testid="stSidebar"] {
        background: #fbfcfe;
        border-right: 1px solid var(--line);
    }

    div[data-testid="stExpander"] {
        border: 1px solid var(--line);
        border-radius: 12px;
    }
    [data-testid="stDataFrame"] {
        border: 1px solid var(--line);
        border-radius: 12px;
        overflow: hidden;
    }
</style>
""", unsafe_allow_html=True)


# =====================================================================
# Academic Taxonomy & Severity Scoring
# =====================================================================

PILLAR_MAP = {
    "Faculty & Mentorship": {
        "icon": "👨‍🏫",
        "keywords": ["prof.", "dr.", "guide", "mentor", "travelling", "co-guide", "basva", "iyer", "joshi", "kulkarni", "menon", "reddy", "banerjee", "nambiar", "qureshi", "teaching pace", "fast"],
        "dept": "HOD & Academic Mentorship Cell"
    },
    "Computing & Lab Infrastructure": {
        "icon": "💻",
        "keywords": ["gpu", "cuda", "vram", "workstation", "pip", "package", "ram", "hang", "restart", "pc", "computer", "boot", "socket", "power", "plug", "charging", "timing", "close", "server", "jupyter", "github"],
        "dept": "IT Systems & Hardware Lab Administrator"
    },
    "Examinations & Grading": {
        "icon": "📝",
        "keywords": ["quiz", "marks", "grade", "grading", "internal", "test", "mid-sem", "viva", "record", "coding style", "rubric", "revaluation", "result", "attendance portal", "absent"],
        "dept": "Department Examination & Evaluation Committee"
    },
    "Curriculum & Teaching Quality": {
        "icon": "📚",
        "keywords": ["theory", "hands-on", "coding example", "derivation", "lecture", "slide", "skipped", "question bank", "syllabus", "elective", "llm", "prompt", "workshop", "course"],
        "dept": "Academic Curriculum & Faculty Coordinator"
    },
    "Classroom & Campus Facilities": {
        "icon": "🏢",
        "keywords": ["projector", "dim", "flicker", "mic", "microphone", "speaker", "audio", "sound", "water", "dispenser", "cooler", "chair", "bench", "seat", "whiteboard", "fan", "ac", "air conditioner", "light", "washroom", "staircase", "pothole", "bus", "canteen", "lift"],
        "dept": "Campus Maintenance & Estate Operations"
    }
}


SEVERITY_WEIGHTS = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1}
SEVERITY_RANK = {"Low": 0, "Medium": 1, "High": 2, "Critical": 3}


def classify_pillar(name: str, desc: str, target_type: str) -> tuple[str, str]:
    """Maps a category into (Pillar, Responsible_Dept).

    Severity is intentionally not guessed here anymore: the dashboard reads the
    LLM-assigned severity stored in the registry (plus the backend volume escalation).
    """
    combined = f"{name} {desc}".lower()

    if target_type == "Faculty":
        assigned_pillar = "Faculty & Mentorship"
        assigned_dept = PILLAR_MAP["Faculty & Mentorship"]["dept"]
    else:
        assigned_pillar = "Classroom & Campus Facilities"
        assigned_dept = PILLAR_MAP["Classroom & Campus Facilities"]["dept"]
        for pillar, info in PILLAR_MAP.items():
            if any(kw in combined for kw in info["keywords"]):
                assigned_pillar = pillar
                assigned_dept = info["dept"]
                break

    return assigned_pillar, assigned_dept


def load_dashboard_data() -> tuple[pd.DataFrame, dict]:
    """Loads registry into a structured DataFrame with entity, location, and severity metadata."""
    registry = category_manager.load_registry(REGISTRY_JSON)
    if not registry:
        return pd.DataFrame(), {}
    if category_manager.normalize_registry_entities(registry):
        category_manager.save_registry(registry, REGISTRY_JSON)
    metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
    merged_duplicates = False
    for keep_id, merge_id in category_manager.find_exact_duplicate_pairs(registry):
        if category_manager.merge_categories(
            registry, merge_id, keep_id, REGISTRY_JSON, allow_unanchored=True
        ):
            vector_store.remap_category_vectors(metadata, merge_id, keep_id)
            merged_duplicates = True
    if merged_duplicates:
        vector_store.save_vector_metadata(metadata, VECTOR_METADATA_FILE)
    category_manager.refresh_all_escalations(registry, REGISTRY_JSON)

    rows = []
    for cat_id, info in registry.items():
        name = info.get("category_name", "Unknown")
        room = info.get("room_number", "General")
        entity = info.get("entity_name") or room or "General"
        target_type = info.get("target_type") or ("Lab" if "lab" in str(room).lower() else ("Classroom" if room != "General" else "General"))
        issue_type = info.get("issue_type", name)
        desc = info.get("description", "")
        status = info.get("status", "Open")
        count = info.get("complaint_count", 0)

        clean_name = re.sub(r"^(?:\[.*?\]|<p>|dear\s+hod,?\s*|hello\s+sir,?\s*)", "", name, flags=re.I).strip()
        if info.get("is_demo"):
            clean_name = f"DEMO · {clean_name}"
        pillar, dept = classify_pillar(clean_name, desc, target_type)
        severity = str(info.get("severity") or info.get("severity_base") or "Medium").title()
        weight = SEVERITY_WEIGHTS.get(severity, 2)
        urgency_reason = info.get("urgency_reason") or "Not assessed yet (legacy category without LLM severity)."
        recommended_owner = info.get("recommended_owner") or dept
        recent_reports = category_manager.count_recent_reports(info)
        unique_students = category_manager.get_unique_student_count(info)
        # HOD prioritisation: distinct students first; legacy categories fall back to report count.
        prioritised_students = unique_students if unique_students > 0 else count
        impact = prioritised_students * weight

        # Recency: a freshly classified report must be visible even when it ties with
        # dozens of legacy one-off categories on impact score.
        report_log = info.get("report_log") or []
        last_raw = max((str(entry) for entry in report_log), default="")
        last_ts = pd.to_datetime(last_raw, errors="coerce")
        last_label = last_ts.strftime("%d %b %Y, %H:%M") if pd.notna(last_ts) else "—"

        rows.append({
            "Category ID": cat_id,
            "Grievance Category": clean_name,
            "Issue Type": issue_type,
            "Target Type": target_type,
            "Entity / Person / Place": entity,
            "Location / Room": room,
            "Academic Pillar": pillar,
            "Severity": severity,
            "Severity Weight": weight,
            "_severity_rank": SEVERITY_RANK.get(severity, 1),
            "Urgency Reason": urgency_reason,
            "Recommended Owner": recommended_owner,
            "Reported Complaints": count,
            "Unique Students": unique_students,
            "Reports (7d)": recent_reports,
            "HOD Impact Score": impact,
            "Last Reported": last_label,
            "_last_ts": last_ts,
            "Status": status,
            "Requires Review": bool(info.get("requires_review", False)),
            "Demo": bool(info.get("is_demo", False)),
            "Action Authority": dept,
            "Executive Summary": desc,
        })

    df = pd.DataFrame(rows)
    df = df.sort_values(
        by=["_severity_rank", "Unique Students", "_last_ts", "Reported Complaints"],
        ascending=[False, False, False, False],
        na_position="last"
    )
    return df, registry


def render_entity_drilldown(df: pd.DataFrame, target_filter: str, label: str):
    """Reusable drill-down panel for Faculty, Labs, or Classrooms."""
    sub_df = df[df["Target Type"] == target_filter]
    if sub_df.empty:
        st.info(f"No {label.lower()}-specific complaints recorded yet.")
        return

    grouped = (
        sub_df.groupby("Entity / Person / Place", as_index=False)
        .agg(
            Total_Complaints=("Reported Complaints", "sum"),
            Distinct_Issues=("Category ID", "count"),
            Max_Impact=("HOD Impact Score", "max"),
            Open_Issues=("Status", lambda s: sum(x != "Resolved" for x in s)),
            Demo=("Demo", "max"),
        )
        .sort_values(by="Total_Complaints", ascending=False)
    )

    col_left, col_right = st.columns([1, 2])
    with col_left:
        st.markdown(f"**{label} Leaderboard**")
        st.dataframe(grouped, use_container_width=True, hide_index=True)

    with col_right:
        entities = grouped["Entity / Person / Place"].tolist()
        chosen = st.selectbox(f"Select {label} to inspect all related complaints:", entities, key=f"sel_{target_filter}")
        detail_df = sub_df[sub_df["Entity / Person / Place"] == chosen]

        st.markdown(f"#### All Grievances for **{chosen}** ({int(detail_df['Reported Complaints'].sum())} total complaints)")
        for _, row in detail_df.iterrows():
            status_badge = "✅ Resolved" if row["Status"] == "Resolved" else ("🔄 In Progress" if row["Status"] == "In Progress" else "🔴 Open")
            demo_badge = "🧪 DEMO • " if row["Demo"] else ""
            with st.expander(f"{demo_badge}[{row['Category ID']}] {row['Issue Type']} • {row['Reported Complaints']} complaint(s) • {status_badge}", expanded=True):
                st.write(f"**Summary:** {row['Executive Summary']}")
                st.caption(f"**Location:** `{row['Location / Room']}` | **Severity:** `{row['Severity']}` | **Owner:** `{row['Recommended Owner']}` | **Authority:** `{row['Action Authority']}`")
                st.caption(f"**Why urgent:** {row['Urgency Reason']}")
                st.caption(f"**Students affected:** {row['Unique Students']} distinct student(s)")


def render_synthesis_tab(registry: dict):
    """HOD Executive Briefing + entity digests + approval-gated duplicate audit."""
    report = synthesis.load_report()
    st.subheader("📊 Executive Synthesis & Audit")
    st.caption(
        "Second-pass review of the compact category list. This stage never edits categories: "
        "duplicate merges stay pending until you approve them below."
    )

    run_col, info_col = st.columns([1, 3])
    with run_col:
        if st.button("🔄 Run synthesis now", type="primary"):
            with st.spinner("Generating briefing, digests and duplicate audit..."):
                synthesis.run_synthesis(registry)
            st.rerun()

    if not report:
        st.info("No synthesis report yet. Run `python main.py <dataset.csv>` or use the button above.")
        return

    with info_col:
        st.caption(
            f"Generated {report.get('generated_at', '?')} • Method `{report.get('method', '?')}`"
            + (f" ({report.get('provider')} / {report.get('model')})" if report.get("provider") else "")
            + f" • {report.get('category_count', 0)} categories • {report.get('total_reports', 0)} reports"
        )
    if report.get("method") == "rule_fallback":
        st.warning("LLM unavailable, so this report was generated by the local rule-based fallback. No merge pairs are proposed by the fallback except deterministic same-entity/same-room matches.")

    briefing = report.get("hod_briefing", {}) or {}
    if briefing.get("headline"):
        st.markdown(f"### 🧭 {briefing['headline']}")

    sev_counts = report.get("severity_counts", {}) or {}
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Critical Categories", sev_counts.get("Critical", 0))
    k2.metric("High Categories", sev_counts.get("High", 0))
    k3.metric("Medium Categories", sev_counts.get("Medium", 0))
    k4.metric("Low Categories", sev_counts.get("Low", 0))

    st.markdown("---")

    left, right = st.columns(2)
    with left:
        st.markdown("#### 🚨 Top Immediate Blockers")
        blockers = briefing.get("immediate_blockers", []) or []
        if not blockers:
            st.caption("No unresolved blockers were identified.")
        for blocker in blockers:
            st.error(
                f"**[{blocker.get('category_id')}] {blocker.get('issue')}** — `{blocker.get('severity')}`  \n"
                f"{blocker.get('entity')} • `{blocker.get('location')}` • {blocker.get('count')} report(s)  \n"
                f"**Why now:** {blocker.get('why_now') or 'Needs immediate review.'}"
            )

        st.markdown("#### 🔁 Systemic Patterns")
        patterns = briefing.get("systemic_patterns", []) or []
        if not patterns:
            st.caption("No cross-location patterns detected yet.")
        for pattern in patterns:
            ids = ", ".join(pattern.get("category_ids", []))
            st.info(
                f"**{pattern.get('pattern')}**  \n"
                f"**Evidence:** `{ids}`  \n"
                f"**Action:** {pattern.get('recommended_action')}"
            )

    with right:
        st.markdown("#### ⚡ Quick Wins (low effort)")
        quick_wins = briefing.get("quick_wins", []) or []
        if not quick_wins:
            st.caption("No quick wins identified.")
        for item in quick_wins:
            st.success(
                f"**{item.get('action')}**  \n"
                f"`{', '.join(item.get('category_ids', []))}` • {item.get('reason')}"
            )

        st.markdown("#### 💰 Capital Decisions (budget / procurement)")
        capital = briefing.get("capital_decisions", []) or []
        if not capital:
            st.caption("No capital decisions identified.")
        for item in capital:
            st.warning(
                f"**{item.get('action')}**  \n"
                f"`{', '.join(item.get('category_ids', []))}` • {item.get('reason')}"
            )

    st.markdown("---")
    st.markdown("#### 📄 Faculty & Lab Digests")
    digests = report.get("entity_digests", []) or []
    if not digests:
        st.caption("No entity digests in this report.")
    for digest in digests:
        with st.expander(f"{digest.get('entity')} — {digest.get('headline', '')}"):
            for bullet in digest.get("bullets", [])[:3]:
                st.markdown(f"- {bullet}")
            st.caption(f"Categories: `{', '.join(digest.get('category_ids', []))}`")

    st.markdown("---")
    st.markdown("#### 🧬 Cross-Batch Duplicate Audit")
    audit = report.get("dedup_audit", {}) or {}
    proposals = audit.get("proposals", []) or []
    pending = [p for p in proposals if p.get("status") == "pending"]
    decided = [p for p in proposals if p.get("status") in ("approved", "rejected")]

    st.caption(
        f"Scanned {audit.get('scanned', 0)} categories • {len(pending)} pending proposal(s). "
        "Only same-entity, same-room pairs are ever proposed, and this check is repeated at approval time."
    )
    if not pending:
        st.caption("No pending merge proposals.")

    vector_metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
    for proposal in pending:
        proposal_id = proposal.get("proposal_id")
        with st.expander(
            f"{proposal_id}: merge {proposal.get('merge_category_id')} into {proposal.get('keep_category_id')} "
            f"— {proposal.get('entity_name')} / {proposal.get('room_number')}",
            expanded=True,
        ):
            st.write(
                f"**Keep:** `[{proposal.get('keep_category_id')}] {proposal.get('keep_issue')}` "
                f"({proposal.get('keep_count')} reports)  \n"
                f"**Absorb:** `[{proposal.get('merge_category_id')}] {proposal.get('merge_issue')}` "
                f"({proposal.get('merge_count')} reports)"
            )
            st.caption(f"Reason: {proposal.get('reason')}")
            col_yes, col_no, _ = st.columns([1, 1, 3])
            with col_yes:
                if st.button("✅ Approve merge", key=f"approve_{proposal_id}"):
                    ok, message = synthesis.approve_merge(
                        report, proposal_id, registry, vector_metadata,
                        registry_file=REGISTRY_JSON, metadata_file=VECTOR_METADATA_FILE
                    )
                    if ok:
                        st.success(message)
                    else:
                        st.error(message)
                    st.rerun()
            with col_no:
                if st.button("❌ Reject", key=f"reject_{proposal_id}"):
                    ok, message = synthesis.reject_merge(report, proposal_id)
                    if ok:
                        st.success(message)
                    else:
                        st.error(message)
                    st.rerun()

    if decided:
        with st.expander(f"Audit history ({len(decided)} decided proposal(s))"):
            st.dataframe(
                pd.DataFrame(decided)[[
                    col for col in [
                        "proposal_id", "keep_category_id", "merge_category_id",
                        "entity_name", "room_number", "status", "decided_at"
                    ] if col in pd.DataFrame(decided).columns
                ]],
                use_container_width=True,
                hide_index=True,
            )


def render_faculty_view(df: pd.DataFrame, allowed_entities: list[str]):
    """Show a faculty account only the entities assigned to that account."""
    st.subheader("👨‍🏫 Faculty & Lab In-Charge Portal")
    selectable_df = df[
        df["Target Type"].isin(["Faculty", "Lab", "Classroom"])
        & df["Entity / Person / Place"].isin(allowed_entities)
        & ~df["Requires Review"]
        & ~df["Demo"]
    ].copy()
    if selectable_df.empty:
        st.info("No issues are currently linked to the entities assigned to this account.")
        return

    entity_options = sorted(selectable_df["Entity / Person / Place"].unique().tolist())
    selected_entity = entity_options[0] if len(entity_options) == 1 else st.selectbox("Select an assigned entity:", entity_options)

    my_df = selectable_df[selectable_df["Entity / Person / Place"] == selected_entity]
    total_cnt = int(my_df["Reported Complaints"].sum())
    open_cnt = int(my_df[my_df["Status"] != "Resolved"]["Reported Complaints"].sum())

    c1, c2, c3 = st.columns(3)
    c1.metric("Complaints Assigned to You", total_cnt)
    c2.metric("Distinct Issue Themes", len(my_df))
    c3.metric("Open Action Items", open_cnt)

    digest = synthesis.get_entity_digest(selected_entity)
    if digest:
        st.markdown("#### 📄 Constructive Digest")
        if digest.get("headline"):
            st.write(digest["headline"])
        for bullet in digest.get("bullets", [])[:3]:
            st.markdown(f"- {bullet}")
        st.caption("Auto-generated summary — grouped, neutral and quote-free.")

    st.markdown("---")
    for _, row in my_df.iterrows():
        st.info(
            f"**[{row['Category ID']}] {row['Issue Type']}** ({row['Severity']} Priority • {row['Reported Complaints']} reports from {row['Unique Students']} student(s))  \n"
            f"**Issue summary:** {row['Executive Summary']}  \n"
            f"**Why urgent:** {row['Urgency Reason']}  \n"
            f"**Location:** `{row['Location / Room']}` • **Recommended Owner:** `{row['Recommended Owner']}` • **Current Status:** `{row['Status']}`"
        )


def render_student_view(df: pd.DataFrame, registry: dict):
    """Public issue submission and redacted issue status/counts."""
    st.subheader("Submit a campus complaint")
    st.caption("No account is needed. A roll number is optional; only a protected count key is saved, so this browser can show your report statuses.")
    st.info("Describe one issue clearly. Do not include names, grades, phone numbers, or other private details.")
    with st.form("student_complaint"):
        complaint = st.text_area("Describe the issue", max_chars=2000)
        roll_no = st.text_input("Roll number (optional; helps count distinct students)", max_chars=24)
        submitted = st.form_submit_button("Submit complaint", type="primary")
    if submitted:
        import re
        import time
        complaint = complaint.strip()
        roll_no = roll_no.strip()
        if not complaint:
            st.error("Enter a description before submitting.")
        elif roll_no and not re.fullmatch(r"[A-Za-z0-9-]{5,20}", roll_no):
            st.error("Roll number must be 5–20 letters, numbers, or hyphens.")
        else:
            now = time.time()
            recent = [stamp for stamp in st.session_state.get("student_submission_times", []) if now - stamp < 3600]
            if len(recent) >= 5:
                st.error("This session has reached the submission limit. Try again later.")
            else:
                if not roll_no:
                    import secrets
                    roll_no = st.session_state.setdefault("anonymous_student_token", secrets.token_urlsafe(24))
                st.session_state["active_student_hash"] = category_manager.hash_student_id(roll_no)
                with st.spinner("Saving your complaint..."):
                    result = classify_live_complaint(complaint, registry, student_id=roll_no)
                recent.append(now)
                st.session_state["student_submission_times"] = recent
                input_digest = hashlib.sha256(complaint.casefold().encode("utf-8")).hexdigest()
                st.session_state["student_last_submission"] = {
                    "input_digest": input_digest,
                    "result": result,
                }
                st.rerun()

    receipt = st.session_state.get("student_last_submission")
    current_digest = hashlib.sha256(complaint.strip().casefold().encode("utf-8")).hexdigest()
    if receipt and receipt.get("input_digest") != current_digest:
        receipt = None
    if receipt:
        result = receipt["result"]
        with st.container(border=True):
            if result.get("skipped"):
                st.warning(f"This message was not counted as a complaint ({result.get('reason')}).")
            else:
                if result.get("requires_review"):
                    st.warning("Your complaint was received and sent to staff for classification review.")
                else:
                    st.success("Your complaint went through. Thank you for reporting it.")
                st.caption("The issue count and status below are now saved in the department dashboard.")
                if result.get("items"):
                    st.write("We recorded these issue items:")
                    for item in result["items"]:
                        st.markdown(
                            f"- **{item['category_name']}** · {item['status']} · "
                            f"{item['complaint_count']} report(s)"
                        )
                else:
                    st.write(
                        f"**{result['category_name']}** · {result['status']} · "
                        f"{result['complaint_count']} report(s)"
                    )
            if st.button("Dismiss receipt", key="dismiss_student_receipt"):
                st.session_state.pop("student_last_submission", None)
                st.rerun()

    st.markdown("### Your submitted reports")
    active_student_hash = st.session_state.get("active_student_hash")
    own_rows = []
    if active_student_hash:
        for cat_id, info in registry.items():
            if not info.get("is_demo") and active_student_hash in (info.get("unique_students") or []):
                own_rows.append({
                    "Issue": info.get("category_name", "Complaint"),
                    "Status": "Under staff review" if info.get("requires_review") else info.get("status", "Open"),
                    "Reports in this issue": info.get("complaint_count", 0),
                })
    if own_rows:
        st.dataframe(pd.DataFrame(own_rows), use_container_width=True, hide_index=True)
        st.caption("Resolved reports stay here so you can check the outcome. Your roll number is not displayed.")
    else:
        st.caption("After you submit a complaint in this browser, its current status will appear here.")

    public_df = df[
        df["Target Type"].isin(["Lab", "Classroom", "General"])
        & ~df["Requires Review"] & ~df["Demo"]
    ].copy()
    if public_df.empty:
        st.info("There are no public campus or infrastructure issues yet.")
        return
    st.markdown("### Campus issue status")
    open_df = public_df[public_df["Status"] == "Open"]
    working_df = public_df[public_df["Status"] == "In Progress"]
    resolved_df = public_df[public_df["Status"] == "Resolved"]
    m1, m2, m3 = st.columns(3)
    m1.metric("Open issues", len(open_df))
    m2.metric("Being worked on", len(working_df))
    m3.metric("Resolved", len(resolved_df))
    public_cols = ["Grievance Category", "Location / Room", "Reported Complaints", "Status"]
    active_df = public_df[public_df["Status"] != "Resolved"]
    if not active_df.empty:
        st.markdown("#### Open and in progress")
        st.dataframe(
            active_df[public_cols].sort_values(
                ["Status", "Reported Complaints", "Grievance Category"],
                ascending=[True, False, True],
            ),
            use_container_width=True,
            hide_index=True,
        )
    with st.expander(f"Resolved issues ({len(resolved_df)})", expanded=False):
        if resolved_df.empty:
            st.caption("No issues have been marked resolved yet.")
        else:
            st.dataframe(
                resolved_df[public_cols].sort_values(
                    ["Reported Complaints", "Grievance Category"],
                    ascending=[False, True],
                ),
                use_container_width=True,
                hide_index=True,
            )


def classify_live_complaint(test_input: str, registry: dict, student_id: str | None = None) -> dict:
    """Clean, split, filter and save one live review through a single app path."""
    cleaned = data_clean.clean_text(test_input)
    fragments = data_clean.split_complaints(cleaned) if cleaned else []
    if not fragments:
        fragments = [test_input]
    results = []
    noise_records = []
    for index, fragment in enumerate(fragments, start=1):
        reason = data_clean.classify_noise(fragment)
        if reason:
            noise_records.append({
                "complaint_id": f"LIVE-{uuid.uuid4().hex[:12]}-{index}",
                "student_id": student_id,
                "raw_text": fragment,
                "reason": reason,
                "source_file": "live_submission",
            })
            continue
        results.append(_classify_one_live_complaint(fragment, registry, student_id))
    if noise_records:
        unclassified_log.append_noise(noise_records)
    if not results:
        return {"skipped": True, "reason": noise_records[0]["reason"] if noise_records else "empty_or_unusable"}
    if len(results) == 1:
        return results[0]
    return {
        "category_name": f"{len(results)} issues",
        "status": "Saved",
        "requires_review": any(item.get("requires_review") for item in results),
        "items": results,
        "method": "Each issue was classified separately",
    }


def _classify_one_live_complaint(test_input: str, registry: dict, student_id: str | None = None) -> dict:
    """Classifies one complaint AND persists it (registry counts, report log, FAISS).

    Returns a plain dict so the result can survive the st.rerun() that refreshes the
    dashboard numbers right after saving.
    """
    cleaned = data_clean.clean_text(test_input)
    room = data_clean.extract_room_number(test_input)
    entity_name, target_type = data_clean.extract_entity_and_type(test_input, room)

    faiss_index = vector_store.create_or_load_index(FAISS_INDEX_FILE)
    vector_metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
    query_emb = embeddings.generate_single_embedding(cleaned or test_input)

    category_id = None
    method = ""
    created = False
    entity_name = data_clean.canonicalize_entity_name(entity_name)
    candidate_registry = llm_pass.build_candidate_registry(
        registry, faiss_index, vector_metadata,
        [{"embedding": query_emb, "entity_name": entity_name, "room_number": room}]
    )
    llm_res = llm_pass.classify_or_propose_category(
        cleaned or test_input, room, registry,
        entity_name=entity_name, target_type=target_type,
        candidate_registry=candidate_registry
    )
    final_entity = data_clean.canonicalize_entity_name(
        entity_name if entity_name != "General" else llm_res.get("entity_name", "General")
    )
    proposed_target = str(llm_res.get("target_type") or "").strip()
    final_type = proposed_target if proposed_target in {"Faculty", "Lab", "Classroom", "General"} else target_type
    faculty_whitelist_review = False
    if str(final_type).casefold() == "faculty":
        final_entity, faculty_whitelist_review = data_clean.resolve_faculty_entity(test_input, final_entity)
    issue_type = llm_res.get("issue_type") or llm_res.get("proposed_name") or "Unclear Complaint - Needs Review"
    requires_review = bool(llm_res.get("requires_review")) or faculty_whitelist_review or category_manager.requires_sensitive_review(
        final_type, test_input, issue_type
    )
    match_id = llm_res.get("category_id")
    if llm_res.get("action") == "MATCH" and match_id in registry and not requires_review:
        if category_manager.category_match_is_safe(
            registry, match_id, room, final_entity, final_type, issue_type,
            faiss_index, vector_metadata, query_emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
        ):
            category_id = match_id
            method = f"🧠 Verified match for {final_entity}"
        else:
            # Reclassify without category suggestions; a bad candidate cannot leak through.
            llm_res = llm_pass.classify_or_propose_category(
                cleaned or test_input, room, registry, entity_name=final_entity,
                target_type=final_type, candidate_registry={}, _grounding_retry=True,
            )
            requires_review = bool(llm_res.get("requires_review")) or category_manager.requires_sensitive_review(
                final_type, test_input, llm_res.get("issue_type", issue_type)
            )
            issue_type = llm_res.get("issue_type") or "Unclear Complaint - Needs Review"
            final_entity = data_clean.canonicalize_entity_name(llm_res.get("entity_name") or final_entity)
            final_type = llm_res.get("target_type") or final_type
            if str(final_type).casefold() == "faculty":
                final_entity, whitelist_review = data_clean.resolve_faculty_entity(test_input, final_entity)
                requires_review = requires_review or whitelist_review

    if category_id is None:
        new_name = llm_res.get("proposed_name") or f"Issue in {room}"
        if not requires_review:
            direct_id = category_manager.find_category_by_room_and_issue(
                registry, room, new_name, entity_name=final_entity, issue_type=issue_type
            )
            if direct_id and category_manager.category_match_is_safe(
                registry, direct_id, room, final_entity, final_type, issue_type,
                faiss_index, vector_metadata, query_emb, MATCH_TEXT_SIMILARITY_THRESHOLD,
            ):
                category_id = direct_id
                method = "🧠 Verified exact-label match"
        if category_id is None:
            category_id = category_manager.add_category(
                registry=registry,
                category_name=new_name,
                room_number=room,
                description=llm_res.get("proposed_description") or f"Complaints regarding {final_entity}",
                example_complaint=test_input,
                entity_name=final_entity,
                target_type=final_type,
                issue_type=issue_type,
                severity=llm_res.get("severity", "Medium"),
                urgency_reason=llm_res.get("urgency_reason", ""),
                recommended_owner=llm_res.get("recommended_owner", ""),
                severity_source=llm_res.get("severity_source", "llm"),
                student_id=student_id,
                requires_review=requires_review,
                filepath=REGISTRY_JSON,
            )
            created = True
            method = "🟡 Saved for HOD review" if requires_review else "🧠 LLM created a new category"
    entity_name, target_type = final_entity, final_type

    if not created:
        category_manager.increment_category_count(
            registry, category_id, test_input, REGISTRY_JSON, student_id=student_id
        )

    vector_store.add_complaint_vector(
        index=faiss_index,
        metadata=vector_metadata,
        embedding=query_emb,
        category_id=category_id,
        room_number=room,
        complaint_text=test_input,
        entity_name=entity_name,
        target_type=target_type
    )
    vector_store.save_vector_store(faiss_index, vector_metadata, FAISS_INDEX_FILE, VECTOR_METADATA_FILE)

    info = registry.get(category_id, {})
    return {
        "category_id": category_id,
        "category_name": info.get("category_name", ""),
        "room": info.get("room_number", room),
        "entity_name": info.get("entity_name", entity_name),
        "target_type": info.get("target_type", target_type),
        "severity": str(info.get("severity", "Medium")),
        "urgency_reason": info.get("urgency_reason", ""),
        "recommended_owner": info.get("recommended_owner", ""),
        "complaint_count": info.get("complaint_count", 0),
        "unique_students": category_manager.get_unique_student_count(info),
        "status": info.get("status", "Open"),
        "method": method,
        "created": created,
        "requires_review": bool(info.get("requires_review", requires_review)),
    }


def render_live_result(result: dict):
    """Shows the saved classification and confirms it is now part of the dashboard."""
    if result.get("skipped"):
        st.warning(f"Skipped as {result.get('reason')}; the item was logged as unclassified.")
        return
    if result.get("items"):
        if result.get("requires_review"):
            st.warning(f"Received {len(result['items'])} issue items; at least one needs HOD classification review.")
        else:
            st.success(f"Saved {len(result['items'])} issue items. Dashboard numbers now include them.")
        st.dataframe(
            pd.DataFrame([{
                "Issue": item["category_name"],
                "Review": "Needs HOD review" if item.get("requires_review") else "Classified",
                "Severity": item["severity"],
                "Status": item["status"],
                "Reports": item["complaint_count"],
            } for item in result["items"]]),
            use_container_width=True,
            hide_index=True,
        )
        return
    action = "New category created" if result.get("created") else "Existing category updated"
    if result.get("requires_review"):
        st.warning("Received and saved for HOD classification review. It was not auto-merged with another issue.")
    else:
        st.success(f"Saved to the registry — {action}. Dashboard numbers now include this report.")

    r1, r2 = st.columns(2)
    r1.markdown(f"**Category:** `[{result['category_id']}] {result['category_name']}`")
    r1.markdown(f"**Target Entity:** `{result['entity_name']}` (`{result['target_type']}`)")
    r1.markdown(f"**Location / Room:** `{result['room']}`")
    r2.markdown(f"**Severity:** `{result['severity']}` • **Status:** `{result['status']}`")
    r2.markdown(
        f"**Reports:** {result['complaint_count']} • "
        f"**Unique Students:** {result['unique_students']}"
    )
    if result.get("urgency_reason"):
        r2.caption(f"**Why urgent:** {result['urgency_reason']}")
    if result.get("recommended_owner"):
        r2.caption(f"**Recommended Owner:** {result['recommended_owner']}")
    st.caption(f"Method: {result.get('method') or 'n/a'}")


def main():
    scrub_legacy_vector_text()
    page = st.sidebar.radio(
        "Open page", ["Student", "Staff"],
        index=1 if COOKIES.get("staff_session") else 0,
        key="app_page",
    )
    if page == "Staff":
        profile = auth.render_login(st, COOKIES)
        if not profile:
            if auth.user_count() == 0:
                st.info("Set up the first staff account by running python create_user.py, then sign in here.")
            return
        st.sidebar.caption(f"Signed in: {profile['username']} ({profile['role']})")
        st.sidebar.caption("Dashboard refreshes automatically every 15 seconds.")
        if st.sidebar.button("Sign out"):
            auth.revoke_session(
                st.session_state.get("staff_session_token") or COOKIES.get("staff_session", "")
            )
            COOKIES["staff_session"] = ""
            COOKIES.save()
            st.session_state.pop("staff_session_token", None)
            st.session_state.pop("auth_profile", None)
            st.rerun()
    else:
        profile = None

    st_autorefresh(interval=15_000, limit=None, key="complaint_data_refresh")

    st.markdown(
        """
        <div class="hero">
            <div class="eyebrow">AIML Department Command Center</div>
            <h1>Grievance &amp; Academic Intelligence</h1>
            <p>Entity-aware tracking by faculty, lab, classroom and issue — ranked by distinct students affected.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    df, registry = load_dashboard_data()
    demo_reports = sum(
        int(info.get("complaint_count", 0))
        for info in registry.values() if isinstance(info, dict) and info.get("is_demo")
    )
    if demo_reports:
        st.warning(
            f"DEMO DATA ONLY: this dashboard includes {demo_reports} sample reports. "
            "They were not submitted by students and must not be used for real decisions."
        )

    if profile is None:
        render_student_view(df, registry)
        return

    if df.empty:
        st.warning("⚠️ No complaints data found in registry! Run `python main.py aiml_college_complaints_50.csv --reset` first.")
        return

    if profile["role"] == "faculty":
        render_faculty_view(df, profile["entities"])
        return

    review_rows = df[df["Requires Review"] == True]
    if not review_rows.empty:
        st.warning(f"{len(review_rows)} complaint group(s) need HOD classification review. They are excluded from auto-merging.")
        with st.expander("Open classification review queue", expanded=True):
            for _, review_row in review_rows.iterrows():
                info = registry.get(review_row["Category ID"], {})
                examples = info.get("example_complaints", []) or []
                with st.container(border=True):
                    st.markdown(
                        f"**[{review_row['Category ID']}] {review_row['Grievance Category']}** · "
                        f"{review_row['Entity / Person / Place']} · {review_row['Location / Room']} · "
                        f"{review_row['Reported Complaints']} report(s)"
                    )
                    if examples:
                        st.write("Student report (staff only):")
                        st.text(examples[-1])
                    st.caption("The classifier could not safely verify the issue. Review the original report before taking action or changing its category.")
                    review_id = str(review_row["Category ID"])
                    review_target = str(info.get("target_type", "General"))
                    if review_target not in ["Faculty", "Lab", "Classroom", "General"]:
                        review_target = "General"
                    with st.form(f"review_classification_{review_id}"):
                        corrected_title = st.text_input(
                            "Confirmed issue title", value=str(info.get("category_name", "")),
                            key=f"review_title_{review_id}",
                        )
                        corrected_issue = st.text_input(
                            "Confirmed issue type", value=str(info.get("issue_type", "")),
                            key=f"review_issue_{review_id}",
                        )
                        review_col1, review_col2 = st.columns(2)
                        with review_col1:
                            corrected_entity = st.text_input(
                                "Confirmed person / place", value=str(info.get("entity_name", "General")),
                                key=f"review_entity_{review_id}",
                            )
                        with review_col2:
                            corrected_room = st.text_input(
                                "Confirmed room / location", value=str(info.get("room_number", "General")),
                                key=f"review_room_{review_id}",
                            )
                        corrected_target = st.selectbox(
                            "Confirmed target type", ["Faculty", "Lab", "Classroom", "General"],
                            index=["Faculty", "Lab", "Classroom", "General"].index(review_target),
                            key=f"review_target_{review_id}",
                        )
                        confirmed = st.checkbox(
                            "I reviewed the original report and verified these details",
                            key=f"review_confirm_{review_id}",
                        )
                        approve = st.form_submit_button("Save reviewed classification")
                    if approve:
                        if not confirmed:
                            st.error("Check the review confirmation after reading the report.")
                        elif not corrected_title.strip() or not corrected_issue.strip() or not corrected_entity.strip():
                            st.error("Issue title, issue type, and person/place are required.")
                        elif "needs review" in corrected_issue.casefold() or "unclear complaint" in corrected_issue.casefold():
                            st.error("Replace the unclear issue type with a specific, evidence-based issue before approving.")
                        else:
                            final_entity = data_clean.canonicalize_entity_name(corrected_entity)
                            info.update({
                                "category_name": corrected_title.strip(),
                                "issue_type": corrected_issue.strip(),
                                "entity_name": final_entity,
                                "room_number": corrected_room.strip() or "General",
                                "target_type": corrected_target,
                                "requires_review": False,
                                "reviewed_at": datetime.now().isoformat(timespec="seconds"),
                                "reviewed_by": profile["username"],
                            })
                            category_manager.save_registry(registry, REGISTRY_JSON)
                            review_metadata = vector_store.load_vector_metadata(VECTOR_METADATA_FILE)
                            for meta in review_metadata.values():
                                if str(meta.get("category_id")) == review_id:
                                    meta["entity_name"] = final_entity
                                    meta["room_number"] = info["room_number"]
                                    meta["target_type"] = corrected_target
                            vector_store.save_vector_metadata(review_metadata, VECTOR_METADATA_FILE)
                            st.rerun()

    # Sidebar Filters for HOD
    st.sidebar.header("🔍 HOD Filters")
    target_options = ["All Targets", "Faculty", "Lab", "Classroom", "General"]
    selected_target = st.sidebar.selectbox("Filter by Target Type:", target_options)

    entity_options = ["All Entities"] + sorted(df["Entity / Person / Place"].unique().tolist())
    selected_entity = st.sidebar.selectbox("Filter by Specific Teacher / Lab / Room:", entity_options)

    severity_options = ["All Severities", "Critical", "High", "Medium", "Low"]
    selected_severity = st.sidebar.selectbox("Filter by Urgency:", severity_options)

    search_kw = st.sidebar.text_input("Search Keyword:", placeholder="e.g. Basva, GPU, 5A, Marks").strip()
    show_resolved = st.sidebar.checkbox(
        "Show resolved complaints",
        value=False,
        help="Resolved tickets are hidden from rankings, entities and lists by default."
    )
    st.sidebar.markdown("---")
    st.sidebar.caption("Build 3 · open-items ranking · live-saved classifier")

    verified_df = df[~df["Requires Review"]].copy()
    filtered_df = verified_df.copy()
    if selected_target != "All Targets":
        filtered_df = filtered_df[filtered_df["Target Type"] == selected_target]
    if selected_entity != "All Entities":
        filtered_df = filtered_df[filtered_df["Entity / Person / Place"] == selected_entity]
    if selected_severity != "All Severities":
        filtered_df = filtered_df[filtered_df["Severity"] == selected_severity]
    if search_kw:
        filtered_df = filtered_df[
            filtered_df["Grievance Category"].str.contains(search_kw, case=False, na=False)
            | filtered_df["Entity / Person / Place"].str.contains(search_kw, case=False, na=False)
            | filtered_df["Executive Summary"].str.contains(search_kw, case=False, na=False)
        ]

    # Resolved tickets are closed work: hide them from rankings/entities/lists unless asked.
    resolved_hidden = 0
    if not show_resolved:
        resolved_hidden = int((filtered_df["Status"] == "Resolved").sum())
        filtered_df = filtered_df[filtered_df["Status"] != "Resolved"]
    entity_df = verified_df if show_resolved else verified_df[verified_df["Status"] != "Resolved"]

    # Top KPIs
    total_complaints = int(df["Reported Complaints"].sum())
    faculty_complaints = int(verified_df[verified_df["Target Type"] == "Faculty"]["Reported Complaints"].sum())
    lab_room_complaints = int(verified_df[verified_df["Target Type"].isin(["Lab", "Classroom"])]["Reported Complaints"].sum())
    students_affected = len({
        student_hash
        for info in registry.values()
        for student_hash in info.get("unique_students", []) or []
    })
    open_items = int(len(verified_df[verified_df["Status"] != "Resolved"]))

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total Complaints", f"{total_complaints:,}")
    k2.metric("Faculty-Related Complaints", faculty_complaints)
    k3.metric("Lab & Classroom Issues", lab_room_complaints)
    k4.metric("Unique Students Affected", f"{students_affected:,}",
              help="Distinct reporting students across all categories; identities are not shown.")
    k5.metric("Open / Unresolved Categories", open_items)

    st.markdown("<br>", unsafe_allow_html=True)

    tab_entities, tab_rank, tab_synthesis, tab_actions, tab_live = st.tabs([
        "🎯 Entities",
        "🔥 Priority Ranking",
        "📊 Executive Synthesis",
        "📋 Action Matrix",
        "🧪 Live Classifier"
    ])

    # TAB 1: Entity Drill-Down (HOD's main workflow!)
    with tab_entities:
        st.subheader("🎯 Specific Person, Lab & Classroom Accountability")
        sub_fac, sub_lab, sub_room = st.tabs(["👨‍🏫 By Faculty", "💻 By Lab", "🏫 By Classroom"])
        if resolved_hidden:
            st.caption(f"{resolved_hidden} resolved ticket(s) hidden — tick **Show resolved complaints** in the sidebar to see them.")
        with sub_fac:
            render_entity_drilldown(entity_df, "Faculty", "Faculty")
        with sub_lab:
            render_entity_drilldown(entity_df, "Lab", "Lab")
        with sub_room:
            render_entity_drilldown(entity_df, "Classroom", "Classroom")

    # TAB 2: Priority Ranking
    with tab_rank:
        st.subheader("🚨 Top 10 Highest Impact Issues for HOD Action")
        if resolved_hidden:
            st.caption(f"{resolved_hidden} resolved ticket(s) excluded from this ranking.")
        top10 = filtered_df.head(10).sort_values(
            by=["_severity_rank", "Unique Students", "_last_ts"],
            ascending=[True, True, True],
            na_position="first"
        )
        color_map = {"Critical": "#d62728", "High": "#ff7f0e", "Medium": "#1f77b4", "Low": "#2ca02c"}

        c_left, c_right = st.columns([3, 2])
        with c_left:
            if not top10.empty:
                fig_bar = px.bar(
                    top10,
                    x="HOD Impact Score",
                    y="Grievance Category",
                    color="Severity",
                    color_discrete_map=color_map,
                    orientation="h",
                    text="Reported Complaints",
                    hover_data=["Entity / Person / Place", "Location / Room", "Unique Students", "Status"],
                    template="plotly_white"
                )
                fig_bar.update_layout(
                    height=420,
                    margin=dict(l=10, r=10, t=10, b=10),
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)"
                )
                st.plotly_chart(fig_bar, use_container_width=True, config={"displayModeBar": False})
        with c_right:
            st.markdown("**Severity Breakdown**")
            sev_df = filtered_df["Severity"].value_counts().reset_index()
            sev_df.columns = ["Severity", "Count"]
            if not sev_df.empty:
                fig_pie = px.pie(
                    sev_df, values="Count", names="Severity", color="Severity",
                    color_discrete_map=color_map, hole=0.45, template="plotly_white"
                )
                fig_pie.update_layout(
                    height=380,
                    margin=dict(l=10, r=10, t=10, b=10),
                    paper_bgcolor="rgba(0,0,0,0)"
                )
                st.plotly_chart(fig_pie, use_container_width=True, config={"displayModeBar": False})

        st.markdown("---")
        st.subheader("🆕 Classified in the Last 7 Days")
        recent_df = filtered_df.dropna(subset=["_last_ts"])
        recent_df = recent_df[
            recent_df["_last_ts"] >= pd.Timestamp.now() - pd.Timedelta(days=7)
        ].sort_values("_last_ts", ascending=False)
        if recent_df.empty:
            st.caption("No complaints classified in the last 7 days (older imports have no report log).")
        else:
            st.caption(
                f"{int(recent_df['Reported Complaints'].sum())} report(s) across "
                f"{len(recent_df)} categor{'y' if len(recent_df) == 1 else 'ies'} — newly classified "
                "complaints appear at the top of this list immediately."
            )
            st.dataframe(
                recent_df[[
                    "Category ID", "Grievance Category", "Entity / Person / Place",
                    "Location / Room", "Severity", "Reported Complaints", "Last Reported", "Status"
                ]],
                use_container_width=True,
                hide_index=True
            )

    # TAB 3: Executive Synthesis (briefing, digests, duplicate audit)
    with tab_synthesis:
        render_synthesis_tab(registry)

    # TAB 4: Full Action Matrix + Ticket Status Updater
    with tab_actions:
        st.subheader(f"📋 Action Matrix ({len(filtered_df)} Categories)")
        if resolved_hidden:
            st.caption(
                f"{resolved_hidden} resolved ticket(s) hidden. Tick **Show resolved complaints** in the sidebar "
                "to review or reopen them."
            )

        # Quick Status Updater for HOD
        with st.expander("✏️ Update Ticket Status (Open / In Progress / Resolved)", expanded=False):
            col_u1, col_u2, col_u3 = st.columns([2, 2, 1])
            with col_u1:
                cat_choices = [f"{r['Category ID']} — {r['Grievance Category']}" for _, r in df.iterrows()]
                picked = st.selectbox("Select Category:", cat_choices)
                picked_id = picked.split(" — ")[0]
            with col_u2:
                new_status = st.selectbox("New Status:", ["Open", "In Progress", "Resolved"])
            with col_u3:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("Save Status"):
                    category_manager.update_category_status(
                        registry, picked_id, new_status, REGISTRY_JSON,
                        actor=profile["username"]
                    )
                    st.success(f"Updated {picked_id} to {new_status}!")
                    st.rerun()

        csv_export = filtered_df.drop(columns=["_last_ts"]).to_csv(index=False).encode("utf-8")
        st.download_button(
            label="📥 Download HOD Action Report (CSV)",
            data=csv_export,
            file_name="AIML_HOD_Action_Report.csv",
            mime="text/csv"
        )

        show_cols = [
            "Category ID", "Grievance Category", "Target Type", "Entity / Person / Place",
            "Location / Room", "Severity", "Urgency Reason", "Recommended Owner",
            "Reported Complaints", "Unique Students", "Reports (7d)", "Last Reported",
            "HOD Impact Score", "Status", "Action Authority", "Executive Summary"
        ]
        st.dataframe(filtered_df[show_cols], use_container_width=True, hide_index=True)

    # TAB 4: Live Classifier
    with tab_live:
        st.subheader("🧪 Live Entity-Aware Grievance Classifier")
        test_input = st.text_area(
            "Enter Student Complaint / Email:",
            placeholder="e.g. Prof. Basva teaches derivations too fast in Room 5A"
        )
        student_id = st.text_input(
            "Student ID / Roll No (optional — used for distinct-student counts):",
            placeholder="e.g. 22AIML014"
        )
        if st.button("Classify & Save Grievance", type="primary"):
            if not test_input.strip():
                st.warning("Please enter complaint text.")
            else:
                with st.spinner("Extracting entities, searching FAISS & calling the LLM..."):
                    st.session_state["live_result"] = classify_live_complaint(
                        test_input, registry, student_id=student_id.strip() or None
                    )
                st.rerun()

        saved_result = st.session_state.get("live_result")
        if saved_result:
            st.markdown("---")
            render_live_result(saved_result)


if __name__ == "__main__":
    main()
