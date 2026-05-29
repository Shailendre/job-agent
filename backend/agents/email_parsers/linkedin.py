"""
LinkedIn email parser.

LinkedIn job alert emails (from jobalerts-noreply@linkedin.com) contain
multiple jobs per email. URLs appear in two forms:
  - Direct:   https://www.linkedin.com/jobs/view/XXXXXXXXX
  - Tracking: https://www.linkedin.com/comm/jobs/view/XXXXXXXXX
              https://lnkd.in/<short>  (shortened, resolves to /jobs/view/)

Canonical form: https://www.linkedin.com/jobs/view/<job_id>
"""
import logging
import re
from urllib.parse import urlparse, urlunparse

import requests

from agents.email_parsers.base import BaseEmailParser

logger = logging.getLogger(__name__)

_DIRECT = re.compile(
    r"https?://(?:www\.)?linkedin\.com/jobs/view/(\d+)[^\s\"'<>&]*",
    re.IGNORECASE,
)
_COMM = re.compile(
    r"https?://(?:www\.)?linkedin\.com/comm/jobs/view/(\d+)[^\s\"'<>&]*",
    re.IGNORECASE,
)
_SHORT = re.compile(
    r"https?://lnkd\.in/[^\s\"'<>&]+",
    re.IGNORECASE,
)


class LinkedInEmailParser(BaseEmailParser):
    SEARCH_QUERY = 'is:unread from:linkedin.com subject:"job alert"'

    def extract_urls(self, body_html: str, body_text: str) -> list[str]:
        body = body_html or body_text
        seen, result = set(), []

        # Direct and /comm/ links — normalise to canonical /jobs/view/<id>
        for pattern in (_DIRECT, _COMM):
            for match in pattern.finditer(body):
                job_id = match.group(1)
                url = f"https://www.linkedin.com/jobs/view/{job_id}"
                if url not in seen:
                    seen.add(url)
                    result.append(url)

        # Shortened lnkd.in links — resolve and extract job ID
        for match in _SHORT.finditer(body):
            short_url = match.group(0).rstrip(".,;)")
            resolved = self._resolve(short_url)
            # Extract job ID from resolved URL
            for pattern in (_DIRECT, _COMM):
                m = pattern.match(resolved)
                if m:
                    job_id = m.group(1)
                    url = f"https://www.linkedin.com/jobs/view/{job_id}"
                    if url not in seen:
                        seen.add(url)
                        result.append(url)
                    break

        logger.info("[linkedin_parser] found %d job URL(s)", len(result))
        return result

    def _resolve(self, url: str) -> str:
        try:
            resp = requests.get(url, allow_redirects=True, timeout=10, stream=True)
            resp.close()
            logger.info("[linkedin_parser] resolved %s → %s", url, resp.url[:80])
            return resp.url
        except Exception as e:
            logger.warning("[linkedin_parser] could not resolve %s: %s", url, e)
            return url
