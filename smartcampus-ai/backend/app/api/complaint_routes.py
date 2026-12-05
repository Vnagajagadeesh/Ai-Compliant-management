"""
SmartCampus AI — Complaint API Routes

REST endpoints for:
  - POST /api/v1/complaints/triage : Instant AI analysis (category, urgency, ETA, duplicates)
  - POST /api/v1/complaints        : Create complaint + initial AI triage + email alert
  - GET  /api/v1/complaints        : Query list with filtering (status, priority, department, student)
  - GET  /api/v1/complaints/{id}   : Get detailed complaint + full timeline
  - PATCH /api/v1/complaints/{id}/status: Update status + add timeline event + trigger email
  - POST /api/v1/complaints/{id}/reassign: Reassign complaint officer + update timeline + trigger email
"""

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query, status
from sqlalchemy.orm import Session, selectinload

from app.core.security import get_current_user, require_roles
from app.db.database import SessionLocal, get_db
from app.models.user import UserModel
from app.models.complaint import (
    ComplaintModel,
    ComplaintStatus,
    ComplaintPriority,
    ComplaintTimelineModel,
)
from app.schemas.complaint import (
    AITriageRequest,
    AITriageResponse,
    ComplaintCreate,
    ComplaintUpdateStatus,
    ComplaintReassign,
    ComplaintResponse,
)
from app.services.ai_triage_service import AITriageService
from app.services.email_service import EmailService

router = APIRouter(prefix="/api/v1/complaints", tags=["Complaints"])


def _generate_complaint_id(db: Session) -> str:
    year = datetime.now(timezone.utc).year
    return f"CMP-{year}-{uuid.uuid4().hex[:6].upper()}"


def _run_background_email(method_name: str, **kwargs) -> None:
    """Execute EmailService call using a dedicated background DB session."""
    bg_db = SessionLocal()
    try:
        svc = EmailService(bg_db)
        getattr(svc, method_name)(**kwargs)
    finally:
        bg_db.close()


@router.post("/triage", response_model=AITriageResponse, summary="Analyze complaint text with AI")
def triage_complaint(req: AITriageRequest, db: Session = Depends(get_db)):
    """Runs instant NLP triage analysis without saving to the database."""
    recent_records = (
        db.query(ComplaintModel.id, ComplaintModel.title, ComplaintModel.description)
        .order_by(ComplaintModel.created_at.desc())
        .limit(50)
        .all()
    )
    existing_list = [{"id": c.id, "title": c.title, "description": c.description} for c in recent_records]
    
    analysis = AITriageService.analyze(req.title, req.description, req.location or "", existing_list)
    return analysis


