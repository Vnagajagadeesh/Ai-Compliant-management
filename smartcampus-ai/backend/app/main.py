"""
SmartCampus AI — FastAPI Application Entry Point

Starts the server, registers routes, creates database tables on startup.
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import get_settings
from app.db.database import check_database_connection, create_tables
from app.api.email_routes import router as email_router
from app.api.complaint_routes import router as complaint_router
from app.api.auth_routes import router as auth_router

# Configure logging — NEVER log credentials
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("smartcampus")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: create DB tables. Shutdown: cleanup."""
    settings = get_settings()
    logger.info("Starting SmartCampus AI — %s environment", settings.app_env)
    logger.info("Email configured: %s", settings.is_email_configured)
    # NEVER log SMTP credentials
    create_tables()
    logger.info("Database tables ready.")
    yield
    logger.info("SmartCampus AI shutting down.")


settings = get_settings()

_expose_docs = not settings.is_production

app = FastAPI(
    title="SmartCampus AI",
    description="AI-powered campus complaint management platform",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if _expose_docs else None,
    redoc_url="/redoc" if _expose_docs else None,
    openapi_url="/openapi.json" if _expose_docs else None,
)

# CORS — explicit allowed origins (no wildcard with credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """Attach baseline HTTP security headers and prevent caching of API responses."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

# Register routes
app.include_router(auth_router)
app.include_router(email_router)
app.include_router(complaint_router)

_APP_STATIC = Path(__file__).resolve().parent / "static"
_REPO_ROOT = Path(__file__).resolve().parents[3]
_INDEX_HTML = _APP_STATIC / "index.html" if (_APP_STATIC / "index.html").is_file() else (_REPO_ROOT / "index.html")
_VOICE_JS_DIR = _APP_STATIC / "js" if (_APP_STATIC / "js").is_dir() else (_REPO_ROOT / "design-arena-ui" / "js")

if _VOICE_JS_DIR.is_dir():
    app.mount("/design-arena-ui/js", StaticFiles(directory=str(_VOICE_JS_DIR)), name="voice_js")


@app.get("/", include_in_schema=False)
def serve_frontend():
    """Serve the SmartCampus AI SPA entrypoint."""
    if _INDEX_HTML.is_file():
        return FileResponse(str(_INDEX_HTML), media_type="text/html")
    return {"service": "SmartCampus AI", "docs": "/docs"}


@app.get("/api/health")
def health_check():
    """Health check endpoint reporting app and database readiness without exposing credentials."""
    db_ok = check_database_connection()
    return {
        "status": "healthy" if db_ok else "degraded",
        "service": "SmartCampus AI",
        "version": "1.0.0",
        "database": "connected" if db_ok else "unavailable",
    }


@app.get("/api/email-health")
def email_health():
    """Check email subsystem health without exposing credentials."""
    config = get_settings()
    return {
        "email_enabled": config.email_enabled,
        "smtp_host": config.smtp_host,
        "smtp_port": config.smtp_port,
        "credentials_configured": bool(config.smtp_username and config.smtp_password),
        "from_configured": bool(config.email_from),
        "ready": config.is_email_configured,
    }
