import os
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional

from db.database import get_db
from db.models import Source, SourceType
from tools.gmail import build_gmail_service

router = APIRouter(prefix="/api/sources", tags=["sources"])


class SourceCreate(BaseModel):
    name: str
    type: str
    gmail_account: str
    credentials_file: str
    token_file: str


class SourceUpdate(BaseModel):
    name: Optional[str] = None
    is_active: Optional[bool] = None


@router.get("")
def list_sources(db: Session = Depends(get_db)):
    sources = db.query(Source).all()
    return [_serialize(s) for s in sources]


@router.post("")
def create_source(body: SourceCreate, db: Session = Depends(get_db)):
    # check if a valid token already exists — if so, mark authorized immediately
    token_exists = os.path.exists(body.token_file)
    source = Source(
        name=body.name,
        type=SourceType(body.type),
        gmail_account=body.gmail_account,
        credentials_file=body.credentials_file,
        token_file=body.token_file,
        is_active="false",
        is_authorized="true" if token_exists else "false",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.post("/{source_id}/authorize")
def authorize_source(source_id: str, db: Session = Depends(get_db)):
    """Trigger Gmail OAuth flow for this source. Opens a browser window on the server machine."""
    source = db.query(Source).filter(Source.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    if not os.path.exists(source.credentials_file):
        raise HTTPException(
            status_code=400,
            detail=f"Credentials file not found: {source.credentials_file}. Download it from Google Cloud Console."
        )
    try:
        # Deletes stale token so OAuth re-runs with the correct gmail.modify scope
        if os.path.exists(source.token_file):
            os.remove(source.token_file)
        build_gmail_service(source.credentials_file, source.token_file)
        source.is_authorized = "true"
        source.is_active = "true"
        db.commit()
        return {"status": "authorized", "message": "OAuth completed successfully. Source is now active."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OAuth failed: {str(e)}")


@router.patch("/{source_id}")
def update_source(source_id: str, body: SourceUpdate, db: Session = Depends(get_db)):
    source = db.query(Source).filter(Source.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    if body.name is not None:
        source.name = body.name
    if body.is_active is not None:
        source.is_active = "true" if body.is_active else "false"
    db.commit()
    return _serialize(source)


@router.delete("/{source_id}")
def delete_source(source_id: str, db: Session = Depends(get_db)):
    source = db.query(Source).filter(Source.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    db.delete(source)
    db.commit()
    return {"deleted": source_id}


def _serialize(source: Source) -> dict:
    return {
        "id": source.id,
        "name": source.name,
        "type": source.type.value if source.type else None,
        "gmail_account": source.gmail_account,
        "credentials_file": source.credentials_file,
        "is_active": source.is_active == "true",
        "is_authorized": source.is_authorized == "true",
        "last_fetched_at": source.last_fetched_at.isoformat() if source.last_fetched_at else None,
        "created_at": source.created_at.isoformat() if source.created_at else None,
    }
