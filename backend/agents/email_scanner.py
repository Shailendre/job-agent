"""
EmailScanner — deterministic Gmail scanner, no LLM.

Fixed pipeline per source:
  gmail_search → gmail_get_message → parser.extract_urls
  → db_url_exists → db_create_application → gmail_mark_read

URL extraction is delegated to a source-specific EmailParser so each
job board's link format is handled independently.
"""
import logging
import os

from tools.gmail import gmail_search, gmail_get_message, gmail_mark_read
from tools.database import db_url_exists, db_create_application, db_update_application, db_log
from agents.email_parsers import get_parser

logger = logging.getLogger(__name__)


def _title_from_subject(subject: str) -> str:
    """
    Best-effort extraction of a job title from an email subject line.

    Common Indeed subject formats:
      "(Senior) Java Developer (m/w/d) - München | Indeed Jobsuche"
      "Neue Jobs passend zu Ihrem Profil: Python Engineer"
      "Job-Empfehlung: Backend Developer bei Acme GmbH"
      "Your job alert: Software Engineer jobs in Berlin"
    """
    import re
    s = subject.strip()
    # Strip common suffixes
    for suffix in [" | Indeed Jobsuche", " | Indeed", " - Indeed", " | LinkedIn"]:
        if suffix.lower() in s.lower():
            s = s[: s.lower().index(suffix.lower())]
    # Strip common prefixes
    for prefix in [
        "Neue Jobs passend zu Ihrem Profil: ",
        "Neue Jobs für ",
        "Job-Empfehlung: ",
        "Your job alert: ",
        "Jobs matching: ",
        "New jobs for ",
    ]:
        if s.lower().startswith(prefix.lower()):
            s = s[len(prefix):]
    # Drop location suffix "... - <City>"
    s = re.sub(r"\s*[-–]\s*\w[\w\s]+$", "", s).strip()
    return s or subject


def _mark_emails_read() -> bool:
    return os.getenv("MARK_EMAILS_READ", "true").lower() == "true"


class EmailScanner:
    def __init__(self, gmail_service, db, source: dict, run_id: str):
        self._service = gmail_service
        self._db = db
        self._source = source
        self._run_id = run_id

    def _log(self, message: str) -> None:
        db_log(self._db, self._run_id, message)

    def scan(self, max_emails: int = 50) -> int:
        """
        Scan Gmail for unread job alert emails and save new URLs to the DB.
        Always fetches the latest max_emails emails (Gmail returns newest first).
        Returns the number of new applications created.
        """
        source_id = self._source["id"]
        source_type = self._source["type"]
        source_name = self._source["name"]

        parser = get_parser(source_type)

        # Append a lookback window so stale unread emails are never picked up.
        # EMAIL_LOOKBACK_DAYS defaults to 30; set to a lower value for testing.
        lookback_days = int(os.getenv("EMAIL_LOOKBACK_DAYS", "30"))
        query = f"{parser.SEARCH_QUERY} newer_than:{lookback_days}d"
        self._log(f"[{source_name}] Searching Gmail (latest {max_emails}, last {lookback_days}d): {query!r}")

        result = gmail_search(self._service, query, max_results=max_emails)
        messages = result.get("messages", [])
        self._log(f"[{source_name}] Found {len(messages)} email(s) — processing newest first")

        new_apps = 0

        for i, msg in enumerate(messages, 1):
            message_id = msg["id"]
            self._log(f"[{source_name}] Processing email {i}/{len(messages)} (id={message_id})")

            # Fetch full message
            email = gmail_get_message(self._service, message_id)
            if "error" in email:
                self._log(f"[{source_name}] Failed to fetch message {message_id}: {email['error']}")
                continue

            subject = email.get("subject", "")
            sender = email.get("sender", "")
            self._log(f"[{source_name}] From: {sender} | Subject: {subject[:80]}")

            # Extract job URLs using the source-specific parser
            urls = parser.extract_urls(
                body_html=email.get("body_html", ""),
                body_text=email.get("body_text", ""),
            )
            self._log(f"[{source_name}] Extracted {len(urls)} URL(s)")

            if not urls:
                self._log(f"[{source_name}] No job URLs found — skipping")
                gmail_mark_read(self._service, message_id)
                continue

            # Save new URLs
            # In testing mode (MARK_EMAILS_READ=false) skip dedup so the same
            # email can be reprocessed end-to-end on every test run
            testing_mode = not _mark_emails_read()

            for url in urls:
                if not testing_mode and db_url_exists(self._db, url).get("exists", False):
                    self._log(f"[{source_name}] Already in DB (skipping): {url[:80]}")
                    continue

                result = db_create_application(self._db, {
                    "source_id": source_id,
                    "job_url": url,
                    "email_subject": subject,
                    "job_title": _title_from_subject(subject),
                })
                app_id = result.get("app_id")
                if result.get("duplicate"):
                    if testing_mode:
                        # Reset to SCRAPED so orchestrator re-processes it this run
                        db_update_application(self._db, app_id, {"status": "scraped"})
                        self._log(f"[{source_name}] Testing mode — reset app {app_id[:8]} to SCRAPED: {url[:80]}")
                        new_apps += 1
                    else:
                        self._log(f"[{source_name}] Duplicate URL (already in DB): {url[:80]}")
                    continue
                self._log(f"[{source_name}] Saved new app app_id={app_id} url={url[:80]}")
                new_apps += 1

            # Mark processed (skipped when MARK_EMAILS_READ=false for testing)
            if _mark_emails_read():
                gmail_mark_read(self._service, message_id)
                self._log(f"[{source_name}] Marked email {message_id} as read")
            else:
                self._log(f"[{source_name}] MARK_EMAILS_READ=false — email {message_id} left unread")

        self._log(f"[{source_name}] Scan done — {new_apps} new application(s)")
        return new_apps
