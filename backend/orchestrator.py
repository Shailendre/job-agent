"""
Orchestrator — multi-agent pipeline replacing pipeline.py.

Flow for each active source:
  1. EmailScannerAgent  → find new job URLs, save to DB
  2. For each SCRAPED application (up to WORKER_CONCURRENCY in parallel):
       a. JobScraperAgent   → enrich job details (Haiku, cached prompts)
       b. CoverLetterAgent  → generate tailored .docx (Haiku)
       c. ApplicationAgent  → fill form (mock/submit)

Workers each get their own SQLAlchemy session and Playwright context.
AgentRun log writes are serialised via an asyncio.Lock.
"""
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Callable

from patchright.async_api import async_playwright

from db.database import SessionLocal
from db.models import Application, ApplicationStatus, AgentRun, Source
from tools.gmail import build_gmail_service
from tools.database import db_get_active_sources
from agents.email_scanner import EmailScanner
from agents.scraper_agent import JobScraperAgent
from agents.cover_letter_agent import CoverLetterAgent
from agents.application import get_application_agent
from tools.indeed_helper import resolve_apply_url

logger = logging.getLogger(__name__)

WORKER_CONCURRENCY = 3  # parallel browser workers for process_applications

_langfuse_client = None


def _get_langfuse():
    """Return a shared Langfuse client, or None if not configured / not installed."""
    global _langfuse_client
    if _langfuse_client is not None:
        return _langfuse_client
    try:
        import os
        from langfuse import Langfuse
        if os.getenv("LANGFUSE_PUBLIC_KEY"):
            _langfuse_client = Langfuse()
            logger.info("[orchestrator] Langfuse tracing enabled")
        else:
            logger.debug("[orchestrator] LANGFUSE_PUBLIC_KEY not set — tracing disabled")
    except ImportError:
        logger.debug("[orchestrator] langfuse not installed — tracing disabled")
    return _langfuse_client


def _load_profile() -> dict:
    path = os.getenv("PROFILE_PATH", "data/profile.json")
    with open(path) as f:
        return json.load(f)


def _log(run: AgentRun, message: str, db) -> None:
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    line = f"[{ts}] {message}"
    run.log = (run.log or "") + line + "\n"
    run.jobs_processed = (run.jobs_processed or 0) + 1
    db.commit()
    logger.info(line)


def _get_sheets_logger():
    try:
        from integrations.google_sheets import SheetsLogger
        creds = os.getenv("GOOGLE_SHEETS_CREDENTIALS_FILE")
        sheet_id = os.getenv("GOOGLE_SHEETS_ID")
        if creds and sheet_id and os.path.exists(creds):
            return SheetsLogger(creds, sheet_id)
    except ImportError:
        pass
    return None


# ── Phase 1: Email scanning ───────────────────────────────────────────────────

def scan_source(source: Source, db, run: AgentRun, max_emails: int = 50) -> int:
    """Deterministic Gmail scan — no LLM. Finds new job URLs and saves them to the DB."""
    _log(run, f"[{source.name}] Authenticating Gmail...", db)

    try:
        gmail_service = build_gmail_service(source.credentials_file, source.token_file)
        _log(run, f"[{source.name}] Gmail authenticated", db)
    except Exception as e:
        _log(run, f"[{source.name}] Gmail auth failed: {e}", db)
        logger.exception("[orchestrator] Gmail auth failed source=%s", source.name)
        return 0

    source_dict = {
        "id": source.id,
        "name": source.name,
        "type": source.type.value,
        "gmail_account": source.gmail_account,
    }

    try:
        scanner = EmailScanner(gmail_service, db, source_dict, run.id)
        new_count = scanner.scan(max_emails=max_emails)
    except Exception as e:
        _log(run, f"[{source.name}] EmailScanner failed: {e}", db)
        logger.exception("[orchestrator] EmailScanner error source=%s", source.name)
        return 0

    source.last_fetched_at = datetime.now(timezone.utc)
    db.commit()
    return new_count


# ── Phase 2: Scrape + cover letter + apply ────────────────────────────────────

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


async def _block_assets(route):
    """Abort static assets — workers only need DOM text, not images/CSS/fonts."""
    if route.request().resource_type in ("image", "stylesheet", "font", "media", "other"):
        await route.abort()
    else:
        await route.continue_()


