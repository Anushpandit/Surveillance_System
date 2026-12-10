"""Phase 5: Database engine and session management.

The engine is selected from ``DATABASE_URL`` in the centralized settings.
SQLite receives its thread-safety connection option automatically; other
database URLs, including PostgreSQL, use default connection arguments.
"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import settings


connect_args = (
    {"check_same_thread": False, "timeout": 15}
    if settings.DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(settings.DATABASE_URL, connect_args=connect_args)

if settings.DATABASE_URL.startswith("sqlite"):
    from sqlalchemy import event as sa_event

    @sa_event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        """WAL lets readers proceed while worker threads write; busy_timeout
        absorbs short writer contention instead of 'database is locked'."""
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class inherited by all SQLAlchemy ORM models."""


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and close it after the request completes."""

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


_EVENT_COLUMN_MIGRATIONS = {
    "severity": "VARCHAR(20) NOT NULL DEFAULT 'medium'",
    "status": "VARCHAR(20) NOT NULL DEFAULT 'new'",
    "acknowledged_at": "DATETIME",
    "resolved_at": "DATETIME",
}


def _migrate_events_table() -> None:
    """Additively migrate pre-existing ``events`` tables.

    ``create_all`` never alters existing tables, so new columns are added
    with ALTER TABLE — existing rows are preserved and receive defaults.
    """
    with engine.begin() as conn:
        existing = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(events)")
        }
        for column, ddl in _EVENT_COLUMN_MIGRATIONS.items():
            if column not in existing:
                conn.exec_driver_sql(
                    f"ALTER TABLE events ADD COLUMN {column} {ddl}"
                )
        # Index for the lifecycle filter added alongside the status column;
        # create_all does not backfill indexes on pre-existing tables.
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_events_status ON events (status)"
        )


def init_db() -> None:
    """Create tables that do not yet exist and apply additive migrations."""

    from backend.auth import models as auth_models  # noqa: F401
    from backend.database import models  # noqa: F401
    from backend.database import camera_model, system_settings_model  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _migrate_events_table()