@router.post("", response_model=ComplaintResponse, status_code=status.HTTP_201_CREATED, summary="Submit a new complaint")
def create_complaint(
    req: ComplaintCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Submits a complaint, applies AI triage, saves to DB, and sends confirmation email."""
    # Fetch recent complaints for duplicate checking
    recent_records = (
        db.query(ComplaintModel.id, ComplaintModel.title, ComplaintModel.description)
        .order_by(ComplaintModel.created_at.desc())
        .limit(50)
        .all()
    )
    existing_list = [{"id": c.id, "title": c.title, "description": c.description} for c in recent_records]
    
    # Perform AI Triage
    location_str = f"{req.building} {req.room or ''}".strip()
    ai_result = AITriageService.analyze(req.title, req.description, location_str, existing_list)
    
    complaint_id = _generate_complaint_id(db)
    now = datetime.now(timezone.utc)

    owner_name = current_user.name if current_user.role == "student" else req.student_name
    owner_id = (current_user.student_id or current_user.id) if current_user.role == "student" else req.student_id
    owner_email = current_user.email if current_user.role == "student" else req.student_email
    
    new_complaint = ComplaintModel(
        id=complaint_id,
        title=req.title,
        description=req.description,
        category=ai_result["category"],
        department=ai_result["department"],
        building=req.building,
        room=req.room,
        status=ComplaintStatus.SUBMITTED,
        priority=ai_result["urgency"],
        student_name=owner_name,
        student_id=owner_id,
        student_email=owner_email,
        user_id=current_user.id if current_user.role == "student" else None,
        assignee_name=ai_result["assigned_officer"],
        ai_summary=ai_result["summary"],
        ai_confidence=ai_result["confidence"],
        sentiment=ai_result["sentiment"],
        predicted_eta=ai_result["eta"],
        ai_action=ai_result["suggested_action"],
        created_at=now,
        updated_at=now
    )
    
    db.add(new_complaint)
    db.flush()
    
    # Create initial timeline entry
    initial_timeline = ComplaintTimelineModel(
        complaint_id=complaint_id,
        title="Submitted",
        description=f"AI triaged as {ai_result['urgency'].value} • {ai_result['category']} • routed to {ai_result['department']}",
        actor_name="System AI Engine",
        actor_role="system",
        created_at=now
    )
    db.add(initial_timeline)
    db.commit()
    db.refresh(new_complaint)

    # Trigger background email notification with isolated session
    background_tasks.add_task(
        _run_background_email,
        "send_complaint_submitted_email",
        to_email=new_complaint.student_email,
        student_name=new_complaint.student_name,
        complaint_id=complaint_id,
        category=new_complaint.category,
        summary=new_complaint.ai_summary or new_complaint.title,
        status=new_complaint.status.value,
        priority=new_complaint.priority.value,
        submitted_at=now.strftime("%Y-%m-%d %H:%M")
    )

    return new_complaint


@router.get("", response_model=List[ComplaintResponse], summary="List complaints with filters")
def list_complaints(
    status_filter: Optional[ComplaintStatus] = Query(None, alias="status"),
    priority_filter: Optional[ComplaintPriority] = Query(None, alias="priority"),
    department: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    student_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Retrieves complaints scoped by user role (students see their own; staff/admin see all)."""
    query = db.query(ComplaintModel).options(selectinload(ComplaintModel.timeline))

    if current_user.role == "student":
        query = query.filter(ComplaintModel.student_email == current_user.email)
    elif student_id:
        query = query.filter(ComplaintModel.student_id == student_id)
    
    if status_filter:
        query = query.filter(ComplaintModel.status == status_filter)
    if priority_filter:
        query = query.filter(ComplaintModel.priority == priority_filter)
    if department:
        query = query.filter(ComplaintModel.department.ilike(f"%{department}%"))
    if category:
        query = query.filter(ComplaintModel.category.ilike(f"%{category}%"))
        
    return query.order_by(ComplaintModel.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/{complaint_id}", response_model=ComplaintResponse, summary="Get complaint by ID")
def get_complaint(
    complaint_id: str,
    db: Session = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Retrieves detailed complaint object by ID."""
    c = (
        db.query(ComplaintModel)
        .options(selectinload(ComplaintModel.timeline))
        .filter(ComplaintModel.id == complaint_id)
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail=f"Complaint {complaint_id} not found.")
    if current_user.role == "student" and c.student_email != current_user.email:
        raise HTTPException(status_code=403, detail="Not authorized to view this complaint.")
    return c


@router.patch("/{complaint_id}/status", response_model=ComplaintResponse, summary="Update complaint status")
def update_complaint_status(
    complaint_id: str,
    req: ComplaintUpdateStatus,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: UserModel = Depends(require_roles("staff", "admin")),
):
    """Updates complaint status, logs timeline event, and notifies the student via email."""
    c = (
        db.query(ComplaintModel)
        .options(selectinload(ComplaintModel.timeline))
        .filter(ComplaintModel.id == complaint_id)
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail=f"Complaint {complaint_id} not found.")

    old_status = c.status.value
    new_status = req.status
    now = datetime.now(timezone.utc)
    
    c.status = new_status
    c.updated_at = now

    note_text = f"Status changed from '{old_status}' to '{new_status.value}' by {current_user.name}."
    if req.note:
        note_text += f" Note: {req.note}"

    timeline_event = ComplaintTimelineModel(
        complaint_id=complaint_id,
        title=new_status.value,
        description=note_text,
        actor_name=current_user.name,
        actor_role=current_user.role,
        created_at=now
    )
    db.add(timeline_event)
    db.commit()
    db.refresh(c)

    # Trigger background email notification with isolated session
    background_tasks.add_task(
        _run_background_email,
        "send_status_update_email",
        to_email=c.student_email,
        student_name=c.student_name,
        complaint_id=c.id,
        title=c.title,
        old_status=old_status,
        new_status=new_status.value,
        update_note=req.note or ""
    )

    return c


@router.post("/{complaint_id}/reassign", response_model=ComplaintResponse, summary="Reassign officer")
def reassign_complaint(
    complaint_id: str,
    req: ComplaintReassign,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: UserModel = Depends(require_roles("staff", "admin")),
):
    """Reassigns the assigned officer for a complaint."""
    c = (
        db.query(ComplaintModel)
        .options(selectinload(ComplaintModel.timeline))
        .filter(ComplaintModel.id == complaint_id)
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail=f"Complaint {complaint_id} not found.")

    old_assignee = c.assignee_name
    now = datetime.now(timezone.utc)
    
    c.assignee_name = req.assignee_name
    if req.assignee_email:
        c.assignee_email = str(req.assignee_email)
    
    if c.status == ComplaintStatus.SUBMITTED:
        c.status = ComplaintStatus.ASSIGNED

    c.updated_at = now

    timeline_event = ComplaintTimelineModel(
        complaint_id=complaint_id,
        title="Assigned",
        description=f"Reassigned from '{old_assignee}' to '{req.assignee_name}' by {current_user.name}.",
        actor_name=current_user.name,
        actor_role=current_user.role,
        created_at=now
    )
    db.add(timeline_event)
    db.commit()
    db.refresh(c)

    # If assignee email provided, trigger staff notification email
    if req.assignee_email:
        background_tasks.add_task(
            _run_background_email,
            "send_complaint_assigned_email",
            to_email=str(req.assignee_email),
            recipient_name=req.assignee_name,
            complaint_id=c.id,
            title=c.title,
            category=c.category,
            priority=c.priority.value,
            assigned_to=req.assignee_name,
            department=c.department,
            is_staff=True
        )

    return c
