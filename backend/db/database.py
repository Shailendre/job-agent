import logging

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from .models import Base
import os

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/job_agent.db")

# ensure the data directory exists before SQLite tries to create the file
_db_path = DATABASE_URL.replace("sqlite:///", "")
if _db_path and not _db_path.startswith(":"):
    os.makedirs(os.path.dirname(_db_path) or ".", exist_ok=True)

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


from sqlalchemy import event

@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


def _run_migrations():
    """Apply any schema changes that CREATE_ALL won't add to an existing DB."""
    migrations = [
        # (column_name, DDL)
        ("application_url", "ALTER TABLE applications ADD COLUMN application_url TEXT"),
    ]
    with engine.connect() as conn:
        result = conn.execute(text("PRAGMA table_info(applications)"))
        existing = {row[1] for row in result}
        for col, ddl in migrations:
            if col not in existing:
                conn.execute(text(ddl))
                conn.commit()
                logger.info("[db_migration] Added column '%s' to applications", col)


def init_db():
    Base.metadata.create_all(bind=engine)
    _run_migrations()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
