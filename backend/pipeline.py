import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from db.models import Application, ApplicationStatus, AgentRun, Source
from db.database import SessionLocal
from agents.email_reader import GmailReader
from agents.browser_agent import mock_apply, scrape_job_details
from agents.cover_letter import generate_cover_letter, save_as_docx
from integrations.google_sheets import SheetsLogger

logger = logging.getLogger(__name__)


def load_profile() -> dict:
    profile_path = os.getenv("PROFILE_PATH", "data/profile.json")
    with open(profile_path, "r") as f:
        return json.load(f)


def get_sheets_logger() -> Optional[SheetsLogger]:
    creds = os.getenv("GOOGLE_SHEETS_CREDENTIALS_FILE")
    sheet_id = os.getenv("GOOGLE_SHEETS_ID")
    if creds and sheet_id and os.path.exists(creds):
        return SheetsLogger(creds, sheet_id)
    return None


async def process_source(source: Source, db: Session, run: AgentRun, ws_broadcast=None) -> int:
    _log(run, f"[{source.name}] ── Starting source (type={source.type.value}, id={source.id})", db)
    _log(run, f"[{source.name}] Credentials: {source.credentials_file}", db)
    _log(run, f"[{source.name}] Token file : {source.token_file}", db)

    reader = GmailReader(
        credentials_file=source.credentials_file,
        token_file=source.token_file,
        source_type=source.type.value,
    )

    try:
        _log(run, f"[{source.name}] Authenticating with Gmail...", db)
        reader.authenticate()
        _log(run, f"[{source.name}] Authentication successful", db)

        _log(run, f"[{source.name}] Fetching unread job emails (max 50)...", db)
        emails = reader.fetch_job_emails(max_results=50)
        _log(run, f"[{source.name}] Fetched {len(emails)} email(s) with job links", db)
    except Exception as e:
        _log(run, f"[{source.name}] FAILED — Email fetch error: {e}", db)
        logger.exception("[%s] Email fetch failed", source.name)
        return 0

    if not emails:
        _log(run, f"[{source.name}] No new job emails found — nothing to process", db)
        source.last_fetched_at = datetime.now(timezone.utc)
        db.commit()
        return 0

    jobs_found = 0
    profile = load_profile()
    resume_path = os.getenv("RESUME_PATH", "data/resume.pdf")
    cover_template = os.getenv("COVER_LETTER_TEMPLATE_PATH", "data/cover_letter_template.docx")
    sheets = get_sheets_logger()

    for email_idx, email in enumerate(emails, 1):
        subject = email.get("subject", "")
        sender = email.get("sender", "")
        urls = email.get("job_urls", [])
        _log(run, f"[{source.name}] Email {email_idx}/{len(emails)}: \"{subject}\" from {sender} — {len(urls)} URL(s)", db)

        for url_idx, url in enumerate(urls, 1):
            _log(run, f"[{source.name}]   URL {url_idx}/{len(urls)}: {url}", db)

            existing = db.query(Application).filter(Application.job_url == url).first()
            if existing:
                _log(run, f"[{source.name}]   Skipping — already in DB (status={existing.status.value})", db)
                continue

            # Scrape job details before saving so we have real title/company/description
            _log(run, f"[{source.name}]   Scraping job page for title, company, description...", db)
            job_details = await scrape_job_details(url)
            job_title = job_details.get("title") or "Software Engineer"
            company = job_details.get("company") or "the company"
            location = job_details.get("location") or ""
            job_description = job_details.get("description") or ""
            _log(run, f"[{source.name}]   Scraped → title={job_title!r}  company={company!r}  location={location!r}", db)

            _log(run, f"[{source.name}]   New job — saving to DB", db)
            app = Application(
                source_id=source.id,
                job_url=url,
                job_title=job_title,
                company=company,
                location=location,
                email_subject=subject,
                status=ApplicationStatus.SCRAPED,
            )
            db.add(app)
            db.commit()
            db.refresh(app)
            jobs_found += 1
            _log(run, f"[{source.name}]   Saved with app_id={app.id}", db)

            if ws_broadcast:
                await ws_broadcast({"event": "new_job", "application_id": app.id, "url": url})

            try:
                _log(run, f"[{source.name}]   Generating tailored cover letter for {job_title} @ {company}...", db)
                cover_letter = generate_cover_letter(
                    job_title=job_title,
                    company=company,
                    job_description=job_description,
                    template_path=cover_template,
                    profile=profile,
                )
                _log(run, f"[{source.name}]   Cover letter generated ({len(cover_letter)} chars)", db)

                cover_letter_path = save_as_docx(
                    cover_letter,
                    f"data/cover_letters/{app.id}.docx",
                )
                _log(run, f"[{source.name}]   Cover letter saved to {cover_letter_path}", db)

                _log(run, f"[{source.name}]   Running mock apply (headless browser)...", db)
                result = await mock_apply(
                    job_url=url,
                    profile=profile,
                    resume_path=resume_path,
                    cover_letter=cover_letter,
                    cover_letter_path=cover_letter_path,
                )

                app.cover_letter_content = cover_letter
                app.filled_form_data = result.get("form_data", {})
                app.screenshot_path = result.get("screenshot_path")
                app.agent_notes = result.get("error") or "Mock apply completed"
                app.status = ApplicationStatus.MOCK_APPLIED if result["success"] else ApplicationStatus.FAILED
                app.updated_at = datetime.now(timezone.utc)
                db.commit()

                status_label = "MOCK_APPLIED" if result["success"] else "FAILED"
                _log(run, f"[{source.name}]   Mock apply → {status_label}", db)

                if sheets:
                    sheets.log_application(_app_to_dict(app, source))
                    _log(run, f"[{source.name}]   Logged to Google Sheets", db)

                if ws_broadcast:
                    await ws_broadcast({
                        "event": "mock_applied",
                        "application_id": app.id,
                        "status": app.status.value,
                    })

            except Exception as e:
                app.status = ApplicationStatus.FAILED
                app.agent_notes = str(e)
                db.commit()
                _log(run, f"[{source.name}]   ERROR during apply: {e}", db)
                logger.exception("[%s] Error processing URL: %s", source.name, url)

        _log(run, f"[{source.name}] Marking email {email_idx} as read (id={email['message_id']})", db)
        reader.mark_as_read(email["message_id"])

    source.last_fetched_at = datetime.now(timezone.utc)
    db.commit()
    _log(run, f"[{source.name}] ── Done. {jobs_found} new job(s) found.", db)
    return jobs_found


