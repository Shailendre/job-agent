import asyncio
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from pydantic import BaseModel

from db.database import get_db
from db.models import Application, ApplicationStatus, FeedbackEntry, Source
from orchestrator import submit_application
from pipeline import retry_application

# Human-readable labels + descriptions for every status value
_STATUS_META = {
    ApplicationStatus.SCRAPED:        ("Scraped",         "URL found from email — waiting to be processed"),
    ApplicationStatus.SCRAPE_FAILED:  ("Scrape Failed",   "Could not load or parse the job page"),
    ApplicationStatus.EXPIRED:        ("Expired",         "Job posting is closed / no longer accepting applications"),
    ApplicationStatus.MOCK_APPLIED:   ("Needs Review",    "Form filled — waiting for your approval before submitting"),
    ApplicationStatus.NEEDS_REVISION: ("Needs Revision",  "Feedback given — agent revising the application"),
    ApplicationStatus.APPROVED:       ("Approved",        "Approved — queued for real submission"),
    ApplicationStatus.SUBMITTED:      ("Submitted",       "Application actually submitted to employer"),
    ApplicationStatus.FAILED:         ("Failed",          "Pipeline encountered an unrecoverable error"),
    ApplicationStatus.REJECTED:       ("Rejected",        "Manually rejected — will not be submitted"),
}

router = APIRouter(prefix="/api/applications", tags=["applications"])


class FeedbackRequest(BaseModel):
    feedback: str


class BulkActionRequest(BaseModel):
    ids: List[str]
    action: str  # "approve" | "submit" | "reject"


@router.get("/statuses")
def list_statuses():
    """Return all possible application statuses with labels and descriptions."""
    return [
        {
            "value": status.value,
            "label": _STATUS_META[status][0],
            "description": _STATUS_META[status][1],
        }
        for status in ApplicationStatus
    ]


@router.get("")
def list_applications(
    status: Optional[str] = None,
    source_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    query = db.query(Application)
    if status:
        query = query.filter(Application.status == status)
    if source_id:
        query = query.filter(Application.source_id == source_id)

    total = query.count()
    apps = query.order_by(Application.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_serialize(a, db) for a in apps],
    }


@router.get("/{app_id}")
def get_application(app_id: str, db: Session = Depends(get_db)):
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return _serialize(app, db, include_feedback_history=True)


@router.post("/{app_id}/approve")
def approve_application(app_id: str, db: Session = Depends(get_db)):
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.status not in (ApplicationStatus.MOCK_APPLIED, ApplicationStatus.NEEDS_REVISION):
        raise HTTPException(status_code=400, detail=f"Cannot approve application in status: {app.status}")
    app.status = ApplicationStatus.APPROVED
    db.commit()
    return {"status": "approved", "id": app_id}


@router.post("/{app_id}/reject")
def reject_application(app_id: str, db: Session = Depends(get_db)):
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    app.status = ApplicationStatus.REJECTED
    db.commit()
    return {"status": "rejected", "id": app_id}


@router.post("/{app_id}/feedback")
async def submit_feedback(
    app_id: str,
    body: FeedbackRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    entry = FeedbackEntry(
        application_id=app_id,
        feedback=body.feedback,
        form_data_before=app.filled_form_data,
    )
    db.add(entry)
    app.status = ApplicationStatus.NEEDS_REVISION
    app.user_feedback = body.feedback
    db.commit()

    background_tasks.add_task(retry_application, app_id, body.feedback)
    return {"status": "revision_queued", "id": app_id}


@router.post("/{app_id}/submit")
async def submit_single(
    app_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.status != ApplicationStatus.APPROVED:
        raise HTTPException(status_code=400, detail="Application must be approved before submitting")

    background_tasks.add_task(submit_application, app_id)
    return {"status": "submit_queued", "id": app_id}


@router.post("/bulk-action")
async def bulk_action(
    body: BulkActionRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    results = []
    for app_id in body.ids:
        app = db.query(Application).filter(Application.id == app_id).first()
        if not app:
            results.append({"id": app_id, "error": "not found"})
            continue

        if body.action == "approve":
            if app.status in (ApplicationStatus.MOCK_APPLIED, ApplicationStatus.NEEDS_REVISION):
                app.status = ApplicationStatus.APPROVED
                results.append({"id": app_id, "status": "approved"})
            else:
                results.append({"id": app_id, "error": f"cannot approve from {app.status}"})

        elif body.action == "submit":
            if app.status == ApplicationStatus.APPROVED:
                background_tasks.add_task(submit_application, app_id)
                results.append({"id": app_id, "status": "submit_queued"})
            else:
                results.append({"id": app_id, "error": f"must be approved, currently {app.status}"})

        elif body.action == "reject":
            app.status = ApplicationStatus.REJECTED
            results.append({"id": app_id, "status": "rejected"})

    db.commit()
    return {"results": results}


def _serialize(app: Application, db: Session, include_feedback_history: bool = False) -> dict:
    source = db.query(Source).filter(Source.id == app.source_id).first()

    status_val = app.status.value if app.status else None
    status_label, status_desc = _STATUS_META.get(app.status, (status_val, ""))

    # application_url: the actual ATS/SmartApply page (may differ from job_url)
    # Falls back to job_url for old records created before this field existed
    application_url = getattr(app, "application_url", None) or app.job_url

    data = {
        "id": app.id,

        # URLs
        "job_url": app.job_url,                  # original Indeed URL from email
        "application_url": application_url,       # resolved external ATS / SmartApply URL

        # Job info
        "job_title": app.job_title,
        "display_title": app.job_title or app.email_subject or app.job_url,
        "company": app.company,
        "location": app.location,

        # Status — value + human-readable label + description
        "status": status_val,
        "status_label": status_label,
        "status_description": status_desc,

        # Source
        "source_id": app.source_id,
        "source_name": source.name if source else None,
        "source_type": source.type.value if source else None,

        # Email provenance — the heading/subject that triggered this application
        "email_subject": app.email_subject,

        # Agent content
        "filled_form_data": app.filled_form_data,
        "cover_letter_content": app.cover_letter_content,
        "screenshot_path": app.screenshot_path,
        "agent_notes": app.agent_notes,

        # User interaction
        "user_feedback": app.user_feedback,
        "retry_count": app.retry_count,

        # Timestamps
        "created_at": app.created_at.isoformat() if app.created_at else None,
        "updated_at": app.updated_at.isoformat() if app.updated_at else None,
        "submitted_at": app.submitted_at.isoformat() if app.submitted_at else None,
    }
    if include_feedback_history:
        data["feedback_history"] = [
            {
                "id": f.id,
                "feedback": f.feedback,
                "created_at": f.created_at.isoformat() if f.created_at else None,
            }
            for f in (app.feedback_history or [])
        ]
    return data
