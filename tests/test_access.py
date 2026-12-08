"""
tests/test_access.py
Proves backend-enforced access rules through the FastAPI API:
- Students cannot view or update any complaints.
- Faculty A cannot list, count, view detail, or update Faculty B's complaints.
- Sensitive and awaiting-review complaints are strictly HOD-only (blocked for Faculty & Coordinators).
- Coordinators see and can update non-sensitive, reviewed complaints in their assigned areas (including other faculty).
- Status updates record status_history with note, changed_by, and changed_at.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

import api
import auth
import data_clean
import db
import llm_pass


@pytest.fixture()
def test_client(tmp_path, monkeypatch):
    auth_db = str(tmp_path / "auth.sqlite")
    complaints_db = str(tmp_path / "complaints.sqlite")
    monkeypatch.setenv("AUTH_DB_PATH", auth_db)
    monkeypatch.setenv("COMPLAINTS_DB_PATH", complaints_db)
    monkeypatch.setenv("SKIP_STARTUP_MIGRATION", "1")

    auth.initialize(auth_db)
    db.initialize(complaints_db)

    auth.create_user("hod_admin", "hod_password_1234", "hod")
    auth.create_user("surabhi", "fac_password_1234", "faculty", entities=["Prof. Surabhi"], roles=[])
    auth.create_user("basva", "fac_password_1234", "faculty", entities=["Prof. Basva"], roles=[])
    auth.create_user("kulkarni", "fac_password_1234", "faculty", entities=["Prof. Kulkarni"], roles=["exam"])
    auth.create_user(
        "erp_coordinator",
        "fac_password_1234",
        "faculty",
        entities=["Prof. Kulkarni"],
        roles=["erp"],
    )

    # Seed representative categories directly into isolated SQLite DB:
    # 1) Non-sensitive Faculty complaint about Prof. Surabhi (area: exam)
    c_surabhi_exam = db.record_classified_complaint(
        raw_text="Prof. Surabhi delayed quiz marks in Room 5A.",
        clean_text="Prof. Surabhi delayed quiz marks in Room 5A.",
        category_name="Prof. Surabhi - Delayed Quiz Marks - Room 5A",
        issue_type="Delayed Quiz Marks",
        area="exam",
        target_type="Faculty",
        entity_name="Prof. Surabhi",
        room_number="Room 5A",
        severity="High",
        requires_review=False,
        is_sensitive=False,
        db_path=complaints_db,
    )["category_id"]

    # 2) Non-sensitive Faculty complaint about Prof. Basva (area: other)
    c_basva_other = db.record_classified_complaint(
        raw_text="Prof. Basva teaches derivations too fast in Room 5A.",
        clean_text="Prof. Basva teaches derivations too fast in Room 5A.",
        category_name="Prof. Basva - Teaching Pace Too Fast - Room 5A",
        issue_type="Teaching Pace Too Fast",
        area="other",
        target_type="Faculty",
        entity_name="Prof. Basva",
        room_number="Room 5A",
        severity="Medium",
        requires_review=False,
        is_sensitive=False,
        db_path=complaints_db,
    )["category_id"]

    # 3) Faculty complaint in the ERP area, visible to its coordinator
    c_erp = db.record_classified_complaint(
        raw_text="Prof. Basva's portal access is not working.",
        clean_text="Prof. Basva's portal access is not working.",
        category_name="Prof. Basva - Portal Access Failure",
        issue_type="Portal Access Failure",
        area="erp",
        target_type="Faculty",
        entity_name="Prof. Basva",
        room_number="General",
        severity="Medium",
        requires_review=False,
        is_sensitive=False,
        db_path=complaints_db,
    )["category_id"]

    # 4) General (non-faculty) infrastructure complaint
    c_general_infra = db.record_classified_complaint(
        raw_text="Ceiling fan not working in Room 107.",
        clean_text="Ceiling fan not working in Room 107.",
        category_name="Broken Ceiling Fan - Room 107",
        issue_type="Broken Ceiling Fan",
        area="infrastructure",
        target_type="Classroom",
        entity_name="Room 107",
        room_number="Room 107",
        severity="Medium",
        requires_review=False,
        is_sensitive=False,
        db_path=complaints_db,
    )["category_id"]

    # 5) Sensitive complaint about Prof. Surabhi in area 'exam' (must still be HOD-only!)
    c_sensitive = db.record_classified_complaint(
        raw_text="Prof. Surabhi made biased and harassing remarks during viva.",
        clean_text="Prof. Surabhi made biased and harassing remarks during viva.",
        category_name="Prof. Surabhi - Harassment / Bias Allegation",
        issue_type="Harassment / Bias Allegation",
        area="exam",
        target_type="Faculty",
        entity_name="Prof. Surabhi",
        room_number="General",
        severity="Critical",
        requires_review=True,
        is_sensitive=True,
        db_path=complaints_db,
    )["category_id"]

    # 6) Awaiting-review non-sensitive complaint about Prof. Basva
    c_review = db.record_classified_complaint(
        raw_text="Something is off in class.",
        clean_text="Something is off in class.",
        category_name="Prof. Basva - Unclear Complaint - Needs Review",
        issue_type="Unclear Complaint - Needs Review",
        area="attendance",
        target_type="Faculty",
        entity_name="Prof. Basva",
        room_number="General",
        severity="Medium",
        requires_review=True,
        is_sensitive=False,
        db_path=complaints_db,
    )["category_id"]

    with TestClient(api.app) as client:
        yield client, {
            "surabhi_exam": c_surabhi_exam,
            "basva_other": c_basva_other,
            "erp": c_erp,
            "general_infra": c_general_infra,
            "sensitive": c_sensitive,
            "review": c_review,
        }


def _login(client: TestClient, username: str, password: str) -> dict:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def test_student_cannot_view_or_update_complaints(test_client, monkeypatch):
    client, ids = test_client

    # Mock classifier for student submission so test does not depend on network LLM
    monkeypatch.setattr(
        "classifier.llm_pass.extract_complaint_details",
        lambda *args, **kwargs: {
            "target_type": "Classroom",
            "entity_name": "Room 107",
            "room_number": "Room 107",
            "area": "infrastructure",
            "is_sensitive": False,
            "unsure": False,
            "issue_type": "Broken Window",
            "evidence": "window in Room 107 is cracked",
            "proposed_name": "Broken Window - Room 107",
            "proposed_description": "Window pane is cracked.",
            "severity": "Medium",
            "urgency_reason": "Safety issue.",
            "recommended_owner": "Maintenance",
        },
    )

    submit = client.post(
        "/api/complaints",
        json={"complaint_text": "The window in Room 107 is cracked."},
    )
    assert submit.status_code == 200
    assert submit.json()["submitted"] is True

    assert client.get("/api/complaints").status_code == 401
    assert client.get(f"/api/complaints/{ids['general_infra']}").status_code == 401
    assert client.patch(
        f"/api/complaints/{ids['general_infra']}/status",
        json={"status": "Resolved", "note": "Fixed"},
    ).status_code == 401
    assert client.get("/api/hod/review-queue").status_code == 401


def test_faculty_isolation_lists_counts_details_and_updates(test_client):
    client, ids = test_client
    _login(client, "surabhi", "fac_password_1234")

    # Surabhi sees her own + general, never Basva's, never sensitive, never review
    res = client.get("/api/complaints")
    assert res.status_code == 200
    visible_ids = {item["category_id"] for item in res.json()["items"]}
    assert visible_ids == {ids["surabhi_exam"], ids["general_infra"]}
    assert res.json()["counts"]["total"] == 2

    # Tab checks
    about_me = {i["category_id"] for i in client.get("/api/complaints?tab=about_me").json()["items"]}
    general = {i["category_id"] for i in client.get("/api/complaints?tab=general").json()["items"]}
    assert about_me == {ids["surabhi_exam"]}
    assert general == {ids["general_infra"]}

    text_search = client.get("/api/complaints?search=delayed%20quiz%20marks")
    assert {item["category_id"] for item in text_search.json()["items"]} == {ids["surabhi_exam"]}
    hidden_text_search = client.get("/api/complaints?search=derivations%20too%20fast")
    assert hidden_text_search.json()["items"] == []

    # Cannot view or update Basva's complaint
    assert client.get(f"/api/complaints/{ids['basva_other']}").status_code == 403
    assert client.patch(
        f"/api/complaints/{ids['basva_other']}/status",
        json={"status": "Resolved", "note": "Should fail"},
    ).status_code == 403

    # Cannot view or update sensitive complaint (even though it names Surabhi!)
    assert client.get(f"/api/complaints/{ids['sensitive']}").status_code == 403
    assert client.patch(
        f"/api/complaints/{ids['sensitive']}/status",
        json={"status": "Resolved", "note": "Should fail"},
    ).status_code == 403

    # Cannot view or update awaiting-review complaint
    assert client.get(f"/api/complaints/{ids['review']}").status_code == 403
    assert client.patch(
        f"/api/complaints/{ids['review']}/status",
        json={"status": "In Progress", "note": "Should fail"},
    ).status_code == 403

    # A faculty member updates one grievance; its category summary follows it.
    report_id = sqlite3.connect(db.resolve_db_path()).execute(
        "SELECT id FROM complaints WHERE category_id = ? ORDER BY id DESC LIMIT 1",
        (ids["surabhi_exam"],),
    ).fetchone()[0]
    upd = client.patch(
        f"/api/grievances/{report_id}/status",
        json={"status": "In Progress", "note": "Uploading quiz marks tonight"},
    )
    assert upd.status_code == 200
    assert upd.json()["grievance"]["status"] == "In Progress"
    assert upd.json()["grievance"]["category_status"] == "In Progress"

    detail = client.get(f"/api/complaints/{ids['surabhi_exam']}").json()
    history = detail["complaints"][0]["status_history"]
    assert len(history) == 1
    assert history[0]["changed_by"] == "surabhi"
    assert history[0]["note"] == "Uploading quiz marks tonight"
    assert history[0]["changed_at"]

    # Faculty cannot access HOD endpoints
    assert client.get("/api/hod/review-queue").status_code == 403
    assert client.get("/api/hod/users").status_code == 403


def test_faculty_cannot_access_hod_by_faculty_endpoints(test_client):
    client, _ids = test_client
    _login(client, "surabhi", "fac_password_1234")

    assert client.get("/api/hod/faculty").status_code == 403
    assert client.get("/api/hod/faculty/prof%20surabhi").status_code == 403


def test_hod_by_faculty_roster_counts_and_separates_complaints(test_client):
    client, ids = test_client
    auth.create_user(
        "custom_faculty",
        "custom_password_123",
        "faculty",
        roles=["erp"],
    )
    auth.update_user_access("kulkarni", roles=["exam"])
    _login(client, "hod_admin", "hod_password_1234")

    response = client.get("/api/hod/faculty")
    assert response.status_code == 200
    faculty = response.json()["faculty"]
    names = [entry["name"] for entry in faculty]
    assert set(data_clean.load_entities_config()["faculty"]).issubset(names)
    assert names.count("Prof. Surabhi") == 1
    assert "custom_faculty" in names

    by_name = {entry["name"]: entry for entry in faculty}
    assert by_name["Prof. Surabhi"]["counts"] == {
        "Open": 2,
        "In Progress": 0,
        "Resolved": 0,
    }
    assert by_name["Prof. Kulkarni"]["roles"] == ["exam", "erp"]
    assert by_name["Prof. Iyer"]["counts"] == {
        "Open": 0,
        "In Progress": 0,
        "Resolved": 0,
    }

    surabhi = client.get(f"/api/hod/faculty/{by_name['Prof. Surabhi']['id']}").json()
    assert {item["category_id"] for item in surabhi["about"]} == {
        ids["surabhi_exam"],
        ids["sensitive"],
    }
    sensitive = next(item for item in surabhi["about"] if item["category_id"] == ids["sensitive"])
    assert sensitive["is_sensitive"] is True
    assert sensitive["requires_review"] is True
    assert surabhi["handled_as_coordinator"] == []

    kulkarni = client.get(f"/api/hod/faculty/{by_name['Prof. Kulkarni']['id']}").json()
    assert kulkarni["about"] == []
    assert {item["category_id"] for item in kulkarni["handled_as_coordinator"]} == {
        ids["surabhi_exam"],
        ids["erp"],
        ids["sensitive"],
    }


def test_coordinator_sees_area_complaints_including_other_faculty_but_never_sensitive(test_client):
    client, ids = test_client
    _login(client, "kulkarni", "fac_password_1234")  # coordinator role: 'exam'

    res = client.get("/api/complaints")
    assert res.status_code == 200
    visible_ids = {item["category_id"] for item in res.json()["items"]}
    # Sees general_infra + Surabhi's exam complaint (as exam coordinator), NOT Basva's 'other' or sensitive/review
    assert visible_ids == {ids["surabhi_exam"], ids["general_infra"]}

    exam_tab = {i["category_id"] for i in client.get("/api/complaints?tab=role:exam").json()["items"]}
    assert exam_tab == {ids["surabhi_exam"]}

    # Coordinator can view and update an individual non-sensitive exam grievance
    assert client.get(f"/api/complaints/{ids['surabhi_exam']}").status_code == 200
    assert client.patch(
        f"/api/complaints/{ids['surabhi_exam']}/status",
        json={"status": "Resolved", "note": "Marks published"},
    ).status_code == 400
    with sqlite3.connect(db.resolve_db_path()) as connection:
        report_id = connection.execute(
            "SELECT id FROM complaints WHERE category_id = ?",
            (ids["surabhi_exam"],),
        ).fetchone()[0]
    upd = client.patch(
        f"/api/grievances/{report_id}/status",
        json={"status": "Resolved", "note": "Marks published"},
    )
    assert upd.status_code == 200
    assert upd.json()["grievance"]["status"] == "Resolved"
    assert upd.json()["grievance"]["category_status"] == "Resolved"

    # Coordinator still CANNOT see sensitive complaint even though its area is 'exam'
    assert client.get(f"/api/complaints/{ids['sensitive']}").status_code == 403
    assert client.patch(
        f"/api/complaints/{ids['sensitive']}/status",
        json={"status": "Resolved", "note": "Blocked"},
    ).status_code == 403

    # Coordinator CANNOT see Basva's complaint in area 'other'
    assert client.get(f"/api/complaints/{ids['basva_other']}").status_code == 403


def test_erp_coordinator_sees_erp_area_complaints(test_client):
    client, ids = test_client
    _login(client, "erp_coordinator", "fac_password_1234")

    visible_ids = {
        item["category_id"] for item in client.get("/api/complaints").json()["items"]
    }
    assert visible_ids == {ids["erp"], ids["general_infra"]}

    erp_tab = {
        item["category_id"]
        for item in client.get("/api/complaints?tab=role:erp").json()["items"]
    }
    assert erp_tab == {ids["erp"]}
    assert client.get(f"/api/complaints/{ids['erp']}").status_code == 200
    assert client.get(f"/api/complaints/{ids['basva_other']}").status_code == 403


def test_hod_sees_everything_resolves_review_and_assigns_roles(test_client):
    client, ids = test_client
    _login(client, "hod_admin", "hod_password_1234")

    metadata = client.get("/api/hod/users").json()
    assert metadata["available_roles"] == list(auth.COORDINATOR_ROLES)
    assert metadata["available_areas"] == list(db.VALID_AREAS)

    all_res = client.get("/api/complaints")
    assert all_res.status_code == 200
    assert {i["category_id"] for i in all_res.json()["items"]} == set(ids.values())

    review_res = client.get("/api/hod/review-queue")
    assert review_res.status_code == 200
    assert {i["category_id"] for i in review_res.json()["items"]} == {ids["sensitive"], ids["review"]}
    filtered_review = client.get("/api/hod/review-queue?area=exam&severity=Critical&search=harassing")
    assert {item["category_id"] for item in filtered_review.json()["items"]} == {ids["sensitive"]}

    # Sensitive complaint detail is accessible to HOD
    sens_detail = client.get(f"/api/complaints/{ids['sensitive']}")
    assert sens_detail.status_code == 200

    # Resolve a review item into the new area and assign its coordinator role
    resolved = client.post(
        f"/api/hod/review-queue/{ids['review']}",
        json={
            "category_name": "Prof. Basva - ERP Access Issue",
            "issue_type": "ERP Access Issue",
            "area": "erp",
            "target_type": "Faculty",
            "entity_name": "Prof. Basva",
            "room_number": "General",
            "keep_sensitive": False,
        },
    )
    assert resolved.status_code == 200
    assert resolved.json()["category"]["requires_review"] is False

    role_upd = client.patch("/api/hod/users/surabhi", json={"roles": ["erp"]})
    assert role_upd.status_code == 200
    assert role_upd.json()["user"]["roles"] == ["erp"]

    # Now surabhi sees the approved ERP item via her coordinator role
    client.post("/api/auth/logout")
    _login(client, "surabhi", "fac_password_1234")
    erp_tab = {i["category_id"] for i in client.get("/api/complaints?tab=role:erp").json()["items"]}
    assert ids["review"] in erp_tab


@pytest.mark.parametrize(
    ("text", "expected_area"),
    [
        ("ERP login is not working", "erp"),
        ("My attendance is not updated in ERP", "attendance"),
        ("IA marks are not announced", "exam"),
        ("Exam timetable clashes", "exam"),
        ("The student portal page is not loading", "erp"),
        ("The campus Wi-Fi login keeps failing", "infrastructure"),
        ("The cleanliness of Room 107 is poor", "infrastructure"),
        ("The sports club workshop is delayed", "activities"),
        ("Prof. Surabhi teaches too fast", "other"),
    ],
)
def test_area_inference_uses_coordinator_taxonomy(text, expected_area):
    assert db.infer_area_from_text(text) == expected_area


def test_classifier_review_fallback_uses_area_inference():
    decision = llm_pass._needs_review_decision(
        None,
        "My attendance is not updated in ERP",
        "General",
        "General",
        "General",
    )
    assert decision["requires_review"] is True
    assert decision["area"] == "attendance"


def test_password_reset_hashes_new_password_and_revokes_sessions(test_client):
    client, _ids = test_client
    _login(client, "surabhi", "fac_password_1234")
    session_token = client.cookies.get(api.SESSION_COOKIE_NAME)
    assert session_token
    assert auth.restore_session(session_token)["username"] == "surabhi"

    auth.reset_user_password("surabhi", "replacement_password_123")

    assert auth.verify_user("surabhi", "replacement_password_123")["username"] == "surabhi"
    assert auth.verify_user("surabhi", "fac_password_1234") is None
    assert auth.restore_session(session_token) is None


def test_initialize_migrates_legacy_area_and_role_constraints(tmp_path):
    complaints_path = str(tmp_path / "legacy_complaints.sqlite")
    connection = sqlite3.connect(complaints_path)
    connection.executescript("""
        CREATE TABLE categories (
            category_id TEXT PRIMARY KEY,
            category_name TEXT NOT NULL,
            issue_type TEXT NOT NULL,
            area TEXT NOT NULL DEFAULT 'other'
                CHECK (area IN ('attendance', 'infrastructure', 'activities', 'exam', 'other')),
            target_type TEXT NOT NULL DEFAULT 'General',
            entity_name TEXT NOT NULL DEFAULT 'General',
            room_number TEXT NOT NULL DEFAULT 'General'
        );
        CREATE TABLE complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id TEXT NOT NULL REFERENCES categories(category_id) ON DELETE CASCADE,
            raw_text TEXT NOT NULL,
            area TEXT NOT NULL DEFAULT 'other'
                CHECK (area IN ('attendance', 'infrastructure', 'activities', 'exam', 'other'))
        );
        INSERT INTO categories
            (category_id, category_name, issue_type, area, target_type, entity_name, room_number)
        VALUES ('C-old', 'Old complaint', 'Old issue', 'other', 'General', 'General', 'General');
        INSERT INTO complaints (category_id, raw_text, area)
        VALUES ('C-old', 'Old complaint text', 'other');
    """)
    connection.commit()
    connection.close()

    db.initialize(complaints_path)
    connection = sqlite3.connect(complaints_path)
    connection.execute("""
        INSERT INTO categories
            (category_id, category_name, issue_type, area, target_type, entity_name, room_number)
        VALUES ('C-erp', 'ERP complaint', 'Portal login', 'erp', 'General', 'General', 'General')
    """)
    connection.execute(
        "INSERT INTO complaints (category_id, raw_text, area) VALUES ('C-erp', 'ERP login failed', 'erp')"
    )
    assert connection.execute(
        "SELECT area FROM categories WHERE category_id = 'C-old'"
    ).fetchone()[0] == "other"
    assert connection.execute(
        "SELECT area FROM complaints WHERE category_id = 'C-old'"
    ).fetchone()[0] == "other"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.commit()
    connection.close()

    auth_path = str(tmp_path / "legacy_auth.sqlite")
    connection = sqlite3.connect(auth_path)
    connection.executescript("""
        CREATE TABLE users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            password_salt BLOB NOT NULL,
            password_hash BLOB NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('hod', 'faculty')),
            entity_scope TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE user_roles (
            username TEXT NOT NULL COLLATE NOCASE,
            role_area TEXT NOT NULL
                CHECK (role_area IN ('attendance', 'infrastructure', 'activities', 'exam')),
            PRIMARY KEY (username, role_area),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        );
        INSERT INTO users (username, password_salt, password_hash, role)
        VALUES ('legacy_faculty', X'01', X'02', 'faculty');
        INSERT INTO user_roles (username, role_area) VALUES ('legacy_faculty', 'exam');
    """)
    connection.commit()
    connection.close()

    auth.initialize(auth_path)
    auth.create_user(
        "erp_faculty",
        "temporary_test_password",
        "faculty",
        roles=["erp"],
        db_path=auth_path,
    )
    with auth._connect(auth_path) as migrated:
        roles = {
            row["username"]: row["role_area"]
            for row in migrated.execute("SELECT username, role_area FROM user_roles")
        }
    assert roles == {"legacy_faculty": "exam", "erp_faculty": "erp"}
