import sqlite3

import pytest
from fastapi import BackgroundTasks
from starlette.requests import Request

import api
import auth
import db
import student_auth



@pytest.fixture
def grievance_env(tmp_path, monkeypatch):
    complaints_db = str(tmp_path / "complaints.sqlite")
    auth_db = str(tmp_path / "staff.sqlite")
    student_db = str(tmp_path / "students.sqlite")
    monkeypatch.setenv("COMPLAINTS_DB_PATH", complaints_db)
    monkeypatch.setenv("AUTH_DB_PATH", auth_db)
    monkeypatch.setenv("STUDENT_AUTH_DB_PATH", student_db)
    monkeypatch.setenv("SKIP_STARTUP_MIGRATION", "1")
    db.initialize(complaints_db)
    auth.initialize(auth_db)
    auth.create_user("hod_test", "test_password_123", "hod", db_path=auth_db)
    student_auth.initialize()
    return complaints_db


def test_three_students_keep_individual_grievance_statuses(grievance_env):
    students = ["1AY24AI061", "1AY24AI062", "1AY24AI063"]
    student_profiles = {usn: student_auth.create_account(usn, "student_password_123") for usn in students}

    first = db.record_classified_complaint(
        raw_text="The ceiling fan is broken in Room 101.",
        clean_text="The ceiling fan is broken in Room 101.",
        category_name="Broken Ceiling Fan - Room 101",
        issue_type="Broken Ceiling Fan",
        area="infrastructure",
        target_type="Classroom",
        entity_name="Room 101",
        room_number="Room 101",
        student_id=students[0],
        db_path=grievance_env,
    )
    category_id = first["category_id"]
    for usn in students[1:]:
        db.record_classified_complaint(
            raw_text="The ceiling fan is broken in Room 101.",
            clean_text="The ceiling fan is broken in Room 101.",
            matched_category_id=category_id,
            category_name="Broken Ceiling Fan - Room 101",
            issue_type="Broken Ceiling Fan",
            area="infrastructure",
            target_type="Classroom",
            entity_name="Room 101",
            room_number="Room 101",
            student_id=usn,
            db_path=grievance_env,
        )

    with sqlite3.connect(grievance_env) as connection:
        rows = connection.execute(
            "SELECT id, category_id, grievance_status FROM complaints ORDER BY id"
        ).fetchall()
        category = connection.execute(
            "SELECT complaint_count FROM categories WHERE category_id = ?", (category_id,)
        ).fetchone()
    assert len(rows) == 3
    assert {row[1] for row in rows} == {category_id}
    assert [row[2] for row in rows] == ["Open", "Open", "Open"]
    assert category[0] == 3

    hod = {"username": "hod_test", "role": "hod", "roles": []}
    api.update_grievance_status(
        rows[1][0],
        api.GrievanceStatusUpdateRequest(status="In Progress", note="Repair requested"),
        hod,
    )
    update = api.update_grievance_status(
        rows[0][0],
        api.GrievanceStatusUpdateRequest(status="Resolved", note="Fan replaced", outcome="Room 101 fan replaced and tested."),
        hod,
    )
    assert update["grievance"]["status"] == "Resolved"

    detail = api.get_complaint_detail(category_id, hod)
    assert len(detail["complaints"]) == 3
    assert {item["category_id"] for item in detail["complaints"]} == {category_id}
    status_by_id = {item["id"]: item["status"] for item in detail["complaints"]}
    assert status_by_id == {rows[0][0]: "Resolved", rows[1][0]: "In Progress", rows[2][0]: "Open"}
    assert detail["category"]["complaint_count"] == 3
    assert detail["category"]["status"] == "In Progress"
    assert detail["category"]["status_counts"] == {"Open": 1, "In Progress": 1, "Resolved": 1}
    assert db.get_status_counts_for_user(hod, db_path=grievance_env) == {
        "Open": 1, "In Progress": 1, "Resolved": 1, "total": 3, "total_complaints": 3, "total_categories": 1,
    }
    assert [item["category_id"] for item in db.list_categories_for_user(hod, status="Open", db_path=grievance_env)] == [category_id]
    faculty_detail = api.get_complaint_detail(
        category_id,
        {"username": "faculty_test", "role": "faculty", "roles": [], "entities": []},
    )
    assert {item["status"] for item in faculty_detail["complaints"]} == {"Open", "In Progress", "Resolved"}
    resolved_report = next(item for item in detail["complaints"] if item["id"] == rows[0][0])
    assert resolved_report["outcome"] == "Room 101 fan replaced and tested."
    assert resolved_report["status_history"][0]["note"] == "Fan replaced"

    for index, usn in enumerate(students):
        own_reports = db.list_student_complaints(usn, student_profiles[usn]["registered_at"], grievance_env)
        assert len(own_reports) == 1
        assert own_reports[0]["status"] == ["Resolved", "In Progress", "Open"][index]
        assert own_reports[0]["category_id"] == category_id


def test_existing_category_status_is_preserved_for_old_reports(grievance_env):
    category = db.record_classified_complaint(
        raw_text="Old imported report",
        clean_text="Old imported report",
        category_name="Old report",
        issue_type="Old report",
        area="other",
        db_path=grievance_env,
    )
    with sqlite3.connect(grievance_env) as connection:
        connection.execute("UPDATE categories SET status = 'Resolved' WHERE category_id = ?", (category["category_id"],))
        connection.execute("ALTER TABLE complaints DROP COLUMN grievance_status")
        connection.execute("ALTER TABLE complaints DROP COLUMN outcome")

    db.initialize(grievance_env)
    with sqlite3.connect(grievance_env) as connection:
        status = connection.execute("SELECT grievance_status FROM complaints").fetchone()[0]
    assert status == "Resolved"


def test_anonymous_submission_still_records_an_individual_report(grievance_env, monkeypatch):
    def save_anonymous(text, student_id=None, source_file=""):
        return db.record_classified_complaint(
            raw_text=text,
            clean_text=text,
            student_id=student_id,
            source_file=source_file,
            category_name="Anonymous report",
            issue_type="Anonymous report",
            area="other",
            db_path=grievance_env,
        )

    monkeypatch.setattr(api.classifier, "classify_and_store_text", save_anonymous)
    request = Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/complaints",
        "raw_path": b"/api/complaints",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 1234),
    })
    result = api.submit_student_complaint(
        api.StudentComplaintRequest(complaint_text="The classroom fan is broken."),
        request,
        BackgroundTasks(),
    )
    assert result["submitted"] is True
    with sqlite3.connect(grievance_env) as connection:
        stored = connection.execute("SELECT grievance_status, student_hash FROM complaints").fetchone()
    assert stored == ("Open", None)