async def run_pipeline(ws_broadcast=None):
    logger.info("=" * 60)
    logger.info("PIPELINE START")
    logger.info("=" * 60)

    db = SessionLocal()
    run = AgentRun()
    db.add(run)
    db.commit()
    _log(run, f"Pipeline started (run_id={run.id})", db)

    try:
        sources = db.query(Source).filter(Source.is_active == "true").all()
        _log(run, f"Found {len(sources)} active source(s)", db)

        if not sources:
            _log(run, "No active sources — add a source and set is_active=true to begin scanning", db)

        total = 0
        for i, source in enumerate(sources, 1):
            _log(run, f"Processing source {i}/{len(sources)}: {source.name}", db)
            found = await process_source(source, db, run, ws_broadcast)
            total += found

        run.status = "completed"
        run.jobs_found = total
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        _log(run, f"Pipeline complete — {total} new job(s) found across {len(sources)} source(s)", db)
        logger.info("PIPELINE DONE — %d new job(s) found", total)
        logger.info("=" * 60)

    except Exception as e:
        run.status = "failed"
        run.error_message = str(e)
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("PIPELINE FAILED: %s", e)
    finally:
        db.close()


async def retry_application(app_id: str, feedback: str, ws_broadcast=None):
    db = SessionLocal()
    app = db.query(Application).filter(Application.id == app_id).first()
    if not app:
        logger.warning("retry_application: app_id=%s not found", app_id)
        db.close()
        return

    profile = load_profile()
    resume_path = os.getenv("RESUME_PATH", "data/resume.pdf")
    cover_template = os.getenv("COVER_LETTER_TEMPLATE_PATH", "data/cover_letter_template.docx")
    source = db.query(Source).filter(Source.id == app.source_id).first()
    sheets = get_sheets_logger()

    logger.info("[retry] app_id=%s feedback=%r", app_id, feedback[:80])

    try:
        cover_letter = generate_cover_letter(
            job_title=app.job_title or "Software Engineer",
            company=app.company or "the company",
            job_description="",
            template_path=cover_template,
            profile=profile,
            feedback=feedback,
            previous_version=app.cover_letter_content or "",
        )

        result = await mock_apply(
            job_url=app.job_url,
            profile=profile,
            resume_path=resume_path,
            cover_letter=cover_letter,
            feedback=feedback,
            previous_form_data=app.filled_form_data,
        )

        app.cover_letter_content = cover_letter
        app.filled_form_data = result.get("form_data", {})
        app.screenshot_path = result.get("screenshot_path")
        app.agent_notes = result.get("error") or "Retry completed"
        app.user_feedback = feedback
        app.retry_count = (app.retry_count or 0) + 1
        app.status = ApplicationStatus.MOCK_APPLIED if result["success"] else ApplicationStatus.FAILED
        app.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("[retry] app_id=%s → %s", app_id, app.status.value)

        if sheets and source:
            sheets.log_application(_app_to_dict(app, source))

        if ws_broadcast:
            await ws_broadcast({"event": "retry_complete", "application_id": app.id, "status": app.status.value})

    except Exception as e:
        app.status = ApplicationStatus.FAILED
        app.agent_notes = str(e)
        db.commit()
        logger.exception("[retry] app_id=%s failed: %s", app_id, e)
    finally:
        db.close()


