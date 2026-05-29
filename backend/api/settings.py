import json
import os
import shutil
from fastapi import APIRouter, UploadFile, File, HTTPException
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/api/settings", tags=["settings"])

PROFILE_PATH = os.getenv("PROFILE_PATH", "data/profile.json")
RESUME_PATH = os.getenv("RESUME_PATH", "data/resume.pdf")
COVER_LETTER_PATH = os.getenv("COVER_LETTER_TEMPLATE_PATH", "data/cover_letter_template.docx")


class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    current_title: Optional[str] = None
    years_of_experience: Optional[str] = None
    linkedin_url: Optional[str] = None
    portfolio_url: Optional[str] = None
    github_url: Optional[str] = None
    skills: Optional[list[str]] = None
    summary: Optional[str] = None
    visa_status: Optional[str] = None
    willing_to_relocate: Optional[bool] = None
    salary_expectation: Optional[str] = None
    notice_period: Optional[str] = None
    preferred_work_type: Optional[str] = None
    education: Optional[list[dict]] = None
    work_experience: Optional[list[dict]] = None


@router.get("/profile")
def get_profile():
    if not os.path.exists(PROFILE_PATH):
        return {}
    with open(PROFILE_PATH, "r") as f:
        return json.load(f)


@router.put("/profile")
def update_profile(body: ProfileUpdate):
    os.makedirs(os.path.dirname(PROFILE_PATH) or ".", exist_ok=True)
    existing = {}
    if os.path.exists(PROFILE_PATH):
        with open(PROFILE_PATH, "r") as f:
            existing = json.load(f)
    updated = {**existing, **{k: v for k, v in body.model_dump().items() if v is not None}}
    with open(PROFILE_PATH, "w") as f:
        json.dump(updated, f, indent=2)
    return updated


@router.post("/resume")
async def upload_resume(file: UploadFile = File(...)):
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF resumes are supported")
    os.makedirs(os.path.dirname(RESUME_PATH) or ".", exist_ok=True)
    with open(RESUME_PATH, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"message": "Resume uploaded", "path": RESUME_PATH}


@router.post("/cover-letter-template")
async def upload_cover_letter(file: UploadFile = File(...)):
    if not (file.filename.endswith(".docx") or file.filename.endswith(".txt")):
        raise HTTPException(status_code=400, detail="Only .docx or .txt cover letter templates are supported")
    os.makedirs(os.path.dirname(COVER_LETTER_PATH) or ".", exist_ok=True)
    dest = COVER_LETTER_PATH if file.filename.endswith(".docx") else COVER_LETTER_PATH.replace(".docx", ".txt")
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"message": "Cover letter template uploaded", "path": dest}


@router.get("/run-config")
def get_run_config():
    return {
        "run_interval_hours": int(os.getenv("RUN_INTERVAL_HOURS", 2)),
        "resume_uploaded": os.path.exists(RESUME_PATH),
        "cover_letter_uploaded": os.path.exists(COVER_LETTER_PATH),
        "profile_configured": os.path.exists(PROFILE_PATH),
    }
