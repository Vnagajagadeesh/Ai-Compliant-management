"""
SmartCampus AI — Database Setup (SQLAlchemy for PostgreSQL & Local SQLite)
"""

import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

settings = get_settings()


def build_engine(database_url: str | None = None):
    url = database_url or settings.effective_database_url
    kwargs: dict = {"echo": settings.debug}

    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        # Serverless environments (Vercel) should not hold persistent idle pools across invocations.
        if os.environ.get("VERCEL"):
            kwargs["poolclass"] = NullPool
        else:
            kwargs["pool_pre_ping"] = True
            kwargs["pool_size"] = 5
            kwargs["max_overflow"] = 10

    return create_engine(url, **kwargs)


# In production without DATABASE_URL, defer failure to validate_production_config() / first DB use
# so static ASGI module inspection does not mask the explicit configuration error.
if settings.is_production and not settings.database_url:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
else:
    engine = build_engine()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""
    pass


def get_db():
    """FastAPI dependency — yields a database session, auto-closes on completion."""
    settings.validate_production_config()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_schema_upgrades():
    """Safely apply idempotent additive column upgrades to existing tables without data loss."""
    inspector = inspect(engine)
    if "complaints" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("complaints")}
        if "user_id" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE complaints ADD COLUMN user_id VARCHAR(40)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_complaints_user_id ON complaints (user_id)"))


def create_tables():
    """Create all tables defined by models inheriting from Base (safe/idempotent)."""
    settings.validate_production_config()
    import app.models  # noqa: F401 — register all models with Base
    Base.metadata.create_all(bind=engine)
    _ensure_schema_upgrades()


def check_database_connection() -> bool:
    """Execute lightweight SELECT 1 health check against configured database."""
    settings.validate_production_config()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True