async def process_applications(db, run: AgentRun, ws_broadcast=None, max_apps: int = None) -> int:
    """For every SCRAPED application, scrape details, generate cover letter, mock-apply.

    Up to WORKER_CONCURRENCY jobs run in parallel. Each worker gets its own
    SQLAlchemy session and Playwright browser context so they don't interfere.
    """
    profile = _load_profile()
    profile_path = os.getenv("PROFILE_PATH", "data/profile.json")
    template_path = os.getenv("COVER_LETTER_TEMPLATE_PATH", "data/cover_letter_template.docx")
    sheets = _get_sheets_logger()

    query = (
        db.query(Application)
        .filter(Application.status == ApplicationStatus.SCRAPED)
        .order_by(Application.created_at.desc())
    )
    app_ids = [a.id for a in (query.limit(max_apps).all() if max_apps else query.all())]
    _log(run, f"Processing {len(app_ids)} SCRAPED application(s)" + (f" (capped at {max_apps})" if max_apps else ""), db)

    if not app_ids:
        return 0

    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    storage_state = session_file if os.path.exists(session_file) else None
    if storage_state:
        logger.info("[orchestrator] Using saved browser session: %s", session_file)
    else:
        logger.info("[orchestrator] No session file — running as guest")

    sem = asyncio.Semaphore(WORKER_CONCURRENCY)
    log_lock = asyncio.Lock()
    processed_count = 0

    async def _log_locked(msg: str) -> None:
        async with log_lock:
            _log(run, msg, db)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)

        async def _worker(app_id: str) -> bool:
            nonlocal processed_count
            async with sem:
                worker_db = SessionLocal()
                context = await browser.new_context(
                    user_agent=_UA,
                    storage_state=storage_state,
                )
                await context.route("**/*", _block_assets)
                try:
                    app = worker_db.query(Application).filter(Application.id == app_id).first()
                    if not app:
                        await _log_locked(f"[{app_id}] WARNING: application not found in DB — skipping")
                        return False
                    await _process_one(
                        app=app,
                        app_db=worker_db,
                        run=run,
                        context=context,
                        log_fn=_log_locked,
                        profile=profile,
                        profile_path=profile_path,
                        template_path=template_path,
                        sheets=sheets,
                        ws_broadcast=ws_broadcast,
                    )
                    return True
                except Exception as e:
                    try:
                        fail_app = worker_db.query(Application).filter(Application.id == app_id).first()
                        if fail_app:
                            fail_app.status = ApplicationStatus.FAILED
                            fail_app.agent_notes = f"Orchestrator error: {e}"
                            fail_app.updated_at = datetime.now(timezone.utc)
                            worker_db.commit()
                    except Exception:
                        pass
                    await _log_locked(f"[{app_id}] ERROR: {e}")
                    logger.exception("[orchestrator] worker failed app_id=%s", app_id)
                    return False
                finally:
                    await context.close()
                    worker_db.close()

        results = await asyncio.gather(*[_worker(aid) for aid in app_ids], return_exceptions=True)
        await browser.close()

    processed_count = sum(1 for r in results if r is True)
    return processed_count


async def _new_page(context):
    """
    Create a Playwright page that automatically handles new-tab openings.

    Any link or button with target="_blank" (or window.open) triggers a "popup"
    event. We intercept it, close the new tab, and navigate the current page
    there instead — so the browser agent always stays in a single tab regardless
    of how the site opens links.
    """
    page = await context.new_page()

    async def _on_popup(popup):
        await asyncio.sleep(0.5)
        url = popup.url or ""
        if url and url != "about:blank":
            try:
                await popup.close()
            except Exception:
                pass
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                logger.info("[orchestrator] auto-redirect new tab → %s", url[:80])
            except Exception as e:
                logger.warning("[orchestrator] auto-redirect failed: %s", e)
        else:
            try:
                await popup.close()
            except Exception:
                pass

    page.on("popup", _on_popup)
    return page


