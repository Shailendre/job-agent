from agents.application.indeed import IndeedApplicationAgent
from agents.application.linkedin import LinkedInApplicationAgent
from agents.application.generic import GenericApplicationAgent


def get_application_agent(source_type: str, page):
    """Return the right application agent for a given source type."""
    agents = {
        "indeed": IndeedApplicationAgent,
        "linkedin": LinkedInApplicationAgent,
    }
    cls = agents.get(source_type, GenericApplicationAgent)
    return cls(page)
