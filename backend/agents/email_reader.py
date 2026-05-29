import logging
import os
import base64
import re
from typing import Optional
import httplib2
import requests as _requests
import google_auth_httplib2
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

API_TIMEOUT = 60  # seconds

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

INDEED_SENDER_PATTERNS = ["jobalerts@indeed.com", "alert@indeed.com", "noreply@indeed.com", "donotreply@match.indeed.com"]
LINKEDIN_SENDER_PATTERNS = ["jobs-noreply@linkedin.com", "jobalerts@linkedin.com"]

URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
INDEED_JOB_URL = re.compile(
    r"https?://(?:(?:www|[a-z]{2})\.)?indeed\.com/(?:viewjob|rc/clk)[^\s\"'<>]+",
    re.IGNORECASE
)
LINKEDIN_JOB_URL = re.compile(r"https?://(?:www\.)?linkedin\.com/jobs/view/[^\s\"'<>]+", re.IGNORECASE)


class GmailReader:
    def __init__(self, credentials_file: str, token_file: str, source_type: str):
        self.credentials_file = credentials_file
        self.token_file = token_file
        self.source_type = source_type
        self.service = None

    def authenticate(self) -> bool:
        logger.info("  [auth] Starting Gmail authentication")
        logger.info("  [auth] Token file path : %s", self.token_file)
        logger.info("  [auth] Credentials file: %s", self.credentials_file)

        creds = None
        if os.path.exists(self.token_file):
            logger.info("  [auth] Token file found — loading saved credentials")
            creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)
            logger.info("  [auth] Credentials loaded. valid=%s expired=%s has_refresh=%s",
                        creds.valid, creds.expired, bool(creds.refresh_token))
        else:
            logger.warning("  [auth] Token file NOT found at: %s", self.token_file)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                logger.info("  [auth] Access token expired — refreshing with refresh token")
                session = _requests.Session()
                session.timeout = API_TIMEOUT
                creds.refresh(Request(session=session))
                logger.info("  [auth] Token refreshed successfully")
                with open(self.token_file, "w") as token:
                    token.write(creds.to_json())
                logger.info("  [auth] Updated token saved to: %s", self.token_file)
            else:
                logger.info("  [auth] No valid token — starting OAuth browser flow")
                if not os.path.exists(self.credentials_file):
                    raise FileNotFoundError(
                        f"Gmail credentials file not found: {self.credentials_file}. "
                        "Download it from Google Cloud Console."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(self.credentials_file, SCOPES)
                creds = flow.run_local_server(port=0)
                logger.info("  [auth] OAuth flow completed")
                os.makedirs(os.path.dirname(self.token_file) or ".", exist_ok=True)
                with open(self.token_file, "w") as token:
                    token.write(creds.to_json())
                logger.info("  [auth] New token saved to: %s", self.token_file)
        else:
            logger.info("  [auth] Credentials are valid — no refresh needed")

        logger.info("  [auth] Building Gmail API service client (timeout=%ds)", API_TIMEOUT)
        http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=API_TIMEOUT))
        self.service = build("gmail", "v1", http=http)
        logger.info("  [auth] Gmail service ready")
        return True

    def fetch_job_emails(self, max_results: int = 50) -> list[dict]:
        if not self.service:
            self.authenticate()

        query = self._build_query()
        logger.info("  [fetch] Gmail query: %s", query)
        logger.info("  [fetch] Max results: %d", max_results)

        try:
            result = self.service.users().messages().list(
                userId="me", q=query, maxResults=max_results
            ).execute()
        except HttpError as e:
            raise RuntimeError(f"Gmail API error: {e}")

        messages = result.get("messages", [])
        logger.info("  [fetch] Gmail returned %d raw message(s) matching query", len(messages))

        if not messages:
            logger.info("  [fetch] No unread job emails found — inbox is empty for this query")
            return []

        emails = []
        for i, msg in enumerate(messages, 1):
            logger.info("  [fetch] Parsing message %d/%d  id=%s", i, len(messages), msg["id"])
            email_data = self._parse_email(msg["id"])
            if email_data:
                logger.info("  [fetch]   Subject : %s", email_data["subject"])
                logger.info("  [fetch]   From    : %s", email_data["sender"])
                logger.info("  [fetch]   Job URLs: %d found", len(email_data["job_urls"]))
                for url in email_data["job_urls"]:
                    logger.info("  [fetch]     -> %s", url)
                emails.append(email_data)
            else:
                logger.info("  [fetch]   Skipped — no job URLs extracted from this message")

        logger.info("  [fetch] Parsed %d email(s) with job links out of %d total", len(emails), len(messages))
        return emails

    def _build_query(self) -> str:
        if self.source_type == "indeed":
            return "from:(jobalerts@indeed.com OR alert@indeed.com OR donotreply@match.indeed.com) is:unread"
        elif self.source_type == "linkedin":
            return "from:(jobs-noreply@linkedin.com OR jobalerts@linkedin.com) is:unread"
        return "subject:(job alert) is:unread"

    def _parse_email(self, message_id: str) -> Optional[dict]:
        try:
            msg = self.service.users().messages().get(
                userId="me", id=message_id, format="full"
            ).execute()
        except HttpError as e:
            logger.warning("  [parse] Failed to fetch message %s: %s", message_id, e)
            return None

        headers = {h["name"]: h["value"] for h in msg["payload"].get("headers", [])}
        subject = headers.get("Subject", "")
        sender = headers.get("From", "")
        date_str = headers.get("Date", "")

        body = self._extract_body(msg["payload"])
        logger.debug("  [parse] Body length: %d chars", len(body))

        job_links = self._extract_job_urls(body)

        if not job_links:
            logger.info("  [parse] No job URLs matched in message from: %s | subject: %s", sender, subject)
            return None

        return {
            "message_id": message_id,
            "subject": subject,
            "sender": sender,
            "date": date_str,
            "job_urls": job_links,
            "body_preview": body[:500] if body else "",
        }

    def _extract_body(self, payload: dict) -> str:
        body = ""
        if "parts" in payload:
            for part in payload["parts"]:
                if part.get("mimeType") == "text/html":
                    data = part.get("body", {}).get("data", "")
                    if data:
                        body += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
                elif part.get("mimeType") == "text/plain":
                    data = part.get("body", {}).get("data", "")
                    if data:
                        body += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
                elif "parts" in part:
                    body += self._extract_body(part)
        else:
            data = payload.get("body", {}).get("data", "")
            if data:
                body += base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
        return body

    def _extract_job_urls(self, body: str) -> list[str]:
        if self.source_type == "indeed":
            urls = INDEED_JOB_URL.findall(body)
        elif self.source_type == "linkedin":
            urls = LINKEDIN_JOB_URL.findall(body)
        else:
            urls = URL_PATTERN.findall(body)

        cleaned = []
        for url in urls:
            url = url.rstrip(".,;)")
            if url not in cleaned:
                cleaned.append(url)
        return cleaned

    def mark_as_read(self, message_id: str):
        if self.service:
            logger.info("  [mark-read] Marking message %s as read", message_id)
            self.service.users().messages().modify(
                userId="me",
                id=message_id,
                body={"removeLabelIds": ["UNREAD"]}
            ).execute()
            logger.info("  [mark-read] Done")
