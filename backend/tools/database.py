"""
Database tool functions + Anthropic tool definitions.

Session is injected via closures by the orchestrator — Claude never
sees or manages the session object.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import Application, ApplicationStatus, AgentRun, Source

logger = logging.getLogger(__name__)


def _now():
    return datetime.now(timezone.utc)


# ── Tool functions ────────────────────────────────────────────────────────────

def db_get_active_sources(db: Session) -> dict:
    """Return all sources with is_active=true."""
    sources = db.query(Source).filter(Source.is_active == "true").all()
    result = [
        {
            "id": s.id,
            "name": s.name,
            "type": s.type.value,
            "gmail_account": s.gmail_account,
            "credentials_file": s.credentials_file,
            "token_file": s.token_file,
        }
        for s in sources
    ]
    logger.info("[db_get_active_sources] found=%d", len(result))
    return {"sources": result, "count": len(result)}


def db_url_exists(db: Session, url: str) -> dict:
    """Check if a job URL is already in the applications table."""
    exists = db.query(Application).filter(Application.job_url == url).first() is not None
    return {"exists": exists, "url": url}


def db_create_application(db: Session, data: dict) -> dict:
    """Create a new Application record. Returns app_id. Silently deduplicates on job_url."""
    app = Application(
        source_id=data["source_id"],
        job_url=data["job_url"],
        job_title=data.get("job_title"),
        company=data.get("company"),
        location=data.get("location"),
        email_subject=data.get("email_subject"),
        status=ApplicationStatus.SCRAPED,
    )
    db.add(app)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(Application).filter(Application.job_url == data["job_url"]).first()
        if existing:
            logger.info("[db_create_application] duplicate url=%s → existing app_id=%s", data["job_url"], existing.id)
            return {"app_id": existing.id, "status": existing.status.value, "duplicate": True}
        raise
    db.refresh(app)
    logger.info("[db_create_application] app_id=%s  url=%s", app.id, app.job_url)
    return {"app_id": app.id, "status": app.status.value}


def db_update_application(db: Session, app_id: str, fields: dict) -> dict:
    """Update allowed fields on an Application record."""
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        return {"error": f"Application {app_id} not found"}

    allowed = {
        "job_title", "company", "location", "status",
        "application_url", "cover_letter_content", "filled_form_data",
        "screenshot_path", "agent_notes", "submitted_at",
    }
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "status":
            value = ApplicationStatus(value)
        setattr(app, key, value)

    app.updated_at = _now()
    db.commit()
    logger.info("[db_update_application] app_id=%s  fields=%s", app_id, list(fields.keys()))
    return {"ok": True, "app_id": app_id}


def db_create_run(db: Session) -> dict:
    """Create a new AgentRun record. Returns run_id."""
    run = AgentRun()
    db.add(run)
    db.commit()
    logger.info("[db_create_run] run_id=%s", run.id)
    return {"run_id": run.id}


def db_log(db: Session, run_id: str, message: str) -> dict:
    """Append a timestamped log line to an AgentRun."""
    run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
    if not run:
        return {"error": "Run not found"}
    ts = _now().strftime("%H:%M:%S")
    line = f"[{ts}] {message}\n"
    run.log = (run.log or "") + line
    run.jobs_processed = (run.jobs_processed or 0) + 1
    db.commit()
    logger.info(line.strip())
    return {"ok": True}


def db_finish_run(db: Session, run_id: str, status: str, jobs_found: int, error: str = None) -> dict:
    """Mark an AgentRun as completed or failed."""
    run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
    if not run:
        return {"error": "Run not found"}
    run.status = status
    run.jobs_found = jobs_found
    run.finished_at = _now()
    run.error_message = error
    db.commit()
    return {"ok": True}


# ── Anthropic tool definitions ────────────────────────────────────────────────

TOOL_DEFS = [
    {
        "name": "db_url_exists",
        "description": "Check if a job URL has already been processed. Use before creating any application to prevent duplicates.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Job URL to check"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "db_create_application",
        "description": "Save a newly discovered job to the database. Returns the new app_id.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string"},
                "job_url": {"type": "string"},
                "job_title": {"type": "string"},
                "company": {"type": "string"},
                "location": {"type": "string"},
                "email_subject": {"type": "string"},
            },
            "required": ["source_id", "job_url"],
        },
    },
    {
        "name": "db_update_application",
        "description": "Update fields on an existing application (status, cover letter, notes, form data, screenshot path).",
        "input_schema": {
            "type": "object",
            "properties": {
                "app_id": {"type": "string"},
                "fields": {
                    "type": "object",
                    "description": "Fields to update. Allowed keys: job_title, company, location, status, cover_letter_content, filled_form_data, screenshot_path, agent_notes",
                },
            },
            "required": ["app_id", "fields"],
        },
    },
    {
        "name": "db_log",
        "description": "Log a message to the current pipeline run.",
        "input_schema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["run_id", "message"],
        },
    },
]
