"""
Indeed email parser.

Handles two email formats:
  - Regular alerts (alert@indeed.com): multiple jobs, direct viewjob/rc/clk links
  - German match emails (donotreply@match.indeed.com): single job, cts.indeed.com tracking link

For match emails the ONLY link we want is the "Job anzeigen" / "View job" CTA button.
It is identified by aria-label="View {title} job" on the <a> tag — all other
cts.indeed.com links (feedback, unsubscribe, support) are discarded.
"""
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlparse, parse_qs, urlunparse

import requests

from agents.email_parsers.base import BaseEmailParser

logger = logging.getLogger(__name__)

# Regular alert emails: direct job links in the HTML body
_DIRECT = re.compile(
    r"https?://(?:(?:www|[a-z]{2})\.)?indeed\.com/(?:viewjob|rc/clk|clk|pagead/clk)[^\s\"'<>&]+",
    re.IGNORECASE,
)


class _ViewJobLinkParser(HTMLParser):
    """
    Extracts only the 'View job' / 'Job anzeigen' CTA button href.

    Indeed match emails have many cts.indeed.com links (feedback, unsubscribe, etc.).
    The job CTA is the only <a> whose aria-label ends with ' job' (case-insensitive),
    e.g. aria-label="View Senior Developer job".
    """
    def __init__(self):
        super().__init__()
        self.job_urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attrs_dict = dict(attrs)
        href = attrs_dict.get("href", "")
        aria = attrs_dict.get("aria-label", "").strip().lower()
        if "cts.indeed.com" in href and aria.endswith(" job"):
            self.job_urls.append(href)


class IndeedEmailParser(BaseEmailParser):
    SEARCH_QUERY = "is:unread from:indeed.com OR from:match.indeed.com"

    def extract_urls(self, body_html: str, body_text: str) -> list[str]:
        seen, result = set(), []

        # 1. Direct job links (regular alert emails)
        for url in _DIRECT.findall(body_html or body_text):
            url = self._normalise(url.rstrip(".,;)"))
            if url and url not in seen:
                seen.add(url)
                result.append(url)

        # 2. CTA button only (German match emails) — parse HTML, don't regex-blast
        if body_html:
            parser = _ViewJobLinkParser()
            parser.feed(body_html)
            for url in parser.job_urls:
                resolved = self._resolve(url)
                normalised = self._normalise(resolved)
                if normalised and normalised not in seen:
                    seen.add(normalised)
                    result.append(normalised)

        logger.info("[indeed_parser] found %d job URL(s)", len(result))
        return result

    def _resolve(self, url: str) -> str:
        """Follow cts.indeed.com redirect to the real job URL."""
        try:
            resp = requests.get(url, allow_redirects=True, timeout=10, stream=True)
            resp.close()
            logger.info("[indeed_parser] resolved %s → %s", url[:60], resp.url[:80])
            return resp.url
        except Exception as e:
            logger.warning("[indeed_parser] could not resolve %s: %s", url[:60], e)
            return url

    def _normalise(self, url: str) -> str:
        """
        Normalise any Indeed URL with jk= to: https://de.indeed.com/viewjob?jk=<id>
        URLs without jk= (tracking redirects, ad clicks, etc.) are discarded → return "".
        """
        try:
            jk = parse_qs(urlparse(url).query).get("jk", [""])[0]
            if jk:
                return f"https://de.indeed.com/viewjob?jk={jk}"
        except Exception:
            pass
        return ""
