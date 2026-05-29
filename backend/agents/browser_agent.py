import asyncio
import base64
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

from anthropic import Anthropic
from playwright.async_api import async_playwright, Page, Browser

client = Anthropic()
logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an AI agent that fills out Indeed job applications on behalf of a candidate.
Indeed's "Mit Indeed bewerben" / "Apply with Indeed" flow runs on smartapply.indeed.com and has a progress bar.

=== STEP-BY-STEP INDEED FLOW ===

BEFORE SMARTAPPLY — Job listing page (de.indeed.com or indeed.com):
  Find and click "Mit Indeed bewerben" OR "Apply with Indeed" button to begin.

STEP 1 — CONTACT DETAILS (~11% progress)
  Heading: "Fügen Sie Ihre Kontaktdaten hinzu" (Add your contact details)
  Fields: Vorname* (First name), Nachname* (Last name), E-Mail-Adresse, Telefonnummer* (Phone)
  These are usually pre-filled from the Indeed profile. Verify they are correct.
  Button: "Weiter" → click it.

STEP 2 — ADDRESS (~33% progress)
  Heading: "Überprüfen Sie die Standortangaben" (Verify location details)
  Fields: Land (Country — already set), Postleitzahl (Postal code), Stadt/Bundesstaat (City/State), Anschrift (Address)
  Fill from candidate profile. Postal code and address fields may not be required — if profile has no postal code, leave blank.
  Button: "Weiter" → click it.

STEP 3 — CV / RESUME (~56% progress)
  Heading: "Lebenslauf für den Arbeitgeber hinzufügen" (Add CV for employer)
  The CV should already be uploaded (from Indeed profile). Do NOT re-upload the resume.
  Button: "Weiter" → click it.

STEP 4 — EMPLOYER QUESTIONS (~67% progress)
  Heading: "Bitte beantworten Sie die folgenden Fragen des Arbeitgebers" (Answer employer questions)
  - Email field: verify it's pre-filled
  - Radio buttons like "Sprichst du Deutsch und Englisch?" (Do you speak German and English?) → click "Ja" (Yes)
  - "Datei hochladen" / "Upload file" section (supports PDF, DOC, DOCX):
      This is for the COVER LETTER, not the CV. Use the cover_letter_path provided.
      Click the upload button/input and upload the cover letter file.
  Button: "Weiter" → click it.

STEP 5 — REVIEW PAGE (100% progress)
  Heading: "Review application" or German equivalent
  Progress bar shows 100%. All filled data is shown in a summary.
  Scroll down to find the submit button.
  [MOCK MODE]  → Take screenshot. Mark done_success WITHOUT clicking submit.
  [REAL MODE]  → Click "Submit application" / "Bewerbung einreichen" / "Jetzt bewerben".

SUCCESS PAGE:
  "Ihre Bewerbung wurde gesendet" = Your application has been sent ✅
  "Es wird eine Bestätigungs-E-Mail an [email] gesendet" = Confirmation email will be sent
  → Mark done_success immediately.

=== KEY GERMAN ↔ ENGLISH ===
Weiter = Next/Continue (blue button)
Vorname = First name | Nachname = Last name
Telefonnummer = Phone number | Postleitzahl = Postal code
Stadt = City | Bundesstaat = State | Land = Country
Lebenslauf = CV/Resume | Datei hochladen = Upload file
Ja = Yes | Nein = No | Ändern = Change
Bewerbung einreichen / Jetzt bewerben / Submit application = SUBMIT BUTTON
Ihre Bewerbung wurde gesendet = APPLICATION SENT (success)

=== RESPONSE FORMAT ===
Respond ONLY with a valid JSON object, no markdown, no commentary:
{
  "action": "<action_name>",
  "selector": "<css_selector_or_null>",
  "value": "<value_or_null>",
  "description": "<what you are doing and why>",
  "form_data_collected": {},
  "done": false,
  "success": false,
  "error": null
}

Available actions:
- "click"        → click element (provide selector)
- "fill"         → type into input (provide selector + value)
- "select"       → choose dropdown option (provide selector + value as visible label)
- "upload_file"  → upload file (provide selector + value=absolute_file_path)
- "scroll"       → scroll page (value: "down" or "up")
- "wait"         → pause briefly (value: reason string)
- "screenshot"   → re-assess page state
- "done_success" → finished (submission done or review page reached in mock mode)
- "done_failure" → could not complete (explain in error field)

