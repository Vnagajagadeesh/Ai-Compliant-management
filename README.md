# SmartCampus AI — Campus Complaint Management & Triage Platform

Full-stack campus complaint intake, deterministic NLP triage, role-based resolution workflow, and email notification platform built with **FastAPI**, **SQLAlchemy (SQLite)**, and a **Tailwind CSS** single-page frontend.

## Architecture

- **Frontend (`index.html`)**: Single-page application with server-backed authentication (`/api/v1/auth/login`, `/api/v1/auth/register`), complaint submission, live triage preview, and role-based dashboards (`student`, `staff`, `admin`).
- **Backend (`smartcampus-ai/backend/`)**:
  - `app/api/auth_routes.py`: Registration, login, and `/me` using salted `hashlib.scrypt` password hashing and HMAC-SHA256 JWT tokens.
  - `app/api/complaint_routes.py`: Authenticated complaint CRUD, role-scoped listing, staff/admin status updates & reassignment, and background email dispatch.
  - `app/api/email_routes.py`: Admin/staff-protected SMTP test, log inspection, and retry endpoints.
  - `app/services/ai_triage_service.py`: Deterministic rule-based NLP triage (word-boundary keyword scoring, urgency detection, Jaccard similarity duplicate check, and ETA estimation).
  - `app/services/email_templates.py`: HTML-escaped transactional email templates.
- **Serverless Entrypoint (`api/index.py`, `vercel.json`)**: ASGI wrapper for Vercel deployment.

## Local Setup

```bash
cd smartcampus-ai/backend
python -m venv venv
# Activate venv, then:
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

Open `http://localhost:8000` (or serve root `index.html` alongside the API).

## Running Tests

```bash
cd smartcampus-ai/backend
pytest tests -v
```

## Notes & Limitations

- Triage uses deterministic rule-based NLP keyword scoring and Jaccard similarity (not an external LLM).
- Voice call modal (`design-arena-ui/js/`) requires an external ElevenLabs WebSocket and browser microphone pipeline; unsupported audio capture is safely disabled in static mode.
