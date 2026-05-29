"""
Indeed-specific helpers that use requests (not Playwright) to avoid Cloudflare.

Detects two application flows from the viewjob HTML:

  flow_type="external"
    Button: "Weiter zur Bewerbung" / "Apply on company site"
    href:   /applystart?jk=... → follows redirect → company ATS URL
    Action: Playwright goes directly to company ATS (no CF)

  flow_type="smartapply"
    Button: "Mit Indeed bewerben" / "Easy Apply"
    href:   /applyIndeed?... or smartapply.indeed.com/...
    Action: Playwright navigates to SmartApply URL (stays on Indeed)

In both cases we also parse job_title, company, location, and job_description
from the viewjob HTML so the scraper agent is only needed for external flows.
"""
import json
import logging
import os
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://de.indeed.com/",
}


class _IndeedPageParser(HTMLParser):
    """
    Parses an Indeed viewjob HTML page and extracts:
      - apply button href + type (external vs smartapply)
      - job_title, company, location, job_description
    """
    def __init__(self):
        super().__init__()
        self.apply_href: str = ""
        self.flow_type: str = "unknown"   # "external" | "smartapply" | "unknown"
        self.job_title: str = ""
        self.company: str = ""
        self.location: str = ""
        self._desc_chunks: list[str] = []
        self._depth = 0             # nesting depth inside description div
        self._in_desc = False
        self._in_title = False
        self._in_company = False
        self._in_location = False

    # ── Button detection ───────────────────────────────────────────────────────

    def _classify_href(self, href: str) -> str:
        """Return "external", "smartapply", or "" for an apply button href."""
        if not href:
            return ""
        h = href.lower()
        if "applystart" in h:
            return "external"
        if "applyindeed" in h or "smartapply" in h or "indeedapply" in h:
            return "smartapply"
        return ""

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        classes = d.get("class", "")
        data_testid = d.get("data-testid", "")
        aria = d.get("aria-label", "").lower()

        # ── Apply button (<button> or <a> with buttontype/aria-label) ──
        if not self.apply_href and tag in ("button", "a"):
            href = d.get("href", "").replace("&amp;", "&")
            flow = self._classify_href(href)
            if flow:
                self.apply_href = href
                self.flow_type = flow
            elif d.get("buttontype") == "primary" and href:
                # primary button with unknown href — likely external
                self.apply_href = href
                self.flow_type = "external"

        # ── Job title <h1> ──
        if tag == "h1" and not self.job_title:
            if "jobsearch" in classes or "job-title" in classes or "jobtitle" in classes:
                self._in_title = True

        # ── Company <a data-testid="inlineHeader-companyName"> ──
        if tag == "a" and not self.company:
            if data_testid == "inlineHeader-companyName":
                self._in_company = True

        # ── Location <div data-testid="inlineHeader-companyLocation"> ──
        if tag == "div" and not self.location:
            if data_testid == "inlineHeader-companyLocation":
                self._in_location = True

        # ── Job description div ──
        if tag == "div" and not self._in_desc:
            if (
                "jobDescriptionText" in classes
                or "jobsearch-jobDescriptionText" in classes
                or data_testid == "jobsearch-jobDescriptionText"
            ):
                self._in_desc = True
                self._depth = 1
        elif self._in_desc:
            self._depth += 1

    def handle_data(self, data):
        text = data.strip()
        if not text:
            return
        if self._in_title:
            self.job_title = text
            self._in_title = False
        if self._in_company:
            self.company = text
            self._in_company = False
        if self._in_location:
            self.location = text
            self._in_location = False
        if self._in_desc:
            self._desc_chunks.append(text)

    def handle_endtag(self, tag):
        if tag == "h1":
            self._in_title = False
        if tag == "a":
            self._in_company = False
        if tag == "div":
            self._in_location = False
            if self._in_desc:
                self._depth -= 1
                if self._depth <= 0:
                    self._in_desc = False

    @property
    def job_description(self) -> str:
        return "\n".join(self._desc_chunks)


def _load_cookies(session_file: str) -> dict:
    if not os.path.exists(session_file):
        return {}
    try:
        with open(session_file) as f:
            data = json.load(f)
        return {c["name"]: c["value"] for c in data.get("cookies", [])}
    except Exception as e:
        logger.warning("[indeed_helper] Could not load cookies: %s", e)
        return {}


def resolve_apply_url(job_url: str, session_file: str) -> dict:
    """
    Fetch the Indeed viewjob page with requests and return:
      {
        "flow_type":       "external" | "smartapply" | "unknown",
        "application_url": "<company ATS URL or SmartApply URL>",
        "job_title":       "...",
        "company":         "...",
        "location":        "...",
        "job_description": "...",   # populated for smartapply; empty for external (scraper fills it)
      }
    Returns all-empty dict on failure — caller falls back to Playwright.
    """
    empty = {
        "flow_type": "unknown",
        "application_url": "",
        "job_title": "",
        "company": "",
        "location": "",
        "job_description": "",
    }

    cookies = _load_cookies(session_file)

    try:
        resp = requests.get(job_url, headers=_HEADERS, cookies=cookies, timeout=15, allow_redirects=True)
        logger.info("[indeed_helper] fetched %s → status=%d", job_url[:70], resp.status_code)

        if resp.status_code != 200:
            logger.warning("[indeed_helper] non-200 status %d", resp.status_code)
            return empty

        parser = _IndeedPageParser()
        parser.feed(resp.text)

        # Regex fallback if parser missed the button
        if not parser.apply_href:
            for pattern, flow in [
                (r'href=["\']([^"\']*applystart[^"\']*)["\']', "external"),
                (r'href=["\']([^"\']*applyIndeed[^"\']*)["\']', "smartapply"),
                (r'href=["\']([^"\']*smartapply\.indeed[^"\']*)["\']', "smartapply"),
            ]:
                m = re.search(pattern, resp.text, re.IGNORECASE)
                if m:
                    parser.apply_href = m.group(1).replace("&amp;", "&")
                    parser.flow_type = flow
                    break

        result = {
            "flow_type": parser.flow_type,
            "application_url": "",
            "job_title": parser.job_title,
            "company": parser.company,
            "location": parser.location,
            "job_description": parser.job_description,
        }

        if not parser.apply_href:
            logger.warning("[indeed_helper] no apply button found in %s", job_url[:70])
            return result

        apply_href = parser.apply_href.replace("&amp;", "&")
        if apply_href.startswith("/"):
            apply_href = urljoin("https://de.indeed.com", apply_href)

        if parser.flow_type == "external":
            # Follow the applystart redirect to get the real company ATS URL
            redir = requests.get(apply_href, headers=_HEADERS, cookies=cookies, timeout=15, allow_redirects=True)
            redir.close()
            result["application_url"] = redir.url
            logger.info("[indeed_helper] external → %s", result["application_url"][:80])

        elif parser.flow_type == "smartapply":
            # Use the SmartApply URL as-is (Playwright will navigate there)
            result["application_url"] = apply_href
            logger.info("[indeed_helper] smartapply → %s", apply_href[:80])

    except Exception as e:
        logger.warning("[indeed_helper] resolve_apply_url failed: %s", e)
        return empty

    return result
