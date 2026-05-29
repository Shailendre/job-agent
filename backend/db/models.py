from sqlalchemy import Column, String, DateTime, Text, JSON, Enum, ForeignKey, Integer
from sqlalchemy.orm import DeclarativeBase, relationship
from datetime import datetime, timezone
import enum
import uuid


class Base(DeclarativeBase):
    pass


class ApplicationStatus(str, enum.Enum):
    SCRAPED = "scraped"           # URL saved from email, nothing else done yet
    SCRAPE_FAILED = "scrape_failed"   # could not load / parse the job page
    EXPIRED = "expired"           # job posting closed / no longer accepting applications
    MOCK_APPLIED = "mock_applied" # form filled, stopped before final submit
    NEEDS_REVISION = "needs_revision"
    APPROVED = "approved"
    SUBMITTED = "submitted"
    FAILED = "failed"
    REJECTED = "rejected"


class SourceType(str, enum.Enum):
    INDEED = "indeed"
    LINKEDIN = "linkedin"
    CUSTOM = "custom"


class Source(Base):
    __tablename__ = "sources"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    type = Column(Enum(SourceType), nullable=False)
    gmail_account = Column(String, nullable=False)
    credentials_file = Column(String, nullable=False)
    token_file = Column(String, nullable=False)
    is_active = Column(String, default="false")
    is_authorized = Column(String, default="false")
    last_fetched_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    applications = relationship("Application", back_populates="source")


class Application(Base):
    __tablename__ = "applications"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id = Column(String, ForeignKey("sources.id"), nullable=False)
    job_url = Column(String, nullable=False, unique=True)
    job_title = Column(String, nullable=True)
    company = Column(String, nullable=True)
    location = Column(String, nullable=True)
    email_subject = Column(String, nullable=True)
    email_received_at = Column(DateTime, nullable=True)
    status = Column(Enum(ApplicationStatus), default=ApplicationStatus.SCRAPED)

    # AI-filled form data
    filled_form_data = Column(JSON, nullable=True)
    cover_letter_content = Column(Text, nullable=True)
    resume_path = Column(String, nullable=True)

    # Resolved external URL (company ATS page, SmartApply URL, etc.)
    # job_url = original Indeed URL from email
    # application_url = the actual page where the form lives (may differ for external portals)
    application_url = Column(String, nullable=True)

    # Agent metadata
    agent_notes = Column(Text, nullable=True)
    screenshot_path = Column(String, nullable=True)

    # User interaction
    user_feedback = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    submitted_at = Column(DateTime, nullable=True)

    source = relationship("Source", back_populates="applications")
    feedback_history = relationship("FeedbackEntry", back_populates="application", order_by="FeedbackEntry.created_at")


class FeedbackEntry(Base):
    __tablename__ = "feedback_entries"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    application_id = Column(String, ForeignKey("applications.id"), nullable=False)
    feedback = Column(Text, nullable=False)
    form_data_before = Column(JSON, nullable=True)
    form_data_after = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    application = relationship("Application", back_populates="feedback_history")


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    started_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    finished_at = Column(DateTime, nullable=True)
    status = Column(String, default="running")  # running, completed, failed
    jobs_found = Column(Integer, default=0)
    jobs_processed = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    log = Column(Text, nullable=True)
