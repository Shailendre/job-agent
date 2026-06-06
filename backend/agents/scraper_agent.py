"""
JobScraperAgent — reads a company ATS / careers page and returns structured job details.

Flow (text-first, no screenshots):
  1. pw_goto(url)
  2. pw_get_page_text() — extract title, company, location, description from text
  3. pw_screenshot() only if page text is empty / unreadable (fallback)
  4. return_job_details(...)
"""
import logging

from agents.base_agent import BaseAgent
from tools import browser as browser_tools

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a job scraping agent. You are already on the company's application portal.
Your only job is to read the page and call return_job_details once.

## PRIMARY APPROACH — text only, no screenshots

Step 1 — Navigate
  pw_goto(url)
  LOG: "Navigated to <url>"

Step 2 — Read page text (no screenshot needed)
  pw_get_page_text()
  LOG: "Reading page text to extract job details"

  From the text extract:
    job_title     — the role name / position title
    company       — the hiring organisation
    location      — city / country / remote
    job_description — full description, requirements, responsibilities

  Check for expiry signals in the text:
    "abgelaufen", "no longer accepting", "position filled", "job closed", "not available",
    "Diese Stelle ist nicht mehr verfügbar"
    → If found: return_job_details(expired=true, ...)  immediately.

Step 3 — Get current URL
  pw_get_url() if unsure of the application URL.

Step 4 — Call return_job_details with all extracted fields.

## FALLBACK — screenshot only if page text is empty or clearly broken

If pw_get_page_text returns fewer than 100 characters or an error:
  LOG: "Page text insufficient — falling back to screenshot"
  pw_screenshot()
  Extract what you can from the visual, then call return_job_details.

## Strict rules
- Call return_job_details EXACTLY ONCE.
- Do NOT click any button.
- Do NOT scroll unless the job description is clearly cut off in the text.
- Log every step you take so the engineer can follow what happened.
"""


class JobScraperAgent(BaseAgent):
    def __init__(self, page):
        # Haiku is sufficient for structured extraction — navigate, read text, return fields.
        super().__init__(SYSTEM_PROMPT, model="claude-haiku-4-5-20251001")

        for tool_def in browser_tools.TOOL_DEFS:
            name = tool_def["name"]
            fn = getattr(browser_tools, name)
            self.register_tool(
                tool_def,
                lambda _fn=fn, **kwargs: _fn(page, **kwargs),
            )

        self.register_tool(
            {
                "name": "return_job_details",
                "description": (
                    "Submit the scraped job details. Call this exactly once when done. "
                    "This is the ONLY way to return results."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "expired": {
                            "type": "boolean",
                            "description": "True if the job is closed or no longer accepting applications.",
                        },
                        "job_title": {"type": "string"},
                        "company": {"type": "string"},
                        "location": {"type": "string"},
                        "job_description": {
                            "type": "string",
                            "description": "Full job description text from the destination page.",
                        },
                        "application_url": {
                            "type": "string",
                            "description": (
                                "The URL of the company portal / application form you landed on "
                                "after clicking the apply button. Empty string if you never navigated away."
                            ),
                        },
                    },
                    "required": ["expired", "job_title", "company", "location", "job_description", "application_url"],
                },
            },
            self._collect_result,
        )
        self._result: dict | None = None

    def _collect_result(
        self,
        expired: bool,
        job_title: str,
        company: str,
        location: str,
        job_description: str,
        application_url: str,
    ) -> dict:
        self._stop_requested = True
        self._result = {
            "expired": expired,
            "job_title": job_title,
            "company": company,
            "location": location,
            "job_description": job_description,
            "application_url": application_url,
        }
        logger.info(
            "[scraper_agent] result — expired=%s  title=%r  company=%r  apply_url=%s",
            expired, job_title, company, application_url[:60] if application_url else "",
        )
        return {"ok": True}

    async def scrape(self, url: str) -> dict:
        """Navigate to url, click through to company portal, extract job details."""
        logger.info("[scraper_agent] Scraping %s", url)
        self._result = None

        prompt = (
            f"Scrape this job posting: {url}\n\n"
            "1. pw_goto(url) — navigate to the page.\n"
            "2. pw_get_page_text() — read the page as plain text. "
            "Extract job_title, company, location, job_description from it. "
            "Check for expiry signals ('no longer accepting', 'position filled', etc.).\n"
            "3. pw_get_url() — capture the current URL as application_url.\n"
            "4. return_job_details(...) — call once with what you extracted.\n\n"
            "Do NOT take a screenshot unless pw_get_page_text returns fewer than 100 characters. "
            "Do NOT click any button."
        )

        await self.run(prompt)

        if self._result is None:
            logger.warning("[scraper_agent] return_job_details never called for %s", url)
            return {
                "expired": False,
                "job_title": "",
                "company": "",
                "location": "",
                "job_description": "",
                "application_url": "",
            }

        if self._result.get("expired"):
            logger.info("[scraper_agent] Job expired/blocked: %s", url)

        return self._result
