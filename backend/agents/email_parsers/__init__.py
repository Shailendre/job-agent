"""
Email parser registry.

To add a new source:
  1. Create agents/email_parsers/<source>.py extending BaseEmailParser
  2. Register it in PARSERS below — no other file changes needed.
"""
from agents.email_parsers.base import BaseEmailParser
from agents.email_parsers.indeed import IndeedEmailParser
from agents.email_parsers.linkedin import LinkedInEmailParser

PARSERS: dict[str, type[BaseEmailParser]] = {
    "indeed": IndeedEmailParser,
    "linkedin": LinkedInEmailParser,
}


def get_parser(source_type: str) -> BaseEmailParser:
    cls = PARSERS.get(source_type)
    if cls is None:
        raise ValueError(
            f"No email parser for source_type={source_type!r}. "
            f"Available: {list(PARSERS)}"
        )
    return cls()
