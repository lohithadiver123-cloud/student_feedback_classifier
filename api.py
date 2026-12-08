"""
api.py
FastAPI backend for the Student Complaint & Grievance System.
Enforces all role-based access rules server-side using SQLite.

Run:
  python -m uvicorn api:app --reload --port 8000
"""

from contextlib import asynccontextmanager
import os
import re
import tempfile
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

import auth
import classifier
import data_clean
import db
import student_auth

SESSION_COOKIE_NAME = "staff_session"
STUDENT_SESSION_COOKIE_NAME = "student_session"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    auth.initialize()
    student_auth.initialize()
    if os.getenv("SKIP_STARTUP_MIGRATION") != "1":
        db.migrate_json_registry()
    else:
        db.initialize()
    yield


app = FastAPI(title="AIML Department Grievance API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =====================================================================
# Request Schemas
# =====================================================================

class StudentComplaintRequest(BaseModel):
    complaint_text: str = Field(..., min_length=1, max_length=2000)
    roll_number: Optional[str] = Field(default=None, max_length=24)


class StudentRegisterRequest(BaseModel):
    usn: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("usn")
    @classmethod
    def validate_usn(cls, value: str) -> str:
        return student_auth.normalize_usn(value)


class StudentLoginRequest(BaseModel):
    usn: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=1, max_length=128)


def get_current_student(request: Request) -> dict:
    token = request.cookies.get(STUDENT_SESSION_COOKIE_NAME, "").strip()
    profile = student_auth.restore_session(token)
    if not profile:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Student sign-in required.")
    return profile


class HODCsvImportRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1, max_length=2_000_000)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class StatusUpdateRequest(BaseModel):
    status: str
    note: str = Field(default="", max_length=500)


class GrievanceStatusUpdateRequest(BaseModel):
    status: str
    note: str = Field(default="", max_length=500)
    outcome: str = Field(default="", max_length=1000)


class ResolveReviewRequest(BaseModel):
    category_name: str = Field(..., min_length=1, max_length=200)
    issue_type: str = Field(..., min_length=1, max_length=120)
    area: str
    target_type: str
    entity_name: str = Field(..., min_length=1, max_length=120)
    room_number: str = Field(default="General", max_length=60)
    keep_sensitive: bool = False

    @field_validator("area")
    @classmethod
    def validate_area(cls, value: str) -> str:
        area = value.strip().casefold()
        if area not in db.VALID_AREAS:
            raise ValueError(f"Area must be one of: {', '.join(db.VALID_AREAS)}.")
        return area


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=12, max_length=128)
    role: str = "faculty"
    entities: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)


class UpdateUserAccessRequest(BaseModel):
    entities: Optional[list[str]] = None
    roles: Optional[list[str]] = None
    enabled: Optional[bool] = None


# =====================================================================
# Auth Dependencies
# =====================================================================

def _extract_session_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(SESSION_COOKIE_NAME, "").strip()


def get_current_user(request: Request) -> dict:
    token = _extract_session_token(request)
    profile = auth.restore_session(token)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return profile


def require_hod(user: dict = Depends(get_current_user)) -> dict:
    if str(user.get("role") or "").casefold() != "hod":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="HOD access required.",
        )
    return user


# =====================================================================
# Health & Public Student Submission
# =====================================================================

@app.get("/api/health")
def health():
    return {"ok": True}


def _classify_student_submission(job_id: str, complaint_text: str, usn: str):
    try:
        result = classifier.classify_and_store_text(
            complaint_text,
            student_id=usn,
            source_file="web_student",
        )
        db.finish_student_submission_job(job_id, result)
    except Exception as exc:
        print(f"[Student Submission] Classification job failed ({type(exc).__name__}).")
        db.fail_student_submission_job(job_id)


