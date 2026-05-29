import os
from anthropic import Anthropic
from docx import Document
from docx.shared import Pt

client = Anthropic()


def load_template(template_path: str) -> str:
    if template_path.endswith(".docx"):
        doc = Document(template_path)
        return "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
    with open(template_path, "r") as f:
        return f.read()


def generate_cover_letter(
    job_title: str,
    company: str,
    job_description: str,
    template_path: str,
    profile: dict,
    feedback: str = "",
    previous_version: str = "",
) -> str:
    template = load_template(template_path)

    revision_context = ""
    if feedback and previous_version:
        revision_context = f"""
A previous version of this cover letter was reviewed and the following feedback was given:
<feedback>{feedback}</feedback>

Previous version:
<previous_cover_letter>{previous_version}</previous_cover_letter>

Please revise accordingly.
"""

    prompt = f"""You are helping tailor a cover letter for a specific job application.

Candidate profile:
<profile>
Name: {profile.get('name', '')}
Current title: {profile.get('current_title', '')}
Years of experience: {profile.get('years_of_experience', '')}
Key skills: {', '.join(profile.get('skills', []))}
Summary: {profile.get('summary', '')}
</profile>

Cover letter template to adapt:
<template>
{template}
</template>

Job details:
- Job title: {job_title}
- Company: {company}
- Job description excerpt: {job_description[:2000]}

{revision_context}

Instructions:
1. Keep the same structure and tone as the template
2. Replace placeholder details with specific references to this role and company
3. Highlight skills and experiences from the profile that are most relevant to this job
4. Keep it under 400 words
5. Sound natural and enthusiastic, not generic
6. Output ONLY the cover letter text — no commentary, no markdown, no labels

Write the tailored cover letter:"""

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


def save_as_docx(text: str, output_path: str) -> str:
    """Save cover letter text as a .docx file suitable for Indeed upload."""
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    for line in text.split("\n"):
        p = doc.add_paragraph(line)
        p.style = style

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    doc.save(output_path)
    return output_path