async def _process_one(
    app: Application,
    app_db,                 # per-worker SQLAlchemy session — Application writes only
    run: AgentRun,
    context,
    log_fn: Callable,       # async callable wrapping _log with lock
    profile: dict,
    profile_path: str,
    template_path: str,
    sheets,
    ws_broadcast,
):
    url = app.job_url
    app_id = app.id
    source = app_db.query(Source).filter(Source.id == app.source_id).first()
    source_type = source.type.value if source else "generic"

    await log_fn(f"[{app_id}] {'═'*55}")
    await log_fn(f"[{app_id}] START  {url}")
    await log_fn(f"[{app_id}] {'═'*55}")

    lf = _get_langfuse()
    lf_top_span = None
    if lf:
        try:
            from langfuse.types import TraceContext
            trace_id = lf.create_trace_id()
            lf_top_span = lf.start_observation(
                trace_context=TraceContext(trace_id=trace_id),
                name="process_application",
                as_type="span",
                metadata={
                    "app_id": str(app_id),
                    "url": url,
                    "source_type": source_type,
                    "run_id": str(run.id),
                },
            )
        except Exception:
            pass

    # ── Phase 0: Indeed flow detection (requests, no browser) ────────────────
    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    pre = {}
    flow_type = "unknown"
    if "indeed.com" in url:
        await log_fn(f"[{app_id}] [Phase 0] Resolving Indeed flow via requests (no browser)...")
        pre = resolve_apply_url(url, session_file)
        flow_type = pre.get("flow_type", "unknown")
        await log_fn(f"[{app_id}] [Phase 0] flow={flow_type}  apply_url={pre.get('application_url','')[:80]}")

    # ── Phase 1: Scrape job details ──────────────────────────────────────────
    await log_fn(f"[{app_id}] [Phase 1] Scraping job details  (flow={flow_type})")

    if flow_type == "smartapply" and pre.get("job_title"):
        await log_fn(f"[{app_id}] [Phase 1] SmartApply — job data already parsed from HTML (0 browser calls)")
        details = {
            "expired": False,
            "job_title": pre["job_title"],
            "company": pre["company"],
            "location": pre["location"],
            "job_description": pre["job_description"],
            "application_url": pre["application_url"],
        }
    else:
        scrape_url = pre.get("application_url") if flow_type == "external" else url
        scrape_url = scrape_url or url
        await log_fn(f"[{app_id}] [Phase 1] Running scraper on: {scrape_url[:80]}")
        await log_fn(f"[{app_id}] [Phase 1] Strategy: pw_get_page_text first → screenshot fallback")
        page = await _new_page(context)
        try:
            scraper = JobScraperAgent(page)
            if lf_top_span is not None:
                scraper.set_langfuse_parent(lf_top_span)
            details = await scraper.scrape(scrape_url)
        except Exception as e:
            app.status = ApplicationStatus.SCRAPE_FAILED
            app.agent_notes = f"Scraper error: {e}"
            app.updated_at = datetime.now(timezone.utc)
            app_db.commit()
            await log_fn(f"[{app_id}] [Phase 1] SCRAPE_FAILED — {e}")
            return
        finally:
            await page.close()

    if details.get("expired"):
        app.status = ApplicationStatus.EXPIRED
        app.job_title = details.get("job_title") or app.job_title
        app.company = details.get("company") or app.company
        app.agent_notes = "Job posting closed — no longer accepting applications"
        app.updated_at = datetime.now(timezone.utc)
        app_db.commit()
        await log_fn(f"[{app_id}] [Phase 1] EXPIRED — skipping cover letter + apply")
        if ws_broadcast:
            await ws_broadcast({"event": "job_expired", "application_id": app_id})
        return

    job_title = details.get("job_title", "").strip()
    company = details.get("company", "").strip()
    if not job_title:
        app.status = ApplicationStatus.SCRAPE_FAILED
        app.agent_notes = "Scraper returned no job title — URL may not be a valid job posting"
        app.updated_at = datetime.now(timezone.utc)
        app_db.commit()
        await log_fn(f"[{app_id}] [Phase 1] SCRAPE_FAILED — no job title at {url}")
        return

    location = details.get("location", "")
    job_description = details.get("job_description", "")
    application_url = details.get("application_url") or pre.get("application_url") or url
    if not job_title:
        job_title = pre.get("job_title", "").strip()
    if not company:
        company = pre.get("company", "").strip()

    app.job_title = job_title
    app.company = company or app.company
    app.location = location or app.location
    app.application_url = application_url
    app.updated_at = datetime.now(timezone.utc)
    app_db.commit()
    await log_fn(f"[{app_id}] [Phase 1] ✓ Scraped: '{job_title}' @ '{company}'  loc='{location}'")
    await log_fn(f"[{app_id}] [Phase 1]   job_url={url[:80]}")
    await log_fn(f"[{app_id}] [Phase 1]   application_url={application_url[:80]}")
    await log_fn(f"[{app_id}] [Phase 1]   description={len(job_description)} chars")

    if ws_broadcast:
        await ws_broadcast({"event": "new_job", "application_id": app_id, "url": url})

    # ── Phase 2: Generate cover letter ───────────────────────────────────────
    await log_fn(f"[{app_id}] [Phase 2] Generating cover letter (1 LLM call — no tool loop)")
    cl_agent = CoverLetterAgent(profile_path, template_path)
    if lf_top_span is not None:
        cl_agent.set_langfuse_parent(lf_top_span)
    cover_letter_path = await cl_agent.generate(app_id, job_title, company, job_description)
    await log_fn(f"[{app_id}] [Phase 2] ✓ Cover letter saved: {cover_letter_path}")

    try:
        from docx import Document
        doc = Document(cover_letter_path)
        cover_letter_text = "\n".join(p.text for p in doc.paragraphs)
    except Exception:
        cover_letter_text = ""

    app.cover_letter_content = cover_letter_text
    app_db.commit()

    # ── Phase 3: Apply ───────────────────────────────────────────────────────
    effective_source_type = "generic" if flow_type == "external" else source_type
    page = await _new_page(context)
    try:
        apply_agent = get_application_agent(effective_source_type, page)
        if lf_top_span is not None:
            apply_agent.set_langfuse_parent(lf_top_span)
        await log_fn(f"[{app_id}] [Phase 3] {apply_agent.__class__.__name__}  flow={flow_type}  submit=False")
        await log_fn(f"[{app_id}] [Phase 3] Strategy: DOM snapshot → batch fill → screenshot at end only")
        await log_fn(f"[{app_id}] [Phase 3] CV:    {os.getenv('RESUME_PATH', 'data/resume.pdf')}")
        await log_fn(f"[{app_id}] [Phase 3] CL:    {cover_letter_path}")
        result = await apply_agent.apply(
            job_url=application_url,
            cover_letter_path=os.path.abspath(cover_letter_path),
            profile=profile,
            submit=False,
            resume_path=os.path.abspath(os.getenv("RESUME_PATH", "data/resume.pdf")),
        )
    finally:
        await page.close()

    status_map = {
        "submitted": ApplicationStatus.MOCK_APPLIED,
        "skipped": ApplicationStatus.SCRAPED,
        "failed": ApplicationStatus.FAILED,
    }
    app.status = status_map.get(result.get("status", "failed"), ApplicationStatus.FAILED)
    app.agent_notes = result.get("reason", "")
    app.updated_at = datetime.now(timezone.utc)
    app_db.commit()
    await log_fn(f"[{app_id}] [Phase 3] ✓ Apply done → status={app.status.value}  reason={app.agent_notes}")
    await log_fn(f"[{app_id}] {'─'*55}")

    if lf_top_span is not None:
        try:
            lf_top_span.update(
                output=app.status.value,
                metadata={
                    "app_id": str(app_id),
                    "url": url,
                    "source_type": source_type,
                    "run_id": str(run.id),
                    "job_title": app.job_title,
                    "company": app.company,
                    "final_status": app.status.value,
                },
            )
            lf_top_span.end()
            lf.flush()
        except Exception:
            pass

    if sheets and source:
        sheets.log_application(_app_to_dict(app, source))

    if ws_broadcast:
        await ws_broadcast({
            "event": "mock_applied",
            "application_id": app_id,
            "status": app.status.value,
        })


