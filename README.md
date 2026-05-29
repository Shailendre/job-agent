# Job Agent

Autonomous job application agent — reads email alerts, fills applications with AI, and lets you review + submit with human approval.

## Quick Start

```bash
# 1. Copy and fill in your API keys
cp .env.example .env

# 2. Start everything
./start.sh
```

Open http://localhost:3000

---

## Setup Checklist

### 1. Anthropic API Key
Add to `.env`:
```
ANTHROPIC_API_KEY=sk-ant-...
```

### 2. Gmail API Credentials (per account)

1. Go to https://console.cloud.google.com
2. Create a project → Enable **Gmail API**
3. Go to **Credentials** → Create **OAuth 2.0 Client ID** → Desktop App
4. Download the JSON → save as `data/gmail_indeed_credentials.json` (or linkedin variant)
5. Add the source in the app — first run opens a browser for OAuth login

### 3. Google Sheets (for logging)

1. Create a Google Sheet → copy its ID from the URL
2. Go to Google Cloud Console → Create a **Service Account**
3. Download the JSON key → save as `data/sheets_credentials.json`
4. Share the Google Sheet with the service account email
5. Add `GOOGLE_SHEETS_ID=your_sheet_id` to `.env`

### 4. Upload your documents

Go to **Settings** in the app:
- Upload your **resume** (PDF)
- Upload your **cover letter template** (.docx or .txt)
- Fill in your **profile** details

---

## How It Works

1. **Scheduler** runs every X hours (configurable in `.env` via `RUN_INTERVAL_HOURS`)
2. **Email Reader** fetches unread job alert emails from each Gmail source
3. **Browser Agent** (Claude + Playwright) navigates to each job URL and fills the application form
4. **Cover Letter Agent** tailors your template for each job
5. Applications land in **Pending Review** — you review, give feedback, approve, or reject
6. When you're ready, submit individually or bulk-submit all approved applications
7. Every application is logged to your **Google Sheet**

## Manual trigger

Hit **Run Now** in the sidebar at any time.

---

## Notes

- The browser agent does **not** submit forms during mock apply — it only fills them
- Actual submission only happens after you explicitly approve and hit Submit
- CAPTCHAs will cause the agent to fail gracefully — the application will show as "Failed" with a note
- LinkedIn automation may trigger their bot detection — use only the email path for LinkedIn alerts
