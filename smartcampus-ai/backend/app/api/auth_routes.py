"""
SmartCampus AI — Authentication API Routes
"""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_current_user, hash_password, revoke_token, verify_password
from app.db.database import get_db
from app.models.user import UserModel

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="student", pattern="^(student|staff)$")
    department: Optional[str] = Field(default=None, max_length=80)
    student_id: Optional[str] = Field(default=None, max_length=40)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class UserPublic(BaseModel):
    id: str
    name: str
    email: str
    role: str
    department: Optional[str] = None
    student_id: Optional[str] = None

    model_config = {"from_attributes": True}


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    normalized_email = req.email.strip().lower()
    existing = db.query(UserModel).filter(UserModel.email == normalized_email).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")

    user = UserModel(
        id=f"USR-{uuid.uuid4().hex[:10].upper()}",
        name=req.name.strip(),
        email=normalized_email,
        password_hash=hash_password(req.password),
        role=req.role,
        department=req.department,
        student_id=req.student_id or (f"STU-{uuid.uuid4().hex[:6].upper()}" if req.role == "student" else None),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token({"sub": user.id, "role": user.role, "email": user.email})
    return AuthTokenResponse(access_token=token, user=UserPublic.model_validate(user))


@router.post("/login", response_model=AuthTokenResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)):
    normalized_email = req.email.strip().lower()
    user = db.query(UserModel).filter(UserModel.email == normalized_email, UserModel.is_active.is_(True)).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    token = create_access_token({"sub": user.id, "role": user.role, "email": user.email})
    return AuthTokenResponse(access_token=token, user=UserPublic.model_validate(user))


@router.get("/me", response_model=UserPublic)
def me(current_user: UserModel = Depends(get_current_user)):
    return UserPublic.model_validate(current_user)


@router.post("/logout", status_code=status.HTTP_200_OK)
def logout(
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer()),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revoke_token(credentials.credentials, current_user.id, db)
    return {"status": "signed_out"}
