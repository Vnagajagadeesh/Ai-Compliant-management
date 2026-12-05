"""
SmartCampus AI — User ORM Model
"""

from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, String

from app.db.database import Base


class UserModel(Base):
    __tablename__ = "users"

    id = Column(String(40), primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    email = Column(String(160), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=False)
    role = Column(String(30), default="student", nullable=False, index=True)  # student | staff | admin
    department = Column(String(80), nullable=True)
    student_id = Column(String(40), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class RevokedTokenModel(Base):
    __tablename__ = "revoked_tokens"

    jti = Column(String(64), primary_key=True)
    user_id = Column(String(40), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
