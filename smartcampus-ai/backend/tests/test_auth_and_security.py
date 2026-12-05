"""Security, Authentication, RBAC, and XSS Escaping Tests for SmartCampus AI."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.ai_triage_service import AITriageService  # noqa: E402
from app.services.email_templates import (  # noqa: E402
    complaint_assigned_email,
    complaint_submitted_email,
    escalation_email,
    feedback_request_email,
    information_request_email,
    resolution_submitted_email,
    staff_response_email,
    status_update_email,
)


engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_unauthenticated_complaints_and_email_blocked(client):
    assert client.get("/api/v1/complaints").status_code == 401
    assert client.post("/api/v1/complaints", json={}).status_code == 401
    assert client.get("/api/email/logs").status_code == 401
    assert client.post("/api/email/test", json={"to_email": "x@y.com", "event_type": "complaint_submitted"}).status_code == 401


def test_register_login_and_rbac_flow(client):
    # Register student
    r_stu = client.post(
        "/api/v1/auth/register",
        json={"name": "Student One", "email": "s1@uni.edu", "password": "Password123!", "role": "student"},
    )
    assert r_stu.status_code == 201
    stu_token = r_stu.json()["access_token"]

    # Register staff
    r_staff = client.post(
        "/api/v1/auth/register",
        json={"name": "Staff One", "email": "staff1@uni.edu", "password": "Password123!", "role": "staff"},
    )
    assert r_staff.status_code == 201
    staff_token = r_staff.json()["access_token"]

    # Student creates complaint
    c_res = client.post(
        "/api/v1/complaints",
        headers={"Authorization": f"Bearer {stu_token}"},
        json={
            "title": "Broken fan in Hostel Block A",
            "description": "Ceiling fan in room 204 stopped working since yesterday night.",
            "building": "Hostel Block A",
            "room": "204",
            "student_name": "Student One",
            "student_id": "STU-001",
            "student_email": "s1@uni.edu",
        },
    )
    assert c_res.status_code == 201
    cmp_id = c_res.json()["id"]

    # Student CANNOT update status (403 Forbidden)
    forbidden = client.patch(
        f"/api/v1/complaints/{cmp_id}/status",
        headers={"Authorization": f"Bearer {stu_token}"},
        json={"status": "Resolved", "note": "Self-resolving", "updated_by_name": "Hacker", "updated_by_role": "admin"},
    )
    assert forbidden.status_code == 403

    # Staff CAN update status
    ok = client.patch(
        f"/api/v1/complaints/{cmp_id}/status",
        headers={"Authorization": f"Bearer {staff_token}"},
        json={"status": "In Progress", "note": "Electrician dispatched", "updated_by_name": "Staff One", "updated_by_role": "staff"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "In Progress"


def test_word_boundary_triage_avoids_substring_false_positives():
    res = AITriageService.analyze("Photo submission issue", "Cannot upload my profile photo on portal.")
    assert res["category"] != "Electrical"


def test_all_email_templates_escape_xss_payloads():
    xss = "<script>alert(1)</script>"
    templates = [
        complaint_submitted_email(xss, "CMP-1", xss, xss, "Submitted", "High", "2026-12-05"),
        complaint_assigned_email(xss, "CMP-1", xss, xss, "High", xss, xss, True),
        status_update_email(xss, "CMP-1", xss, "Submitted", "Resolved", xss),
        staff_response_email(xss, "CMP-1", xss, xss, xss),
        information_request_email(xss, "CMP-1", xss, xss, xss),
        escalation_email(xss, "CMP-1", xss, xss, "Critical", xss, xss),
        resolution_submitted_email(xss, "CMP-1", xss, xss, "2026-12-05"),
        feedback_request_email(xss, "CMP-1", xss, xss),
    ]
    for content in templates:
        assert "<script>" not in content.html_body
        assert "&lt;script&gt;" in content.html_body


def test_login_invalid_password_and_me_endpoint(client):
    reg = client.post(
        "/api/v1/auth/register",
        json={"name": "Me User", "email": "me@uni.edu", "password": "ValidPassword1!", "role": "student"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]

    me_ok = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_ok.status_code == 200
    assert me_ok.json()["email"] == "me@uni.edu"

    bad_login = client.post("/api/v1/auth/login", json={"email": "me@uni.edu", "password": "wrong"})
    assert bad_login.status_code == 401


def test_health_endpoints(client):
    h1 = client.get("/api/health")
    assert h1.status_code == 200
    assert h1.json()["status"] == "healthy"
    h2 = client.get("/api/email-health")
    assert h2.status_code == 200
    assert h2.json()["email_enabled"] is False
    assert client.get("/openapi.json").status_code == 200
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "SmartCampus" in root_res.text
    js_res = client.get("/design-arena-ui/js/voice-agent-service.js")
    assert js_res.status_code == 200
