import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Set

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

load_dotenv()

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

from db.database import init_db
from api.applications import router as applications_router
from api.sources import router as sources_router
from api.settings import router as settings_router
from orchestrator import run_pipeline, run_test_pipeline, submit_application

# WebSocket connection manager
class ConnectionManager:
    def __init__(self):
        self.active: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket):
        self.active.discard(ws)

    async def broadcast(self, data: dict):
        disconnected = set()
        for ws in self.active:
            try:
                await ws.send_text(json.dumps(data))
            except Exception:
                disconnected.add(ws)
        self.active -= disconnected


manager = ConnectionManager()
scheduler = AsyncIOScheduler()


async def scheduled_run():
    await run_pipeline(ws_broadcast=manager.broadcast)


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs("data/screenshots", exist_ok=True)
    init_db()

    interval_hours = int(os.getenv("RUN_INTERVAL_HOURS", 2))
    scheduler.add_job(scheduled_run, "interval", hours=interval_hours, id="pipeline")
    scheduler.start()

    yield

    scheduler.shutdown()


app = FastAPI(title="Job Agent API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("FRONTEND_URL", "http://localhost:3000"), "http://localhost:3001"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(applications_router)
app.include_router(sources_router)
app.include_router(settings_router)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


@app.post("/api/pipeline/run")
async def trigger_pipeline():
    """Manually trigger the full pipeline."""
    asyncio.create_task(run_pipeline(ws_broadcast=manager.broadcast))
    return {"status": "pipeline_started"}


@app.post("/api/pipeline/test-run")
async def trigger_test_pipeline(max_emails: int = 2, max_apps: int = 2):
    """
    Trigger a capped test run for end-to-end validation.
    Scans at most max_emails alert emails and processes at most max_apps applications.
    """
    asyncio.create_task(run_test_pipeline(max_emails=max_emails, max_apps=max_apps, ws_broadcast=manager.broadcast))
    return {"status": "test_pipeline_started", "max_emails": max_emails, "max_apps": max_apps}


@app.get("/api/pipeline/status")
def pipeline_status():
    job = scheduler.get_job("pipeline")
    return {
        "next_run": job.next_run_time.isoformat() if job and job.next_run_time else None,
        "interval_hours": int(os.getenv("RUN_INTERVAL_HOURS", 2)),
    }


# ── Browser session ───────────────────────────────────────────────────────────

_session_state: dict = {"status": "idle", "message": ""}  # idle | pending | saved | error


@app.post("/api/browser/session/start")
async def start_browser_session():
    """
    Open a headed Chromium window pointing at Indeed's email/password login.
    Use email + password (NOT 'Sign in with Google' — Google blocks automated browsers).
    Once logged in, call POST /api/browser/session/confirm to save the session.
    """
    if _session_state["status"] == "pending":
        return {"status": "pending", "message": "Login already in progress"}

    asyncio.create_task(_run_browser_login())
    return {
        "status": "pending",
        "message": "Browser opening. Use email/password login — do NOT use 'Sign in with Google'. Call /confirm when done.",
    }


@app.post("/api/browser/session/import-cookies")
async def import_cookies(cookies: list[dict]):
    """
    Alternative to the browser login flow: paste cookies exported from your
    already-logged-in Chrome session directly.

    How to export from Chrome:
      1. Open DevTools (F12) on any indeed.com page
      2. Application → Cookies → https://de.indeed.com
      3. Copy all rows (or use the 'EditThisCookie' / 'Cookie-Editor' extension → Export JSON)
      4. POST that JSON array here

    Cookie format: [{name, value, domain, path, expires, httpOnly, secure, sameSite}, ...]
    """
    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    os.makedirs(os.path.dirname(session_file) or ".", exist_ok=True)

    # Playwright requires sameSite to be exactly "Strict", "Lax", or "None".
    # Cookie-Editor exports values like "no_restriction", "unspecified", lowercase, etc.
    _same_site_map = {
        "no_restriction": "None",
        "unspecified": "Lax",
        "strict": "Strict",
        "lax": "Lax",
        "none": "None",
    }
    normalised = []
    for c in cookies:
        c = dict(c)
        raw = str(c.get("sameSite", "")).lower()
        c["sameSite"] = _same_site_map.get(raw, "Lax")
        normalised.append(c)

    storage_state = {"cookies": normalised, "origins": []}
    with open(session_file, "w") as f:
        import json as _json
        _json.dump(storage_state, f)

    _session_state.update({"status": "saved", "message": f"Imported {len(cookies)} cookies → {session_file}"})
    logger.info("[browser_session] Imported %d cookies from API", len(cookies))
    return {"status": "saved", "cookies_imported": len(cookies)}


@app.get("/api/browser/session/status")
def browser_session_status():
    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    return {
        **{k: v for k, v in _session_state.items() if k != "_context"},
        "session_file": session_file,
        "session_exists": os.path.exists(session_file),
    }


@app.delete("/api/browser/session")
def delete_browser_session():
    """Clear the saved session (forces re-login on next pipeline run)."""
    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    if os.path.exists(session_file):
        os.remove(session_file)
        _session_state.update({"status": "idle", "message": "Session deleted"})
        return {"status": "deleted"}
    return {"status": "not_found"}


async def _run_browser_login():
    from patchright.async_api import async_playwright
    session_file = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
    _session_state.update({"status": "pending", "message": "Browser open — use email/password to log in, then call /confirm"})

    try:
        os.makedirs(os.path.dirname(session_file) or ".", exist_ok=True)
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch(headless=False, channel="chrome")
            except Exception:
                browser = await pw.chromium.launch(headless=False)

            context = await browser.new_context()
            page = await context.new_page()
            # Go directly to email/password form, skip the Google button
            await page.goto("https://secure.indeed.com/auth?hl=de&co=DE")

            _session_state["_context"] = context

            for _ in range(300):
                await asyncio.sleep(1)
                if _session_state["status"] != "pending":
                    break

            if _session_state["status"] == "pending":
                _session_state.update({"status": "error", "message": "Timed out after 5 minutes"})
                await browser.close()
                return

            await context.storage_state(path=session_file)
            await browser.close()
            _session_state.pop("_context", None)
            _session_state.update({"status": "saved", "message": f"Session saved to {session_file}"})
            logger.info("[browser_session] Session saved to %s", session_file)

    except Exception as e:
        _session_state.update({"status": "error", "message": str(e)})
        logger.exception("[browser_session] Login failed: %s", e)


@app.post("/api/browser/session/confirm")
async def confirm_browser_session():
    """Call this after logging in to Indeed in the browser window."""
    if _session_state.get("status") != "pending":
        return {"error": "No login in progress. Call POST /api/browser/session/start first."}
    _session_state["status"] = "confirmed"
    return {"status": "confirmed", "message": "Saving session cookies..."}


@app.get("/health")
def health():
    return {"status": "ok"}
