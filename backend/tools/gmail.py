"""
Gmail tool functions + Anthropic tool definitions.

Each function is a pure operation — auth dependencies are injected
by the calling agent via closures, not as parameters Claude sees.
"""
import base64
import logging
import os
import re

import httplib2
import google_auth_httplib2
import requests as _requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
API_TIMEOUT = 60

INDEED_JOB_URL = re.compile(
    r"https?://(?:(?:www|[a-z]{2})\.)?indeed\.com/(?:viewjob|rc/clk|clk|pagead/clk)[^\s\"'<>&]+",
    re.IGNORECASE,
)
# German match emails use click-tracking URLs that redirect to the real job page
INDEED_CTS_URL = re.compile(
    r"https?://cts\.indeed\.com/v3/[^\s\"'<>&]+",
    re.IGNORECASE,
)
LINKEDIN_JOB_URL = re.compile(
    r"https?://(?:www\.)?linkedin\.com/jobs/view/[^\s\"'<>]+",
    re.IGNORECASE,
)
GENERIC_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)


def _resolve_redirect(url: str, timeout: int = 10) -> str:
    """Follow redirects and return the final URL. Used to resolve cts.indeed.com tracking links."""
    try:
        resp = _requests.get(url, allow_redirects=True, timeout=timeout, stream=True)
        resp.close()
        final = resp.url
        logger.info("[gmail] resolved %s → %s", url[:60], final[:80])
        return final
    except Exception as e:
        logger.warning("[gmail] could not resolve redirect %s: %s", url[:60], e)
        return url


# ── Auth ─────────────────────────────────────────────────────────────────────

def build_gmail_service(credentials_file: str, token_file: str):
    """Authenticate and return an authorised Gmail API service."""
    creds = None
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            logger.info("[gmail] Refreshing access token")
            session = _requests.Session()
            session.timeout = API_TIMEOUT
            creds.refresh(Request(session=session))
        else:
            if not os.path.exists(credentials_file):
                raise FileNotFoundError(f"Credentials not found: {credentials_file}")
            flow = InstalledAppFlow.from_client_secrets_file(credentials_file, SCOPES)
            creds = flow.run_local_server(port=0)

        os.makedirs(os.path.dirname(token_file) or ".", exist_ok=True)
        with open(token_file, "w") as f:
            f.write(creds.to_json())
        logger.info("[gmail] Token saved to %s", token_file)

    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=API_TIMEOUT))
    return build("gmail", "v1", http=http)


# ── Tool functions ────────────────────────────────────────────────────────────

def gmail_search(service, query: str, max_results: int = 50) -> dict:
    """Search Gmail. Returns list of {id, threadId}."""
    try:
        result = service.users().messages().list(
            userId="me", q=query, maxResults=max_results
        ).execute()
        messages = result.get("messages", [])
        logger.info("[gmail_search] query=%r  found=%d", query, len(messages))
        return {"messages": messages, "count": len(messages)}
    except HttpError as e:
        logger.error("[gmail_search] %s", e)
        return {"error": str(e), "messages": [], "count": 0}


def gmail_get_message(service, message_id: str) -> dict:
    """Fetch a full message. Returns subject, sender, date, body_html, body_text."""
    try:
        msg = service.users().messages().get(
            userId="me", id=message_id, format="full"
        ).execute()
        headers = {h["name"]: h["value"] for h in msg["payload"].get("headers", [])}
        body_html, body_text = _extract_body(msg["payload"])
        return {
            "message_id": message_id,
            "subject": headers.get("Subject", ""),
            "sender": headers.get("From", ""),
            "date": headers.get("Date", ""),
            "body_html": body_html,
            "body_text": body_text,
        }
    except HttpError as e:
        logger.error("[gmail_get_message] id=%s  %s", message_id, e)
        return {"error": str(e), "message_id": message_id}


