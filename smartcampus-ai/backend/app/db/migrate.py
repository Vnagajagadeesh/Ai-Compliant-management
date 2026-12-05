"""
SmartCampus AI — Idempotent Database Migration Runner

Applies SQLAlchemy schema creation (for SQLite/PostgreSQL) and verifies
database connectivity without logging credentials.

Usage:
    python -m app.db.migrate
"""

import logging

from app.core.config import get_settings
from app.db.database import check_database_connection, create_tables

logger = logging.getLogger("smartcampus.migrate")


def run_migrations() -> bool:
    """Validate configuration, create/verify schema tables, and test connectivity."""
    settings = get_settings()
    settings.validate_production_config()

    backend_type = "postgresql" if settings.is_postgres else "sqlite"
    logger.info("Running idempotent schema migration (backend=%s)", backend_type)

    create_tables()
    ok = check_database_connection()
    if not ok:
        raise RuntimeError("Database connectivity check failed after schema migration.")

    logger.info("Database schema migration and connectivity check succeeded.")
    return True


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s — %(message)s",
    )
    run_migrations()
