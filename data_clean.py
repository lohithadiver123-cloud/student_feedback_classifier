"""
data_clean.py
Production-grade text cleaning, boilerplate stripping, and Entity + Location extraction
for student complaints, emails, and feedback.
"""

import json
import os
import re
from functools import lru_cache
import pandas as pd

ENTITIES_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "entities_config.json")

# Common email greetings, prefixes, and noise phrases to strip
NOISE_PREFIXES = [
    r"^(?:respected|dear)\s+(?:sir(?:/madam)?|sirm/adam|madam|hod|all|faculty|prof(?:\.|essor)?\s*[\w\.\s]*?)\s*[:,!-]*\s*",
    r"^(?:hello|hlelo|hi|hey)\s+(?:sir|all|hod|there|everyone|guys)\s*[:,!-]*\s*",
    r"^draft\s+(?:for\s+)?hod\s*[:,!-]*\s*",
    r"^additional\s+comments\s*[:,!-]*\s*",
    r"^fe+d+b+a*c*k\s*[:,!-]*\s*",
    r"^any\s+suggestions(?:\s+for\s+(?:the\s+)?department)?\s*[\?:,!-]*\s*",
    r"^what\s+p+r+o+b+l+e+m+s+\s+did\s+you\s+fa+c+e+\s*[\?:,!-]*\s*",
    r"^ok\s+so\s*[:,!-]*\s*",
    r"^concern\s*[:,!-]*\s*",
    r"^request\s*[:,!-]*\s*",
]

# Common email signatures, footers, and noise suffixes to strip
NOISE_SUFFIXES = [
    r"(?:sent\s+from\s+my\s+(?:iphone|android)|get\s+outlook\s+for\s+android).*",
    r"confidential:.*",
    r"contact:\s*\d+.*",
    r"mail\s+me\s+at\s+[\w\.-]+@[\w\.-]+.*",
    r"see\s+https?://\S+.*",
    r"(?:\r?\n|^)[ \t]*(?:regards|sincerely|sincerley|thanks|thaanks|thank\s+you|yours\s+faithfully)[,!. ]*(?:\r?\n.*)?$",
    r"\b(?:lmk|pls\s+react\s+if\s+same|pls\s+reaact\s+if\s+same|pls\s+recat\s+if\s+same|pls\s+reply|thoughts\?|sir\s+please\s+help)\b.*",
    r"\b(?:koi\s+sunta\s+hi\s+nahi|bilkul\s+bekaar\s+hai|ekdum\s+kharab\s+hai|bohot\s+slow\s+hai|yaar)\b.*",
]

_EXCLUDED_PERSON_WORDS = {
    "sir", "madam", "hod", "all", "department", "students", "student",
    "there", "everyone", "guys", "team", "class", "lab"
}


@lru_cache(maxsize=4)
def load_entities_config(filepath: str = ENTITIES_CONFIG_FILE) -> dict:
    """Loads canonical faculty, lab, venue, and classroom code aliases."""
    if not os.path.exists(filepath):
        return {"faculty": {}, "labs": {}, "special_venues": {}, "classroom_codes": []}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"faculty": {}, "labs": {}, "special_venues": {}, "classroom_codes": []}


def canonicalize_entity_name(value: str) -> str:
    """Normalize only explicitly configured faculty aliases; never guess by fuzzy name."""
    original = str(value or "").strip()
    normalized = re.sub(r"[^a-z0-9]+", " ", original.casefold()).strip()
    for canonical, aliases in load_entities_config().get("faculty", {}).items():
        candidates = [canonical, *(aliases or [])]
        for candidate in candidates:
            candidate_normalized = re.sub(r"[^a-z0-9]+", " ", str(candidate).casefold()).strip()
            if normalized == candidate_normalized:
                return canonical
    return original