Rules:
- Prefer selectors using: id, name, aria-label, data-* attributes
- CAPTCHA detected → done_failure with error="CAPTCHA detected - manual intervention required"
- Field already filled correctly → do NOT re-fill it, move on
- Use progress bar % to identify which step you are on
- For cover letter upload: use the cover_letter_path, NOT the resume_path
"""


async def scrape_job_details(url: str) -> dict:
    """
    Visit a job URL and extract title, company, location, and description.
    Used before the apply flow to generate a tailored cover letter.
    """
    logger.info("  [scrape] Visiting job page: %s", url)
    result = {"title": "", "company": "", "location": "", "description": ""}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                locale="de-DE",
            )
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2)

            result["title"] = await page.evaluate("""
                () => {
                    const el = document.querySelector('h1.jobsearch-JobInfoHeader-title, h1[data-jk], h1');
                    return el ? el.innerText.trim().split('\\n')[0] : '';
                }
            """)

            result["company"] = await page.evaluate("""
                () => {
                    const selectors = [
                        '[data-company-name]',
                        '.jobsearch-InlineCompanyRating-companyHeader a',
                        '.jobsearch-JobInfoHeader-subtitle a',
                        '.icl-u-lg-mr--sm a',
                        'div[data-testid="inlineHeader-companyName"] a',
                    ];
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el && el.innerText.trim()) return el.innerText.trim();
                    }
                    return '';
                }
            """)

            result["location"] = await page.evaluate("""
                () => {
                    const selectors = [
                        'div[data-testid="jobsearch-JobInfoHeader-companyLocation"] div',
                        '.jobsearch-JobInfoHeader-subtitle > div:last-child',
                    ];
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el && el.innerText.trim()) return el.innerText.trim();
                    }
                    return '';
                }
            """)

            result["description"] = await page.evaluate("""
                () => {
                    const selectors = [
                        '#jobDescriptionText',
                        '.jobsearch-jobDescriptionText',
                        '[id*="jobDescription"]',
                        'div[data-testid="jobDescriptionText"]',
                    ];
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el && el.innerText.trim()) return el.innerText.trim().slice(0, 3000);
                    }
                    return '';
                }
            """)

            logger.info("  [scrape] title=%r  company=%r  desc_len=%d",
                        result["title"], result["company"], len(result["description"]))
        except Exception as e:
            logger.warning("  [scrape] Failed to extract job details: %s", e)
        finally:
            await browser.close()

    return result


class BrowserAgent:
    def __init__(self, profile: dict, resume_path: str, headless: bool = False):
        self.profile = profile
        self.resume_path = str(Path(resume_path).resolve())
        self.headless = headless
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.form_data_collected = {}
        self.action_history = []

    async def __aenter__(self):
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await self.browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            locale="de-DE",
        )
        self.page = await context.new_page()
        return self

    async def __aexit__(self, *args):
        if self.browser:
            await self.browser.close()
        await self.playwright.stop()

    async def _screenshot_b64(self) -> str:
        screenshot = await self.page.screenshot(type="png", full_page=False)
        return base64.b64encode(screenshot).decode("utf-8")

    async def apply(
        self,
        job_url: str,
        cover_letter: str,
        cover_letter_path: str = "",
        submit_on_review: bool = False,
        feedback: str = "",
        previous_form_data: dict = None,
        screenshots_dir: str = "data/screenshots",
        max_steps: int = 40,
    ) -> dict:
        os.makedirs(screenshots_dir, exist_ok=True)
        cover_letter_path = str(Path(cover_letter_path).resolve()) if cover_letter_path else ""

        logger.info("  [agent] Navigating to: %s", job_url)
        await self.page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)

        messages = []
        step = 0
        last_screenshot_path = None

        while step < max_steps:
            step += 1
            logger.info("  [agent] Step %d/%d", step, max_steps)

            screenshot_b64 = await self._screenshot_b64()
            screenshot_path = f"{screenshots_dir}/step_{step}_{int(time.time())}.png"
            with open(screenshot_path, "wb") as f:
                f.write(base64.b64decode(screenshot_b64))
            last_screenshot_path = screenshot_path

            user_content = self._build_user_message(
                screenshot_b64, cover_letter, cover_letter_path,
                submit_on_review, feedback, previous_form_data, step
            )
            messages.append({"role": "user", "content": user_content})

            response = client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                messages=messages,
            )

            raw_text = response.content[0].text.strip()
            messages.append({"role": "assistant", "content": raw_text})

            try:
                decision = json.loads(raw_text)
            except json.JSONDecodeError:
                json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
                if json_match:
                    decision = json.loads(json_match.group())
                else:
                    logger.warning("  [agent] Step %d: could not parse JSON response", step)
                    break

            logger.info("  [agent] Step %d action=%s | %s",
                        step, decision.get("action"), decision.get("description", "")[:120])

            self.action_history.append(decision)
            if decision.get("form_data_collected"):
                self.form_data_collected.update(decision["form_data_collected"])

            action = decision.get("action", "")

            if action == "done_success":
                logger.info("  [agent] done_success at step %d", step)
                return {
                    "success": True,
                    "form_data": self.form_data_collected,
                    "screenshot_path": last_screenshot_path,
                    "steps": step,
                    "error": None,
                }

            if action == "done_failure":
                logger.warning("  [agent] done_failure at step %d: %s", step, decision.get("error"))
                return {
                    "success": False,
                    "form_data": self.form_data_collected,
                    "screenshot_path": last_screenshot_path,
                    "steps": step,
                    "error": decision.get("error", "Agent could not complete the application"),
                }

            await self._execute_action(decision)
            await asyncio.sleep(1.5)

        return {
            "success": False,
            "form_data": self.form_data_collected,
            "screenshot_path": last_screenshot_path,
            "steps": step,
            "error": "Max steps reached without completing the application",
        }

    def _build_user_message(
        self,
        screenshot_b64: str,
        cover_letter: str,
        cover_letter_path: str,
        submit_on_review: bool,
        feedback: str,
        previous_form_data: dict,
        step: int,
    ) -> list:
        profile_text = json.dumps(self.profile, indent=2)

        history_text = ""
        if self.action_history:
            last = self.action_history[-4:]
            history_text = "\nRecent actions:\n" + "\n".join(
                [f"  step {i+max(1,step-4)}: {a.get('action')} — {a.get('description', '')[:100]}"
                 for i, a in enumerate(last)]
            )

        feedback_text = ""
        if feedback:
            feedback_text = f"\n\nUser feedback to incorporate:\n{feedback}"
            if previous_form_data:
                feedback_text += f"\nPrevious form data:\n{json.dumps(previous_form_data, indent=2)}"

        mode_instruction = (
            "REAL MODE: When you reach the review page (100%), scroll down and CLICK the submit button."
            if submit_on_review else
            "MOCK MODE: When you reach the review page (100%), take a screenshot and call done_success WITHOUT clicking the submit button."
        )

        text = f"""Step {step}: Analyze this screenshot and decide the next action for the Indeed application flow.