async def submit_application(app_id: str, ws_broadcast=None):
    from agents.browser_agent import real_submit

    db = SessionLocal()
    app = db.query(Application).filter(Application.id == app_id).first()
    source = db.query(Source).filter(Source.id == app.source_id).first() if app else None
    sheets = get_sheets_logger()

    if not app or app.status != ApplicationStatus.APPROVED:
        logger.warning("[submit] app_id=%s not found or not in APPROVED state", app_id)
        db.close()
        return {"error": "Application not in approved state"}

    logger.info("[submit] Submitting app_id=%s url=%s", app_id, app.job_url)
    profile = load_profile()
    resume_path = os.getenv("RESUME_PATH", "data/resume.pdf")

    cover_letter_path = f"data/cover_letters/{app.id}.docx"
    if not os.path.exists(cover_letter_path):
        cover_letter_path = save_as_docx(
            app.cover_letter_content or "",
            cover_letter_path,
        )

    try:
        result = await real_submit(
            job_url=app.job_url,
            profile=profile,
            resume_path=resume_path,
            cover_letter=app.cover_letter_content or "",
            cover_letter_path=cover_letter_path,
            form_data=app.filled_form_data or {},
        )

        app.status = ApplicationStatus.SUBMITTED if result["success"] else ApplicationStatus.FAILED
        app.submitted_at = datetime.now(timezone.utc) if result["success"] else None
        app.agent_notes = result.get("error") or "Submitted successfully"
        app.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("[submit] app_id=%s → %s", app_id, app.status.value)

        if sheets and source:
            sheets.log_application(_app_to_dict(app, source))

        if ws_broadcast:
            await ws_broadcast({"event": "submitted", "application_id": app.id, "success": result["success"]})

        return result
    except Exception as e:
        app.status = ApplicationStatus.FAILED
        app.agent_notes = str(e)
        db.commit()
        logger.exception("[submit] app_id=%s failed: %s", app_id, e)
        return {"error": str(e)}
    finally:
        db.close()


def _log(run: AgentRun, message: str, db: Session):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    line = f"[{ts}] {message}"
    run.log = (run.log or "") + line + "\n"
    run.jobs_processed = (run.jobs_processed or 0) + 1
    db.commit()
    logger.info(line)


def _app_to_dict(app: Application, source: Source) -> dict:
    return {
        "id": app.id,
        "company": app.company,
        "job_title": app.job_title,
        "location": app.location,
        "source_type": source.type.value if source else "",
        "job_url": app.job_url,
        "status": app.status.value,
        "submitted_at": str(app.submitted_at) if app.submitted_at else "",
        "updated_at": str(app.updated_at) if app.updated_at else "",
        "cover_letter_content": app.cover_letter_content,
        "filled_form_data": app.filled_form_data,
        "user_feedback": app.user_feedback,
        "retry_count": app.retry_count,
        "agent_notes": app.agent_notes,
    }
