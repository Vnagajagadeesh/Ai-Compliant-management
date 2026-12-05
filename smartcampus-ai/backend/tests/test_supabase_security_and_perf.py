"""
Tests for Supabase Auth interoperability, token revocation on logout,
role escalation prevention, cross-user isolation, pagination, and frontend guards.
"""

import base64
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.database import SessionLocal
from app.main import app
from app.models.complaint import ComplaintModel
from app.models.user import RevokedTokenModel, UserModel


def _make_hs256_jwt(payload: dict, secret: str) -> str:
    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    h = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    b = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode("utf-8"), f"{h}.{b}".encode("ascii"), hashlib.sha256).digest()
    return f"{h}.{b}.{_b64(sig)}"


def _cleanup_emails(*emails: str) -> None:
    db = SessionLocal()
    try:
        db.query(ComplaintModel).filter(ComplaintModel.student_email.in_(emails)).delete(synchronize_session=False)
        users = db.query(UserModel).filter(UserModel.email.in_(emails)).all()
        user_ids = [u.id for u in users]
        if user_ids:
            db.query(RevokedTokenModel).filter(RevokedTokenModel.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(UserModel).filter(UserModel.email.in_(emails)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_logout_revokes_token_on_server():
    email = "logout.sec@smartcampus.edu"
    _cleanup_emails(email)
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"name": "Logout User", "email": email, "password": "Password123!", "role": "student"},
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]

            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
            out = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
            assert out.status_code == 200
            assert out.json()["status"] == "signed_out"

            # Reusing revoked token must fail with 401
            me_after = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me_after.status_code == 401
            assert client.get("/api/v1/complaints", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    finally:
        _cleanup_emails(email)


def test_admin_self_registration_blocked():
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/auth/register",
            json={"name": "Attacker", "email": "admin.escalate@smartcampus.edu", "password": "Password123!", "role": "admin"},
        )
        assert res.status_code == 422


def test_supabase_jwt_ignores_user_metadata_role(monkeypatch):
    sb_secret = "super-secret-supabase-jwt-signing-key-for-tests"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", sb_secret)
    get_settings.cache_clear()
    email = "sb.spoof@smartcampus.edu"
    _cleanup_emails(email)
    try:
        now = int(time.time())
        token = _make_hs256_jwt(
            {
                "sub": "00000000-0000-0000-0000-000000000099",
                "email": email,
                "user_metadata": {"role": "admin"},
                "app_metadata": {"role": "student"},
                "iat": now,
                "exp": now + 3600,
            },
            sb_secret,
        )
        with TestClient(app) as client:
            me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 200, me.text
            assert me.json()["role"] == "student"
    finally:
        _cleanup_emails(email)
        get_settings.cache_clear()


def test_cross_user_isolation_and_pagination():
    e1 = "student.a.sec@smartcampus.edu"
    e2 = "student.b.sec@smartcampus.edu"
    _cleanup_emails(e1, e2)
    try:
        with TestClient(app) as client:
            t1 = client.post(
                "/api/v1/auth/register",
                json={"name": "Student A", "email": e1, "password": "Password123!", "role": "student"},
            ).json()["access_token"]
            t2 = client.post(
                "/api/v1/auth/register",
                json={"name": "Student B", "email": e2, "password": "Password123!", "role": "student"},
            ).json()["access_token"]

            c1 = client.post(
                "/api/v1/complaints",
                headers={"Authorization": f"Bearer {t1}"},
                json={
                    "title": "Broken tap in Hostel B",
                    "description": "Tap leaking continuously in washroom 2.",
                    "building": "Hostel B",
                    "student_name": "Student A",
                    "student_id": "SA1",
                    "student_email": e1,
                },
            )
            assert c1.status_code == 201
            cid = c1.json()["id"]

            # Student B cannot see Student A's complaint in list or by ID
            list_b = client.get("/api/v1/complaints", headers={"Authorization": f"Bearer {t2}"})
            assert list_b.status_code == 200
            assert all(row["id"] != cid for row in list_b.json())

            get_b = client.get(f"/api/v1/complaints/{cid}", headers={"Authorization": f"Bearer {t2}"})
            assert get_b.status_code == 403

            # Pagination works for Student A
            list_a = client.get("/api/v1/complaints?limit=1&offset=0", headers={"Authorization": f"Bearer {t1}"})
            assert list_a.status_code == 200
            assert len(list_a.json()) == 1
            assert len(list_a.json()[0]["timeline"]) >= 1
    finally:
        _cleanup_emails(e1, e2)


def test_frontend_route_protection_present():
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"
        html = res.text
        assert "handleSessionExpired" in html
        assert "/api/v1/auth/logout" in html
        assert "!sessionStorage.getItem('sc_token') || !state.user" in html


def test_security_headers_and_unauthenticated_logout():
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers.get("Cache-Control") == "no-store"
        assert client.post("/api/v1/auth/logout").status_code == 401


def test_login_rate_limiter_blocks_brute_force():
    email = "bruteforce.sec@smartcampus.edu"
    _cleanup_emails(email)
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"name": "BF User", "email": email, "password": "Password123!", "role": "student"},
            )
            assert reg.status_code == 201
            for _ in range(5):
                bad = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPassword!"})
                assert bad.status_code == 401
            blocked = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPassword!"})
            assert blocked.status_code == 429
    finally:
        _cleanup_emails(email)


def test_openapi_disabled_in_production(monkeypatch):
    import importlib
    import app.main as main_mod

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/postgres")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-jwt-secret-key-0123456789abcdef")
    monkeypatch.setenv("SECRET_KEY", "prod-app-secret-key-0123456789abcdef")
    get_settings.cache_clear()
    try:
        reloaded = importlib.reload(main_mod)
        assert reloaded.app.docs_url is None
        assert reloaded.app.redoc_url is None
        assert reloaded.app.openapi_url is None
    finally:
        monkeypatch.delenv("VERCEL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.delenv("SECRET_KEY", raising=False)
        get_settings.cache_clear()
        importlib.reload(main_mod)
