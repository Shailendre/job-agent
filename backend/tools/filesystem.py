"""
File-system tool functions + Anthropic tool definitions.

Covers profile reading, template loading, cover-letter generation,
and saving the result as a .docx for upload.
"""
import json
import logging
import os
import random
import time
from datetime import datetime

from anthropic import Anthropic, RateLimitError
from docx import Document
from docx.shared import Pt

logger = logging.getLogger(__name__)
client = Anthropic()
_MAX_RETRIES = 6


# ── Tool functions ────────────────────────────────────────────────────────────

def read_profile(profile_path: str) -> dict:
    """Read the candidate profile JSON file."""
    with open(profile_path, "r") as f:
        profile = json.load(f)
    logger.info("[read_profile] loaded %s", profile_path)
    return {"profile": profile}


def read_template(template_path: str) -> dict:
    """Read a cover letter template (.docx or .txt) and return the text."""
    if template_path.endswith(".docx"):
        doc = Document(template_path)
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    else:
        with open(template_path, "r") as f:
            text = f.read()
    logger.info("[read_template] %d chars from %s", len(text), template_path)
    return {"template": text}


def generate_cover_letter_llm(
    job_title: str,
    company: str,
    job_description: str,
    template: str,
    profile: dict,
    feedback: str = "",
    previous_version: str = "",
    lf_parent=None,
) -> dict:
    """Use Claude to generate a tailored cover letter. Returns the text."""
    revision = ""
    if feedback and previous_version:
        revision = (
            f"\nFeedback on previous version:\n{feedback}"
            f"\n\nPrevious version:\n{previous_version}\n\nPlease revise accordingly."
        )

    today_str = datetime.now().strftime("%d %B %Y")   # e.g. "25 May 2026"

    prompt = f"""Tailor this cover letter template for the specific job below.

Date: {today_str}

Candidate:
  Name: {profile.get('name')}
  Title: {profile.get('current_title')}
  Experience: {profile.get('years_of_experience')} years
  Skills: {', '.join(profile.get('skills', [])[:15])}
  Summary: {profile.get('summary', '')}

Template to adapt:
{template}

Job:
  Title: {job_title}
  Company: {company}
  Description: {job_description[:2500]}
{revision}

Rules:
- Write entirely in English — no other language.
- Use {today_str} as the letter date.
- Keep same structure and tone as the template.
- Replace generic references with specifics about this role/company.
- Max 400 words.
- Output ONLY the cover letter text — no headers, labels, or commentary."""

    lf_gen = None
    if lf_parent is not None:
        try:
            lf_gen = lf_parent.start_observation(
                name="cover-letter-generation",
                as_type="generation",
                model="claude-haiku-4-5-20251001",
                model_parameters={"max_tokens": 1024},
                input=prompt,
            )
        except Exception:
            pass

    for attempt in range(_MAX_RETRIES):
        try:
            response = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
            text = response.content[0].text.strip()
            logger.info("[generate_cover_letter_llm] %d chars generated", len(text))
            if lf_gen is not None:
                try:
                    lf_gen.update(
                        output=text,
                        usage_details={
                            "input": response.usage.input_tokens,
                            "output": response.usage.output_tokens,
                        },
                    )
                    lf_gen.end()
                except Exception:
                    pass
            return {"cover_letter": text}
        except RateLimitError:
            if attempt == _MAX_RETRIES - 1:
                if lf_gen is not None:
                    try:
                        lf_gen.update(level="ERROR", status_message="Rate limit exhausted")
                        lf_gen.end()
                    except Exception:
                        pass
                raise
            wait = (2 ** attempt) + random.uniform(0, 1)
            logger.warning(
                "[generate_cover_letter_llm] 429 rate limit (Phase 2 — cover letter) "
                "— waiting %.1fs (attempt %d/%d)", wait, attempt + 1, _MAX_RETRIES,
            )
            time.sleep(wait)


def save_docx(text: str, output_path: str) -> dict:
    """Save cover letter text as a .docx file for upload."""
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    for line in text.split("\n"):
        doc.add_paragraph(line).style = style
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    doc.save(output_path)
    logger.info("[save_docx] saved to %s", output_path)
    return {"path": output_path, "ok": True}


# ── Anthropic tool definitions ────────────────────────────────────────────────

TOOL_DEFS = [
    {
        "name": "read_profile",
        "description": "Read the candidate's profile JSON containing personal info, skills, and work experience.",
        "input_schema": {
            "type": "object",
            "properties": {
                "profile_path": {"type": "string", "description": "Path to profile.json"},
            },
            "required": ["profile_path"],
        },
    },
    {
        "name": "read_template",
        "description": "Read a cover letter template file (.docx or .txt). Returns the template text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "template_path": {"type": "string"},
            },
            "required": ["template_path"],
        },
    },
    {
        "name": "generate_cover_letter_llm",
        "description": "Generate a tailored cover letter using Claude based on the job and candidate profile. Returns the cover letter text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "job_title": {"type": "string"},
                "company": {"type": "string"},
                "job_description": {"type": "string"},
                "template": {"type": "string", "description": "Cover letter template text"},
                "profile": {"type": "object", "description": "Candidate profile dict"},
                "feedback": {"type": "string", "description": "Optional feedback for revision"},
                "previous_version": {"type": "string", "description": "Previous cover letter for revision"},
            },
            "required": ["job_title", "company", "job_description", "template", "profile"],
        },
    },
    {
        "name": "save_docx",
        "description": "Save cover letter text to a .docx file so it can be uploaded to job application forms.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Cover letter text to save"},
                "output_path": {"type": "string", "description": "Destination file path (.docx)"},
            },
            "required": ["text", "output_path"],
        },
    },
]
