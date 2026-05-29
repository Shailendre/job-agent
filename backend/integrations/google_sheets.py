import os
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

HEADERS = [
    "ID", "Company", "Job Title", "Location", "Source",
    "Job URL", "Status", "Applied At", "Cover Letter",
    "Form Data Summary", "User Feedback", "Retry Count", "Agent Notes"
]


class SheetsLogger:
    def __init__(self, credentials_file: str, sheet_id: str):
        self.credentials_file = credentials_file
        self.sheet_id = sheet_id
        self._client = None
        self._sheet = None

    def _connect(self):
        if self._client:
            return
        creds = Credentials.from_service_account_file(self.credentials_file, scopes=SCOPES)
        self._client = gspread.authorize(creds)
        spreadsheet = self._client.open_by_key(self.sheet_id)
        try:
            self._sheet = spreadsheet.worksheet("Applications")
        except gspread.WorksheetNotFound:
            self._sheet = spreadsheet.add_worksheet("Applications", rows=1000, cols=20)
            self._sheet.append_row(HEADERS)

    def log_application(self, app: dict):
        self._connect()
        form_summary = ""
        if app.get("filled_form_data"):
            items = list(app["filled_form_data"].items())[:5]
            form_summary = ", ".join([f"{k}: {v}" for k, v in items])

        row = [
            app.get("id", ""),
            app.get("company", ""),
            app.get("job_title", ""),
            app.get("location", ""),
            app.get("source_type", ""),
            app.get("job_url", ""),
            app.get("status", ""),
            app.get("submitted_at") or app.get("updated_at") or "",
            (app.get("cover_letter_content") or "")[:500],
            form_summary,
            app.get("user_feedback") or "",
            str(app.get("retry_count", 0)),
            app.get("agent_notes") or "",
        ]
        self._upsert_row(app["id"], row)

    def _upsert_row(self, app_id: str, row: list):
        try:
            cell = self._sheet.find(app_id, in_column=1)
            self._sheet.update(f"A{cell.row}:{chr(64 + len(row))}{cell.row}", [row])
        except gspread.exceptions.CellNotFound:
            self._sheet.append_row(row)