def gmail_extract_urls(body_html: str, body_text: str, source_type: str) -> dict:
    """Extract job URLs from email body, filtered by source type.

    For Indeed: also catches cts.indeed.com tracking links (used in German match emails)
    and resolves them to the canonical viewjob URL via redirect following.
    """
    body = body_html or body_text

    if source_type == "indeed":
        direct_urls = INDEED_JOB_URL.findall(body)
        tracking_urls = INDEED_CTS_URL.findall(body)
        urls = direct_urls + tracking_urls
    elif source_type == "linkedin":
        urls = LINKEDIN_JOB_URL.findall(body)
    else:
        urls = GENERIC_URL.findall(body)

    seen = set()
    cleaned = []
    for url in urls:
        url = url.rstrip(".,;)")

        # Resolve cts.indeed.com tracking links to the real job URL
        if "cts.indeed.com" in url:
            url = _resolve_redirect(url)
            # Strip tracking params after the jk value to get a stable canonical URL
            if "viewjob" in url and "jk=" in url:
                from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
                parsed = urlparse(url)
                jk = parse_qs(parsed.query).get("jk", [""])[0]
                if jk:
                    url = urlunparse(parsed._replace(query=f"jk={jk}"))

        url = url.rstrip(".,;)")
        if url and url not in seen:
            seen.add(url)
            cleaned.append(url)

    logger.info("[gmail_extract_urls] source=%s  direct=%d  tracking=%d  resolved=%d",
                source_type,
                len(direct_urls) if source_type == "indeed" else len(urls),
                len(tracking_urls) if source_type == "indeed" else 0,
                len(cleaned))
    return {"urls": cleaned, "count": len(cleaned)}


def gmail_mark_read(service, message_id: str) -> dict:
    """Remove the UNREAD label from a message."""
    try:
        service.users().messages().modify(
            userId="me",
            id=message_id,
            body={"removeLabelIds": ["UNREAD"]},
        ).execute()
        logger.info("[gmail_mark_read] %s", message_id)
        return {"ok": True}
    except HttpError as e:
        logger.error("[gmail_mark_read] id=%s  %s", message_id, e)
        return {"error": str(e)}


# ── Internal helpers ──────────────────────────────────────────────────────────

def _extract_body(payload: dict) -> tuple[str, str]:
    html, text = "", ""
    if "parts" in payload:
        for part in payload["parts"]:
            mime = part.get("mimeType", "")
            data = part.get("body", {}).get("data", "")
            if mime == "text/html" and data:
                html += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
            elif mime == "text/plain" and data:
                text += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
            elif "parts" in part:
                h, t = _extract_body(part)
                html += h
                text += t
    else:
        data = payload.get("body", {}).get("data", "")
        if data:
            text += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
    return html, text


# ── Anthropic tool definitions ────────────────────────────────────────────────

TOOL_DEFS = [
    {
        "name": "gmail_search",
        "description": "Search Gmail for messages matching a query. Returns a list of message IDs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Gmail search query, e.g. 'from:indeed.com is:unread'"},
                "max_results": {"type": "integer", "description": "Max results to return (default 50)", "default": 50},
            },
            "required": ["query"],
        },
    },
    {
        "name": "gmail_get_message",
        "description": "Fetch the full content of a Gmail message. Returns subject, sender, body HTML and text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message_id": {"type": "string", "description": "Gmail message ID to fetch"},
            },
            "required": ["message_id"],
        },
    },
    {
        "name": "gmail_extract_urls",
        "description": "Extract job URLs from an email body, filtered to the correct pattern for the source type.",
        "input_schema": {
            "type": "object",
            "properties": {
                "body_html": {"type": "string", "description": "HTML body of the email"},
                "body_text": {"type": "string", "description": "Plain text body of the email"},
                "source_type": {"type": "string", "enum": ["indeed", "linkedin", "generic"]},
            },
            "required": ["body_html", "body_text", "source_type"],
        },
    },
    {
        "name": "gmail_mark_read",
        "description": "Mark a Gmail message as read after it has been processed.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
            },
            "required": ["message_id"],
        },
    },
]
