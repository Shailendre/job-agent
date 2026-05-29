"""
One-time script: log into Indeed in a headed browser, save the session.

Run from the backend/ directory:
    python3 scripts/save_indeed_session.py

The saved session (data/indeed_session.json) is automatically picked up
by the orchestrator on every subsequent pipeline run.

Sessions typically last 30 days. Re-run this script when the pipeline
starts hitting Indeed login walls again.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from dotenv import load_dotenv
from playwright.async_api import async_playwright

load_dotenv()

OUTPUT = os.getenv("BROWSER_SESSION_FILE", "data/indeed_session.json")
LOGIN_URL = "https://de.indeed.com/account/login"


async def main():
    os.makedirs(os.path.dirname(OUTPUT) or ".", exist_ok=True)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        print(f"\nOpening Indeed login page: {LOGIN_URL}")
        await page.goto(LOGIN_URL)

        print("\n→ Log in to your Indeed account in the browser window.")
        print("→ Complete any verification steps if prompted.")
        print("→ Once you are fully logged in and see your Indeed home page,")
        print("  come back here and press Enter.\n")
        input("Press Enter when logged in...")

        await context.storage_state(path=OUTPUT)
        print(f"\n✓ Session saved to {OUTPUT}")
        print("  The pipeline will now use this session automatically.\n")

        await browser.close()


asyncio.run(main())
