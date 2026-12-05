"""
Tests for production database configuration, fail-closed validation,
and cross-session persistence.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.database import SessionLocal, check_database_connection
from app.main import app
from app.models.complaint import ComplaintModel
from app.models.user import UserModel


def test_production_rejects_missing_database_url(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-32-chars-minimum")
    monkeypatch.setenv("SECRET_KEY", "test-app-secret-key-32-chars-minimum")

    cfg = Settings(_env_file=None)
    assert cfg.is_production is True
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        _ = cfg.effective_database_url


def test_production_rejects_sqlite_fallback(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", "sqlite:////tmp/smartcampus.db")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-32-chars-minimum")
    monkeypatch.setenv("SECRET_KEY", "test-app-secret-key-32-chars-minimum")

    cfg = Settings(_env_file=None)
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        cfg.validate_production_config()


def test_production_requires_jwt_and_secret_keys(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/postgres")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)

    cfg = Settings(_env_file=None)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        cfg.validate_production_config()


def test_postgres_scheme_normalization(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example.com:5432/postgres?sslmode=require")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-jwt-secret-value-1234567890")
    monkeypatch.setenv("SECRET_KEY", "prod-app-secret-value-1234567890")

    cfg = Settings(_env_file=None)
    assert cfg.effective_database_url.startswith("postgresql://")
    assert cfg.is_postgres is True
    cfg.validate_production_config()


def test_database_connectivity_and_health_endpoint():
    assert check_database_connection() is True
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["database"] == "connected"
        assert "postgres://" not in str(body)
        assert "password" not in str(body).lower()


def test_auth_and_complaint_persist_across_independent_sessions():
    unique_email = "persist.test@smartcampus.edu"

    # Clean up any leftover test record from prior runs
    db_cleanup = SessionLocal()
    try:
        db_cleanup.query(ComplaintModel).filter(ComplaintModel.student_email == unique_email).delete()
        db_cleanup.query(UserModel).filter(UserModel.email == unique_email).delete()
        db_cleanup.commit()
    finally:
        db_cleanup.close()

    with TestClient(app) as client:
        reg_resp = client.post(
            "/api/v1/auth/register",
            json={
                "name": "Persistence Tester",
                "email": unique_email,
                "password": "StrongPassword123!",
                "role": "student",
                "department": "Computer Science",
                "student_id": "22CS999",
            },
        )
        assert reg_resp.status_code in (200, 201), reg_resp.text
        token = reg_resp.json()["access_token"]

        create_resp = client.post(
            "/api/v1/complaints",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "title": "Lab projector HDMI port broken",
                "description": "Projector in CSE Lab 3 has no HDMI signal since morning.",
                "building": "Academic Block A",
                "room": "Lab 3",
                "student_name": "Persistence Tester",
                "student_id": "22CS999",
                "student_email": unique_email,
            },
        )
        assert create_resp.status_code in (200, 201), create_resp.text
        complaint_id = create_resp.json()["id"]

    # Verify in a completely independent SessionLocal instance
    db_verify = SessionLocal()
    try:
        saved_user = db_verify.query(UserModel).filter(UserModel.email == unique_email).first()
        saved_complaint = db_verify.query(ComplaintModel).filter(ComplaintModel.id == complaint_id).first()
        assert saved_user is not None
        assert saved_complaint is not None
        assert saved_complaint.title == "Lab projector HDMI port broken"
        assert len(saved_complaint.timeline) >= 1
    finally:
        db_verify.query(ComplaintModel).filter(ComplaintModel.id == complaint_id).delete()
        db_verify.query(UserModel).filter(UserModel.email == unique_email).delete()
        db_verify.commit()
        db_verify.close()
