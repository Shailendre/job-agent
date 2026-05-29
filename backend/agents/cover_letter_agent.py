"""
CoverLetterAgent — generates a tailored cover letter for a specific job.

Deliberately NOT a tool-use loop: all steps are deterministic Python function
calls. Only the actual LLM generation (one API call) touches Claude.
"""
import logging
import os
import re

from tools.filesystem import read_profile, read_template, generate_cover_letter_llm, save_docx

logger = logging.getLogger(__name__)


def _safe_filename(*parts: str) -> str:
    """Join parts into a filename-safe string (letters, digits, hyphens only)."""
    out = "-".join(p.strip() for p in parts if p.strip())
    out = re.sub(r"[^\w\-]", "-", out)
    out = re.sub(r"-{2,}", "-", out)
    return out.strip("-")


class CoverLetterAgent:
    def __init__(self, profile_path: str, template_path: str, output_dir: str = "data/cover_letters"):
        self._profile_path = profile_path
        self._template_path = template_path
        self._output_dir = output_dir
        self._lf_parent = None

    def set_langfuse_parent(self, parent_span) -> None:
        self._lf_parent = parent_span

    async def generate(self, app_id: str, job_title: str, company: str, job_description: str) -> str:
        """
        Generate a cover letter and return the .docx path.

        Named: Shailendra-Singh-<Position>-<Org>.docx
        Falls back to app_id if title/company are blank.
        """
        slug = _safe_filename("Shailendra-Singh", job_title, company) if (job_title or company) else app_id
        output_path = os.path.join(self._output_dir, f"{slug}.docx")

        logger.info("[cover_letter_agent] Generating for job=%r @ %r  →  %s", job_title, company, output_path)

        profile_data = read_profile(self._profile_path)["profile"]
        template_text = read_template(self._template_path)["template"]

        cl_data = generate_cover_letter_llm(
            job_title=job_title,
            company=company,
            job_description=job_description,
            template=template_text,
            profile=profile_data,
            lf_parent=self._lf_parent,
        )
        cover_letter_text = cl_data["cover_letter"]

        save_docx(cover_letter_text, output_path)
        logger.info("[cover_letter_agent] Saved: %s", output_path)
        return output_path