def extract_known_faculty_mentions(text: str) -> list[str]:
    """Return exact configured faculty mentions, longest aliases first, canonicalized."""
    normalized_text = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()
    if not normalized_text:
        return []
    mentions = []
    faculty = load_entities_config().get("faculty", {})
    candidates = []
    for canonical, aliases in faculty.items():
        for alias in [canonical, *(aliases or [])]:
            normalized_alias = re.sub(r"[^a-z0-9]+", " ", str(alias).casefold()).strip()
            if normalized_alias:
                candidates.append((normalized_alias, canonical))
    for alias, canonical in sorted(candidates, key=lambda item: len(item[0]), reverse=True):
        if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", normalized_text):
            if canonical not in mentions:
                mentions.append(canonical)
    return mentions


def resolve_faculty_entity(complaint_text: str, proposed_entity: str) -> tuple[str, bool]:
    """Require one explicitly mentioned whitelist faculty name for automatic routing."""
    mentions = extract_known_faculty_mentions(complaint_text)
    proposed = canonicalize_entity_name(proposed_entity)
    if len(mentions) == 1:
        # A model/person conflict is visible to the HOD, while the record is anchored
        # to the one name actually present in the student's text.
        conflict = proposed not in ("", "General", mentions[0])
        return mentions[0], conflict
    return ("Unconfirmed faculty" if not mentions else "Multiple faculty (review)"), True