# ── Human-approval submit ─────────────────────────────────────────────────────

async def submit_application(app_id: str, ws_broadcast=None) -> dict:
    """Submit an APPROVED application for real."""
    db = SessionLocal()
    try:
        app = db.query(Application).filter(Application.id == app_id).first()
        if not app or app.status != ApplicationStatus.APPROVED:
            return {"error": "Application not found or not in APPROVED state"}

        source = db.query(Source).filter(Source.id == app.source_id).first()
        source_type = source.type.value if source else "generic"
        profile = _load_profile()

        # Find the named cover letter file (Shailendra-Singh-<Position>-<Org>.docx)
        # Fall back to app_id.docx for old records, then regenerate from stored text.
        cover_letter_path = _find_cover_letter(app)
        if not cover_letter_path:
            from tools.filesystem import save_docx
            cover_letter_path = f"data/cover_letters/{app.id}.docx"
            save_docx(app.cover_letter_content or "", cover_letter_path)

        session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
        storage_state = session_file if os.path.exists(session_file) else None
        if storage_state:
            logger.info("[orchestrator] submit using saved session: %s", session_file)
        else:
            logger.warning("[orchestrator] no session file — submitting as guest (likely to be blocked)")

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=False)
            context = await browser.new_context(user_agent=_UA, storage_state=storage_state)
            await context.route("**/*", _block_assets)
            page = await context.new_page()

            try:
                agent = get_application_agent(source_type, page)
                logger.info("[orchestrator] Submitting app_id=%s", app_id)
                result = await agent.apply(
                    job_url=app.job_url,
                    cover_letter_path=os.path.abspath(cover_letter_path),
                    profile=profile,
                    submit=True,
                    resume_path=os.path.abspath(os.getenv("RESUME_PATH", "data/resume.pdf")),
                )
            finally:
                await context.close()
                await browser.close()

        submit_status = result.get("status", "failed")
        if submit_status == "submitted":
            app.status = ApplicationStatus.SUBMITTED
            app.submitted_at = datetime.now(timezone.utc)
        elif submit_status == "skipped":
            # Transient block (Cloudflare, login wall, etc.) — revert so user can retry
            app.status = ApplicationStatus.APPROVED
        else:
            app.status = ApplicationStatus.FAILED

        app.agent_notes = result.get("reason", "")
        app.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("[orchestrator] Submit result app_id=%s → %s", app_id, app.status.value)

        if ws_broadcast:
            await ws_broadcast({
                "event": "submitted",
                "application_id": app_id,
                "success": app.status == ApplicationStatus.SUBMITTED,
            })

        return result
    except Exception as e:
        logger.exception("[orchestrator] submit_application app_id=%s error=%s", app_id, e)
        return {"error": str(e)}
    finally:
        db.close()


