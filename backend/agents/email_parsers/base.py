"""Base class for source-specific email parsers."""


class BaseEmailParser:
    # Gmail search query for this source's alert emails
    SEARCH_QUERY: str = "is:unread"

    def extract_urls(self, body_html: str, body_text: str) -> list[str]:
        """
        Extract and normalise job URLs from an email body.
        Returns a deduplicated list of canonical job URLs.
        """
        raise NotImplementedError
