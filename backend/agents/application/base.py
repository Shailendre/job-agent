"""
BaseApplicationAgent — Playwright-driven application submitter.

Subclasses override SYSTEM_PROMPT to describe the specific job board's flow.
The `application_done` terminal tool signals end of the loop.
"""
import logging

from agents.base_agent import BaseAgent
from tools import browser as browser_tools

logger = logging.getLogger(__name__)


class BaseApplicationAgent(BaseAgent):
    SYSTEM_PROMPT = "You are a job application agent."

    def __init__(self, page):
        super().__init__(self.SYSTEM_PROMPT)
        self._page = page

        # Register all browser tools
        for tool_def in browser_tools.TOOL_DEFS:
            name = tool_def["name"]
            fn = getattr(browser_tools, name)
            self.register_tool(
                tool_def,
                lambda _fn=fn, **kwargs: _fn(page, **kwargs),
            )

        # Terminal tool — Claude calls this when the application is complete
        self.register_tool(
            {
                "name": "application_done",
                "description": (
                    "Call this when the job application has been fully submitted "
                    "OR when you decide not to apply. Provide a status and reason."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "status": {
                            "type": "string",
                            "enum": ["submitted", "skipped", "failed"],
                        },
                        "reason": {"type": "string"},
                    },
                    "required": ["status", "reason"],
                },
            },
            self._mark_done,
        )
        self._done_status: dict | None = None

    def _mark_done(self, status: str, reason: str) -> dict:
        self._stop_requested = True
        self._done_status = {"status": status, "reason": reason}
        logger.info("[application_agent] done  status=%s  reason=%s", status, reason)
        return {"ok": True}

    async def apply(
        self,
        job_url: str,
        cover_letter_path: str,
        profile: dict,
        submit: bool = False,
        resume_path: str = "data/resume.pdf",
    ) -> dict:
        """
        Navigate to job_url and fill/submit the application.

        Args:
            job_url: Direct link to the job posting
            cover_letter_path: Absolute path to the generated cover letter .docx
            profile: Candidate profile dict
            submit: If False, fill all fields but stop before final submit
            resume_path: Absolute path to the CV/resume PDF

        Returns:
            {"status": "submitted"|"skipped"|"failed", "reason": str}
        """
        import os
        import calendar as _cal
        from datetime import datetime as _dt

        self._done_status = None
        action = (
            "click the final submit button to complete the application"
            if submit else
            "fill all fields but DO NOT click the final submit button — stop before submitting for human review"
        )

        # Compute "1 month from today" as a real date — no vague strings
        _today = _dt.now()
        _m, _y = (_today.month + 1, _today.year) if _today.month < 12 else (1, _today.year + 1)
        _last = _cal.monthrange(_y, _m)[1]
        _start = _dt(_y, _m, min(_today.day, _last))
        earliest_start = _start.strftime("%d %B %Y")   # e.g. "25 June 2026"
        today_str = _today.strftime("%d %B %Y")

        resume_abs = os.path.abspath(resume_path)
        cover_letter_abs = os.path.abspath(cover_letter_path) if cover_letter_path else ""

        prompt = (
            f"Apply to this job posting.\n\n"
            f"## Today's date\n{today_str}\n\n"
            f"## Job URL\n{job_url}\n\n"
            f"## Candidate profile\n"
            f"  Name:              {profile.get('name', '')}\n"
            f"  Email:             {profile.get('email', '')}\n"
            f"  Phone:             {profile.get('phone', '')}\n"
            f"  Location:          {profile.get('location', '')}\n"
            f"  Current title:     {profile.get('current_title', '')}\n"
            f"  Years experience:  {profile.get('years_of_experience', '')}\n"
            f"  Salary expectation:{profile.get('salary_expectation', '')}\n"
            f"  Notice period:     {profile.get('notice_period', '1 month')}\n"
            f"  Earliest start:    {earliest_start}\n"
            f"  LinkedIn:          {profile.get('linkedin_url', '')}\n"
            f"  Visa / work permit:{profile.get('visa_status', '')}\n"
            f"  Willing to relocate: {profile.get('willing_to_relocate', True)}\n\n"
            f"## Files\n"
            f"  CV / Resume:   {resume_abs}\n"
            f"  Cover letter:  {cover_letter_abs}\n\n"
            f"## Action\n{action}\n\n"
            f"Use the exact date {earliest_start} wherever the form asks for availability, "
            f"start date, or 'Verfügbar ab'. "
            f"Follow the system-prompt instructions carefully. "
            f"Call application_done when finished."
        )

        logger.info(
            "[application_agent] Starting apply  url=%s  submit=%s  agent=%s",
            job_url, submit, self.__class__.__name__,
        )
        await self.run(prompt)

        result = self._done_status or {"status": "failed", "reason": "Agent did not call application_done"}
        logger.info("[application_agent] Result: %s", result)
        return result