# ── Entry points ──────────────────────────────────────────────────────────────

async def _run(label: str, ws_broadcast=None, max_emails: int = 50, max_apps: int = None):
    """Shared execution body for both full and test pipeline runs."""
    logger.info("=" * 60)
    logger.info("%s  (max_emails=%d, max_apps=%s)", label, max_emails, max_apps or "all")
    logger.info("=" * 60)

    db = SessionLocal()
    run = AgentRun()
    db.add(run)
    db.commit()
    _log(run, f"{label} started (run_id={run.id}, max_emails={max_emails}, max_apps={max_apps or 'all'})", db)

    try:
        sources = db.query(Source).filter(Source.is_active == "true").all()
        _log(run, f"Active sources: {len(sources)}", db)

        if not sources:
            _log(run, "No active sources — add a source to begin", db)

        total_found = 0

        # Phase 1: scan sources for new emails (deterministic, no LLM)
        for i, source in enumerate(sources, 1):
            _log(run, f"Scanning source {i}/{len(sources)}: {source.name}", db)
            found = scan_source(source, db, run, max_emails=max_emails)
            total_found += found

        # Phase 2: process SCRAPED applications — only if this run found new jobs
        if total_found == 0:
            run.status = "completed"
            run.jobs_found = 0
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            _log(run, "No new emails found — skipping scrape/apply phase. Nothing to do.", db)
            logger.info("%s DONE — no new emails found, pipeline exited early.", label)
            logger.info("=" * 60)
            return

        processed = await process_applications(db, run, ws_broadcast, max_apps=max_apps)

        run.status = "completed"
        run.jobs_found = total_found
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        _log(run, f"Done — {total_found} new job(s) found, {processed} processed", db)
        logger.info("%s DONE — %d found, %d processed", label, total_found, processed)
        logger.info("=" * 60)

    except Exception as e:
        run.status = "failed"
        run.error_message = str(e)
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("%s FAILED: %s", label, e)
    finally:
        db.close()


async def run_pipeline(ws_broadcast=None):
    """Full production run — scans all emails, processes all SCRAPED apps."""
    await _run("PIPELINE", ws_broadcast=ws_broadcast)


async def run_test_pipeline(max_emails: int = 2, max_apps: int = 2, ws_broadcast=None):
    """
    Capped test run for end-to-end validation.
    Scans at most max_emails alerts and processes at most max_apps applications.
    """
    await _run("TEST-PIPELINE", ws_broadcast=ws_broadcast, max_emails=max_emails, max_apps=max_apps)


def _find_cover_letter(app: Application) -> str | None:
    """Return the cover letter path for an application, or None if not found."""
    import re
    cl_dir = "data/cover_letters"
    if not os.path.isdir(cl_dir):
        return None

    def _slug(*parts):
        out = "-".join(p.strip() for p in parts if p and p.strip())
        out = re.sub(r"[^\w\-]", "-", out)
        return re.sub(r"-{2,}", "-", out).strip("-")

    # Named file: Shailendra-Singh-<Position>-<Org>.docx
    if app.job_title or app.company:
        named = os.path.join(cl_dir, f"{_slug('Shailendra-Singh', app.job_title or '', app.company or '')}.docx")
        if os.path.exists(named):
            return named
    # Old-style: <app_id>.docx
    old = os.path.join(cl_dir, f"{app.id}.docx")
    return old if os.path.exists(old) else None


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
        "agent_notes": app.agent_notes,
    }