MODE: {mode_instruction}

Candidate Profile:
{profile_text}

Cover Letter text (for reference):
{cover_letter[:800]}

Cover letter file path (use this for the "Datei hochladen" / upload file field on employer questions page):
{cover_letter_path or "NOT AVAILABLE"}

Resume file path (use ONLY for explicit resume/CV upload, NOT the employer questions upload):
{self.resume_path}

Form data collected so far: {json.dumps(self.form_data_collected)}
{history_text}{feedback_text}

Look at the screenshot carefully. Identify which step of the Indeed flow you are on (use progress bar %).
What is the current state and what is the single best next action?"""

        return [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": screenshot_b64}},
            {"type": "text", "text": text},
        ]

    async def _execute_action(self, decision: dict):
        action = decision.get("action")
        selector = decision.get("selector")
        value = decision.get("value")

        try:
            if action == "click" and selector:
                await self.page.click(selector, timeout=8000)
            elif action == "fill" and selector and value:
                await self.page.fill(selector, str(value), timeout=8000)
            elif action == "select" and selector and value:
                await self.page.select_option(selector, label=str(value), timeout=8000)
            elif action == "upload_file" and selector and value:
                await self.page.set_input_files(selector, value, timeout=8000)
            elif action == "scroll":
                direction = 1 if value == "down" else -1
                await self.page.evaluate(f"window.scrollBy(0, {direction * 500})")
            elif action == "wait":
                wait_time = 10 if "review" in str(value).lower() else 2
                logger.info("  [agent] Waiting %ds for: %s", wait_time, value)
                await asyncio.sleep(wait_time)
            elif action == "screenshot":
                pass  # fresh screenshot taken at top of next iteration
        except Exception as e:
            logger.warning("  [agent] Action '%s' on selector '%s' failed: %s", action, selector, e)
            self.action_history[-1]["execution_error"] = str(e)


async def mock_apply(
    job_url: str,
    profile: dict,
    resume_path: str,
    cover_letter: str,
    cover_letter_path: str = "",
    feedback: str = "",
    previous_form_data: dict = None,
    screenshots_dir: str = "data/screenshots",
) -> dict:
    """Fill the Indeed application form up to the review page, but do NOT submit."""
    logger.info("[mock_apply] Starting for: %s", job_url)
    async with BrowserAgent(profile, resume_path, headless=True) as agent:
        return await agent.apply(
            job_url=job_url,
            cover_letter=cover_letter,
            cover_letter_path=cover_letter_path,
            submit_on_review=False,
            feedback=feedback,
            previous_form_data=previous_form_data,
            screenshots_dir=screenshots_dir,
        )


async def real_submit(
    job_url: str,
    profile: dict,
    resume_path: str,
    cover_letter: str,
    cover_letter_path: str = "",
    form_data: dict = None,
    screenshots_dir: str = "data/screenshots",
) -> dict:
    """Re-run the full Indeed application flow and actually submit."""
    logger.info("[real_submit] Starting for: %s", job_url)
    async with BrowserAgent(profile, resume_path, headless=True) as agent:
        if form_data:
            agent.form_data_collected = form_data
        return await agent.apply(
            job_url=job_url,
            cover_letter=cover_letter,
            cover_letter_path=cover_letter_path,
            submit_on_review=True,
            screenshots_dir=screenshots_dir,
        )