def clean_text(text: str) -> str:
    """
    Cleans noisy student emails, portal tickets, and WhatsApp messages:
    - Strips HTML tags (<p>, <br>, etc.)
    - Removes priority labels ([High], [Critical], etc.)
    - Removes email greetings ("Dear Sir", "Respected HOD", etc.)
    - Removes email signatures and disclaimers
    - Normalizes whitespace
    """
    if pd.isna(text) or text is None:
        return ""

    t = str(text)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\bA\s*/\s*C\b", "AC", t, flags=re.I)
    t = re.sub(r"\[\s*(?:high|low|medium|critical|urgent|medimu|loww)\s*\]", " ", t, flags=re.I)

    for _ in range(3):
        for pattern in NOISE_PREFIXES:
            t = re.sub(pattern, " ", t, flags=re.I)

    for pattern in NOISE_SUFFIXES:
        t = re.sub(pattern, " ", t, flags=re.I | re.M)

    t = re.sub(r"[^\w\s\.,\?!'-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()

    if len(t) < 3 or re.match(r"^[\.\?!,-]+$", t) or t.lower() in ("test", "test test", "hi", "hello"):
        return ""

    return t


# =====================================================================
# Noise filtering (praise / greetings / meaningless text)
# =====================================================================

_PRAISE_PATTERNS = [
    r"\b(?:thank(?:s| you)?|thnx|thx|ty)\b",
    r"\b(?:great|good|nice|excellent|wonderful|amazing|awesome|helpful|brilliant|superb)\b",
    r"\b(?:appreciate|appreciated|grateful)\b",
    r"\b(?:well (?:taught|explained|done)|clear explanation|good session|nice class|great session)\b",
    r"\b(?:no (?:issues?|complaints?|problems?)|all good|everything (?:is )?(?:fine|good|ok))\b",
    r"\b(?:keep it up|carry on)\b",
]

_COMPLAINT_MARKERS = re.compile(
    r"\b(?:not|no|never|none|without|unable|can'?t|cannot|don'?t|doesn'?t|didn'?t|isn'?t|wasn'?t|"
    r"aren'?t|lacks?|lacking|missing|broken|fail(?:ed|ing|s)?|issue|problems?|complaints?|"
    r"hazard|unsafe|poor|bad|worst|slow|delay(?:ed|s)?|wrong|error|crash(?:es|ed)?|dead|down|"
    r"dirty|unavailable|insufficient|blocked|flicker(?:s|ing)?|leak(?:s|ing)?)\b",
    re.I,
)

_GREETING_ONLY = re.compile(
    r"^(?:(?:dear|respected)\s+)?"
    r"(?:(?:good\s+(?:morning|afternoon|evening))|hello|hi|hey|greetings)?\s*[,!.\-]*\s*"
    r"(?:sir|madam|hod|all|team|everyone|students)?\s*[,!.\-]*$",
    re.I,
)

_MEANINGLESS_TEXTS = {
    "test", "testing", "test test", "hi", "hello", "hey", "na", "n/a", "nil", "none",
    "ok", "okay", "k", "nothing", "nothing works", "no", "abc", "asdf", "qwerty", "xyz",
}

_MEANINGLESS_PATTERNS = [
    r"^nothing (?:is )?(?:works?|working)$",
    r"^(?:test|testing)[\s\d]*$",
    r"^[a-z]{1,2}$",
]


def classify_noise(text: str) -> str | None:
    """
    Detects text that must NOT create a category or FAISS vector.

    Returns one of "empty_or_unusable", "greeting", "praise", "meaningless", or None
    when the text carries an actionable complaint. Pure praise is only filtered when no
    complaint marker (not / broken / delay / ...) and no contrast (but) is present.
    """
    cleaned = clean_text(text)
    if not cleaned:
        return "empty_or_unusable"

    compact = re.sub(r"[^a-z0-9\s/]", " ", cleaned.lower())
    compact = re.sub(r"\s+", " ", compact).strip()

    if compact in _MEANINGLESS_TEXTS or any(re.match(p, compact) for p in _MEANINGLESS_PATTERNS):
        return "meaningless"

    words = compact.split()
    if _COMPLAINT_MARKERS.search(compact) or " but " in f" {compact} ":
        return None

    if _GREETING_ONLY.match(cleaned.strip()):
        return "greeting"

    if any(re.search(pattern, compact) for pattern in _PRAISE_PATTERNS):
        if len(words) <= 8:
            return "praise"
        # Longer notes are praise only if they read like a thank-you/greeting note.
        if re.search(r"\b(?:thank|grateful|appreciate|keep it up|carry on)\b", compact):
            return "praise"

    return None


# =====================================================================
# Multi-complaint splitting
# =====================================================================

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")

_CLAUSE_SPLIT = re.compile(
    r"(?:\s*;\s*"
    r"|\s+(?:and\s+also|also|plus|as\s+well\s+as)\s+"
    r"|\s+and\s+(?:the|there(?:'s| is)?|our|my|we|in|at|another)\s+"
    r"|,\s*(?:and\s+)?(?:the|there(?:'s| is)?|our|my|we|in|at|another)\s+"
    r"|\s+but\s+)",
    re.I,
)

MAX_SPLIT_FRAGMENTS = 5
_MIN_FRAGMENT_WORDS = 3
_MIN_FRAGMENT_CHARS = 12


def _is_substantive_fragment(fragment: str) -> bool:
    text = fragment.strip(" .,;-!?")
    return len(text) >= _MIN_FRAGMENT_CHARS and len(text.split()) >= _MIN_FRAGMENT_WORDS


def split_complaints(cleaned_text: str) -> list[str]:
    """
    Splits a cleaned message that bundles several unrelated issues into separate complaints.

    Sentence boundaries are split first, then strong clause connectors ("and also",
    "and the ...", ";", ", the ...", "but"). Splitting only happens when at least two
    fragments are substantive, so ordinary single-issue sentences stay intact.
    """
    text = str(cleaned_text or "").strip()
    if not text:
        return []

    fragments: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        parts = [part.strip() for part in _CLAUSE_SPLIT.split(sentence) if part.strip()]
        fragments.extend(parts if parts else [sentence])

    substantive = [frag for frag in fragments if _is_substantive_fragment(frag)]
    if len(substantive) < 2:
        return [text]

    # Preserve order and drop short connector leftovers.
    ordered = [frag for frag in fragments if _is_substantive_fragment(frag)]
    return ordered[:MAX_SPLIT_FRAGMENTS]


def _match_alias_map(text_lower: str, alias_map: dict) -> str | None:
    """Finds the canonical name from an alias dictionary using longest-alias-first word boundaries."""
    candidates = []
    for canonical, aliases in alias_map.items():
        for alias in aliases:
            candidates.append((len(alias), canonical, alias))
    # Match longest alias first (e.g. 'AI Lab 1' before 'AI Lab')
    candidates.sort(key=lambda x: x[0], reverse=True)

    for _, canonical, alias in candidates:
        pattern = r"\b" + re.escape(alias.lower()) + r"\b"
        if re.search(pattern, text_lower):
            return canonical
    return None


def _normalize_room_ocr(value: str) -> str:
    """Normalize common OCR variants of room codes before extracting them."""
    text = re.sub(r"\b(\d)\s*-?\s*([A-Za-z])\s*-?\s*[oO]\s*-?\s*(\d{1,2})\b", r"\g<1>\g<2>0\g<3>", str(value))
    text = re.sub(r"\b(\d)\s*-\s*([A-Za-z])\s*-\s*(\d{2})\b", r"\1\2\3", text)
    text = re.sub(r"(?<=\d)o(?=\d)", "0", text, flags=re.I)
    return text


def extract_room_number(text: str, default_room: str = "") -> str:
    """
    Extracts or normalizes room/lab/venue location:
    - Uses default_room if explicitly provided in CSV.
    - Matches canonical labs and special venues from entities_config.json.
    - Matches classroom codes: 101, 204, 5A, 5DS, 3A, 6DS, 1F02, 2F02, A-204, B-110, etc.
    - Defaults to 'General'.
    """
    if default_room and not pd.isna(default_room):
        clean_def = str(default_room).strip()
        if clean_def and clean_def.lower() not in ("nan", "none", "", "general"):
            clean_def = _normalize_room_ocr(clean_def)
            clean_def = re.sub(r"^room\s*(?:no\.?\s*)?", "", clean_def, flags=re.I)
            code = re.fullmatch(r"(\d)\s*-?\s*([a-z])\s*-?\s*(\d{2})", clean_def, re.I)
            if code:
                clean_def = "".join(code.groups())
            return f"Room {clean_def.upper()}" if re.fullmatch(r"[a-z]?\d+[a-z]{0,3}|\d+[a-z]\d+", clean_def, re.I) else clean_def

    config = load_entities_config()
    text_clean = _normalize_room_ocr(re.sub(r"<[^>]+>", " ", str(text or "")))
    text_lower = text_clean.lower()

    # 1. Check canonical Labs
    lab_match = _match_alias_map(text_lower, config.get("labs", {}))
    if lab_match:
        return lab_match

    # 2. Check special venues (Seminar Hall 2, Smart Class, Tutorial Room 3)
    venue_match = _match_alias_map(text_lower, config.get("special_venues", {}))
    if venue_match:
        return venue_match

    # 3. Check generic Lab/Hall regex
    match_generic_venue = re.search(
        r"\b((?:seminar\s+hall|ai\s+lab|gpu\s+lab|data\s+science\s+lab|aiml\s+research\s+lab|tutorial\s+room)\s*#?\s*\d*)\b",
        text_clean,
        re.IGNORECASE,
    )
    if match_generic_venue:
        venue = match_generic_venue.group(1).strip()
        if len(venue) > 3:
            return venue.title()

    # 4. Check explicit room/classroom/block codes (e.g., "Room 5A", "class 5ds", "in 1f02", "room B-110")
    match_room = re.search(
        r"\b(?:room|rm|classroom|class|cabin|hall)(?:\s+no\.?)?\s*#?\s*([A-Za-z]?-?\d+[A-Za-z]{0,3}|\d+[A-Za-z]\d+)\b",
        text_clean,
        re.IGNORECASE,
    )
    if match_room:
        return f"Room {match_room.group(1).upper()}"

    # 5. Check known classroom codes (alphanumeric like 5A, 1F02 anytime; numeric like 101 with preposition)
    known_codes = config.get("classroom_codes", [])
    if known_codes:
        alpha_codes = [c for c in known_codes if not c.isdigit()]
        num_codes = [c for c in known_codes if c.isdigit()]
        if alpha_codes:
            sorted_alpha = sorted(alpha_codes, key=len, reverse=True)
            alpha_pat = r"\b(?:at|in|near|outside|for)?\s*(" + "|".join(re.escape(c) for c in sorted_alpha) + r")\b"
            m_alpha = re.search(alpha_pat, text_clean, re.IGNORECASE)
            if m_alpha:
                return f"Room {m_alpha.group(1).upper()}"
        if num_codes:
            sorted_num = sorted(num_codes, key=len, reverse=True)
            num_pat = r"\b(?:at|in|near|outside)\s+#?(" + "|".join(re.escape(c) for c in sorted_num) + r")\b"
            m_num = re.search(num_pat, text_clean, re.IGNORECASE)
            if m_num:
                trailing = text_clean[m_num.end():m_num.end() + 10].lower()
                if not re.match(r"^\s*(?:pm|am|week|weeks|day|days|min|minutes|gb|student|students)\b", trailing):
                    return f"Room {m_num.group(1).upper()}"

    return "General"


def extract_entity_and_type(text: str, room_number: str) -> tuple[str, str]:
    """
    Extracts the primary specific target entity and its type:
    Returns: (entity_name, target_type)
      - target_type in {"Faculty", "Lab", "Classroom", "General"}
    """
    text_clean = re.sub(r"<[^>]+>", " ", str(text or ""))

    # A name mention alone does not prove the complaint is about that person.
    # Leave person targeting to the classifier, which sees the whole sentence.
    # Check the location as a safe, deterministic hint.
    if room_number and room_number != "General":
        if "lab" in room_number.lower():
            return room_number, "Lab"
        return room_number, "Classroom"

    return "General", "General"


def detect_columns(df: pd.DataFrame) -> tuple[str, str | None, str | None, str | None]:
    """
    Auto-detects the column names for text, room, ID and student so any user dataset works.
    Returns: (text_col, room_col, id_col, student_col)
    """
    col_map = {c.lower().strip().replace(" ", "_"): c for c in df.columns}

    text_candidates = [
        "complaint_text", "complaint", "text", "review", "feedback",
        "issue", "description", "comment", "content", "student_review",
        "query", "message", "problem"
    ]
    text_col = None
    for cand in text_candidates:
        if cand in col_map:
            text_col = col_map[cand]
            break

    if not text_col:
        object_cols = [c for c in df.columns if df[c].dtype == object]
        if object_cols:
            text_col = max(
                object_cols,
                key=lambda column: df[column].dropna().astype(str).str.len().mean()
                if not df[column].dropna().empty else 0,
            )

    if not text_col:
        raise ValueError(f"Could not find a text column in CSV. Found columns: {list(df.columns)}")

    room_candidates = ["room_number", "room", "room_no", "roomno", "room_id", "location", "hostel_room"]
    room_col = None
    for cand in room_candidates:
        if cand in col_map:
            room_col = col_map[cand]
            break

    id_candidates = ["complaint_id", "id", "ticket_id", "review_id", "cid", "index"]
    id_col = None
    for cand in id_candidates:
        if cand in col_map:
            id_col = col_map[cand]
            break

    student_candidates = [
        "student_id", "studentid", "student", "student_email", "email", "mail",
        "roll_no", "rollno", "roll_number", "roll", "usn", "reg_no", "regno",
        "registration_no", "registration_number", "sid",
    ]
    student_col = None
    for cand in student_candidates:
        if cand in col_map:
            student_col = col_map[cand]
            break

    return text_col, room_col, id_col, student_col


def _normalize_student_id(value) -> str | None:
    """Returns a clean student identifier, or None when the dataset has no student column."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "null", "na", "n/a"):
        return None
    return text


def load_complaints_with_noise(csv_path: str) -> tuple[list[dict], list[dict]]:
    """
    Reads any complaint CSV and returns (actionable_complaints, noise_records).

    Pipeline per row:
      1. Clean boilerplate (greetings, signatures, priority labels).
      2. Drop pure praise / greetings / meaningless text into `noise_records` so the caller
         can log them without creating categories or FAISS vectors.
      3. Split a message that bundles several distinct issues into separate complaints, so
         each issue is embedded, counted and routed independently.
      4. Extract room + entity per fragment, falling back to the full message's context.
    """
    try:
        try:
            df = pd.read_csv(csv_path, encoding="utf-8")
        except UnicodeDecodeError:
            try:
                df = pd.read_csv(csv_path, encoding="utf-8-sig")
            except UnicodeDecodeError:
                df = pd.read_csv(csv_path, encoding="latin-1")
    except Exception as e:
        raise ValueError(f"Could not read complaints CSV '{csv_path}': {e}") from e

    text_col, room_col, id_col, student_col = detect_columns(df)
    print(
        f"[Dataset] Loaded '{csv_path}' ({len(df)} rows). Auto-detected text column: '{text_col}'"
        + (f", student column: '{student_col}'" if student_col else ", no student column (unique-student counting disabled)")
    )

    clean_records: list[dict] = []
    noise_records: list[dict] = []

    for idx, row in df.iterrows():
        raw_text = row[text_col]
        complaint_id = (
            str(row[id_col]).strip()
            if id_col and not pd.isna(row[id_col])
            else f"CMP_{idx+1:03d}"
        )
        student_id = _normalize_student_id(row[student_col]) if student_col else None

        noise_reason = classify_noise(raw_text)
        if noise_reason:
            noise_records.append({
                "complaint_id": complaint_id,
                "student_id": student_id,
                "raw_text": str(raw_text or "").strip(),
                "reason": noise_reason,
                "source_file": os.path.basename(csv_path),
            })
            continue

        cleaned = clean_text(raw_text)
        if not cleaned:
            noise_records.append({
                "complaint_id": complaint_id,
                "student_id": student_id,
                "raw_text": str(raw_text or "").strip(),
                "reason": "empty_or_unusable",
                "source_file": os.path.basename(csv_path),
            })
            continue

        raw_room = row[room_col] if room_col else ""
        full_room = extract_room_number(str(raw_text), default_room=raw_room)
        full_entity, full_type = extract_entity_and_type(str(raw_text), full_room)

        fragments = split_complaints(cleaned)
        split_count = len(fragments)

        for frag_index, fragment in enumerate(fragments, start=1):
            frag_noise = classify_noise(fragment)
            if frag_noise:
                noise_records.append({
                    "complaint_id": f"{complaint_id}.{frag_index}" if split_count > 1 else complaint_id,
                    "student_id": student_id,
                    "raw_text": fragment,
                    "reason": frag_noise,
                    "source_file": os.path.basename(csv_path),
                })
                continue

            frag_room = extract_room_number(fragment)
            if frag_room == "General":
                frag_room = full_room

            frag_entity, frag_type = extract_entity_and_type(fragment, frag_room)
            if frag_entity == "General":
                frag_entity, frag_type = full_entity, full_type

            clean_records.append({
                "complaint_id": f"{complaint_id}.{frag_index}" if split_count > 1 else complaint_id,
                "parent_complaint_id": complaint_id,
                "fragment_index": frag_index,
                "fragments_in_message": split_count,
                "student_id": student_id,
                "room_number": frag_room,
                "entity_name": frag_entity,
                "target_type": frag_type,
                "complaint_text": fragment if split_count > 1 else str(raw_text).strip(),
                "clean_text": fragment
            })

    return clean_records, noise_records


def load_and_clean_complaints(csv_path: str) -> list[dict]:
    """
    Backwards-compatible loader: returns only actionable complaints (noise is dropped).
    Use load_complaints_with_noise() when the noise log must be persisted.
    """
    records, _ = load_complaints_with_noise(csv_path)
    return records