@app.post("/api/complaints")
def submit_student_complaint(
    payload: StudentComplaintRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    text = payload.complaint_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Enter a complaint description before submitting.")

    student_token = request.cookies.get(STUDENT_SESSION_COOKIE_NAME, "").strip()
    student = student_auth.restore_session(student_token) if student_token else None
    if student_token and not student:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your student session expired. Sign in again before submitting.")
    roll = student["usn"] if student else ((payload.roll_number or "").strip() or None)
    if student:
        job_id = db.create_student_submission_job(student["usn"], text)
        background_tasks.add_task(_classify_student_submission, job_id, text, student["usn"])
        return {
            "submitted": True,
            "queued": True,
            "job_id": job_id,
            "message": "Your complaint was received. Classification is starting; check My complaints for its status.",
        }
    if roll and not re.fullmatch(r"[A-Za-z0-9-]{5,20}", roll):
        raise HTTPException(
            status_code=400,
            detail="Roll number must be 5-20 letters, numbers, or hyphens.",
        )

    result = classifier.classify_and_store_text(
        text,
        student_id=roll,
        source_file="web_student",
    )
    if result.get("skipped"):
        return {
            "submitted": False,
            "skipped": True,
            "reason": result.get("reason"),
            "message": "Your message did not look like an actionable complaint, so it was not recorded.",
        }

    return {
        "submitted": True,
        "skipped": False,
        "count": result.get("count", 1),
        "message": "Your complaint has been received and recorded for department review.",
    }


@app.post("/api/student/auth/register")
def register_student(payload: StudentRegisterRequest, response: Response):
    try:
        profile = student_auth.create_account(payload.usn, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    token = student_auth.create_session(profile["usn"])
    response.set_cookie(
        key=STUDENT_SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=student_auth.SESSION_TTL_SECONDS,
        secure=os.getenv("COOKIE_SECURE", "0").casefold() in {"1", "true", "yes"},
    )
    return {"student": profile}


@app.post("/api/student/auth/login")
def login_student(payload: StudentLoginRequest, response: Response):
    profile = student_auth.verify_account(payload.usn, payload.password)
    if not profile:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid USN or password.")
    token = student_auth.create_session(profile["usn"])
    response.set_cookie(
        key=STUDENT_SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=student_auth.SESSION_TTL_SECONDS,
        secure=os.getenv("COOKIE_SECURE", "0").casefold() in {"1", "true", "yes"},
    )
    return {"student": profile}


@app.get("/api/student/auth/me")
def student_me(student: dict = Depends(get_current_student)):
    return {"student": student}


@app.post("/api/student/auth/logout")
def logout_student(request: Request, response: Response):
    token = request.cookies.get(STUDENT_SESSION_COOKIE_NAME, "").strip()
    student_auth.revoke_session(token)
    response.delete_cookie(STUDENT_SESSION_COOKIE_NAME, samesite="lax")
    return {"ok": True}


@app.get("/api/student/complaints")
def list_student_complaints(student: dict = Depends(get_current_student)):
    return {
        "items": db.list_student_complaints(student["usn"], student["registered_at"]),
        "pending": db.list_student_submission_jobs(student["usn"], student["registered_at"]),
    }


# =====================================================================
# Authentication Endpoints
# =====================================================================

@app.post("/api/auth/login")
def login(payload: LoginRequest, response: Response):
    profile = auth.verify_user(payload.username, payload.password)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = auth.create_session(profile["username"])
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=auth.SESSION_TTL_SECONDS,
    )
    return {"user": profile, "token": token}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = _extract_session_token(request)
    if token:
        auth.revoke_session(token)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    return {"user": user}


# =====================================================================
# Role-Enforced Complaint Endpoints
# =====================================================================

@app.get("/api/complaints")
def list_complaints(
    tab: Optional[str] = None,
    area: Optional[str] = None,
    status_filter: Optional[str] = None,
    severity: Optional[str] = None,
    search: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    items = db.list_categories_for_user(
        user,
        tab=tab,
        area=area,
        status=status_filter,
        severity=severity,
        search=search,
    )
    counts = db.get_status_counts_for_user(user, tab=tab)
    return {"items": items, "counts": counts}


@app.get("/api/complaints/{category_id}")
def get_complaint_detail(category_id: str, user: dict = Depends(get_current_user)):
    try:
        detail = db.get_category_detail_for_user(user, category_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Complaint category not found.")
    return detail


@app.patch("/api/complaints/{category_id}/status")
def update_complaint_status(
    category_id: str,
    payload: StatusUpdateRequest,
    user: dict = Depends(get_current_user),
):
    try:
        updated = db.update_category_status_for_user(
            user,
            category_id,
            payload.status,
            note=payload.note,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Complaint category not found.")
    return {"category": updated}


@app.patch("/api/grievances/{complaint_id}/status")
def update_grievance_status(
    complaint_id: int,
    payload: GrievanceStatusUpdateRequest,
    user: dict = Depends(get_current_user),
):
    try:
        updated = db.update_grievance_status_for_user(
            user,
            complaint_id,
            payload.status,
            note=payload.note,
            outcome=payload.outcome,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grievance not found.")
    return {"grievance": updated}


# =====================================================================
# HOD-Only Review Queue & Role Management
# =====================================================================

@app.get("/api/hod/review-queue")
def get_review_queue(
    area: Optional[str] = None,
    severity: Optional[str] = None,
    search: Optional[str] = None,
    user: dict = Depends(require_hod),
):
    items = db.list_categories_for_user(
        user,
        area=area,
        severity=severity,
        search=search,
        review_only=True,
    )
    return {"items": items}


@app.get("/api/hod/daily-reports")
def get_hod_daily_reports(
    days: int = Query(default=14, ge=7, le=60),
    _user: dict = Depends(require_hod),
):
    return {"items": db.get_daily_complaint_counts(days=days)}


@app.post("/api/hod/import-csv")
def import_complaints_csv(
    payload: HODCsvImportRequest,
    user: dict = Depends(require_hod),
):
    filename = os.path.basename(payload.filename).strip()
    if not filename.casefold().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a .csv file.")
    if len(payload.content.encode("utf-8")) > 2_000_000:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="CSV files must be 2 MB or smaller.")

    try:
        with tempfile.TemporaryDirectory(prefix="grievance_import_") as temp_dir:
            csv_path = os.path.join(temp_dir, "upload.csv")
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as csv_file:
                csv_file.write(payload.content)
            records, noise_records = data_clean.load_complaints_with_noise(csv_path)
            for record in records:
                record["is_demo"] = False
            if not records and not noise_records:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The CSV has no usable rows.")
            results = classifier.classify_and_store_batch(
                records,
                source_file=filename,
                batch_size=5,
            ) if records else []
            return {
                "filename": filename,
                "processed_complaints": len(results),
                "review_count": sum(bool(item.get("requires_review")) for item in results),
                "sensitive_count": sum(bool(item.get("is_sensitive")) for item in results),
                "skipped_rows": len(noise_records),
            }
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="CSV import failed. Check the file format and try again.") from exc


@app.get("/api/hod/faculty")
def list_hod_faculty(_user: dict = Depends(require_hod)):
    return {"faculty": db.list_hod_faculty()}


@app.get("/api/hod/faculty/{faculty_id}")
def get_hod_faculty_detail(
    faculty_id: str,
    search: Optional[str] = None,
    _user: dict = Depends(require_hod),
):
    detail = db.get_hod_faculty_detail(faculty_id, search=search)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty member not found.")
    return detail


@app.post("/api/hod/review-queue/{category_id}")
def resolve_review_item(
    category_id: str,
    payload: ResolveReviewRequest,
    user: dict = Depends(require_hod),
):
    try:
        updated = db.resolve_review_item_for_hod(
            user,
            category_id=category_id,
            category_name=payload.category_name,
            issue_type=payload.issue_type,
            area=payload.area,
            target_type=payload.target_type,
            entity_name=payload.entity_name,
            room_number=payload.room_number,
            keep_sensitive=payload.keep_sensitive,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review item not found.")
    return {"category": updated}


@app.get("/api/hod/users")
def list_staff_users(_user: dict = Depends(require_hod)):
    cfg = data_clean.load_entities_config()
    available_entities = sorted(
        list(cfg.get("faculty", {}).keys())
        + list(cfg.get("labs", {}).keys())
        + list(cfg.get("special_venues", {}).keys())
    )
    return {
        "users": auth.list_users(),
        "available_entities": available_entities,
        "available_roles": list(auth.COORDINATOR_ROLES),
        "available_areas": list(db.VALID_AREAS),
    }


@app.post("/api/hod/users")
def create_staff_user(payload: CreateUserRequest, _user: dict = Depends(require_hod)):
    try:
        auth.create_user(
            payload.username,
            payload.password,
            payload.role,
            entities=payload.entities,
            roles=payload.roles,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not create user: {exc}") from exc

    created = next((u for u in auth.list_users() if u["username"].casefold() == payload.username.strip().casefold()), None)
    return {"user": created}


@app.patch("/api/hod/users/{username}")
def update_staff_user(
    username: str,
    payload: UpdateUserAccessRequest,
    _user: dict = Depends(require_hod),
):
    try:
        updated = auth.update_user_access(
            username,
            entities=payload.entities,
            roles=payload.roles,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"user": updated}
