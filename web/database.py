import os
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DB_PATH = os.getenv("DB_PATH", "/app/cache/comics.db")
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


def migrate_columns():
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    cols = [c["name"] for c in inspector.get_columns("series")]
    with engine.connect() as conn:
        if "cover_image_url" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN cover_image_url TEXT"))
        if "total_issues" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN total_issues INTEGER"))
        if "metron_annual_series_id" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN metron_annual_series_id INTEGER"))
        if "issue_min" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN issue_min INTEGER NOT NULL DEFAULT 1"))
        else:
            conn.execute(text("UPDATE series SET issue_min = 1 WHERE issue_min IS NULL"))
        if "issue_max" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN issue_max INTEGER"))
        if "series_type" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN series_type TEXT"))
        if "year_end" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN year_end INTEGER"))
        if "status" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN status TEXT"))
        if "metron_refreshed_at" not in cols:
            conn.execute(text("ALTER TABLE series ADD COLUMN metron_refreshed_at TIMESTAMP"))

        # Recreate monitored_issues to add issue_type + update unique constraint
        tables = inspector.get_table_names()
        if "monitored_issues" in tables:
            mi_cols = [c["name"] for c in inspector.get_columns("monitored_issues")]
            if "issue_type" not in mi_cols:
                conn.execute(text("""
                    CREATE TABLE monitored_issues_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        series_id INTEGER NOT NULL,
                        issue_number TEXT NOT NULL,
                        issue_type TEXT NOT NULL DEFAULT 'regular',
                        UNIQUE(series_id, issue_number, issue_type)
                    )
                """))
                conn.execute(text("""
                    INSERT INTO monitored_issues_new (id, series_id, issue_number, issue_type)
                    SELECT id, series_id, issue_number, 'regular' FROM monitored_issues
                """))
                conn.execute(text("DROP TABLE monitored_issues"))
                conn.execute(text("ALTER TABLE monitored_issues_new RENAME TO monitored_issues"))

        # Add source column to download_jobs (manual vs scraper)
        if "download_jobs" in tables:
            dj_cols = [c["name"] for c in inspector.get_columns("download_jobs")]
            if "source" not in dj_cols:
                conn.execute(text("ALTER TABLE download_jobs ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'"))
            if "url" not in dj_cols:
                conn.execute(text("ALTER TABLE download_jobs ADD COLUMN url TEXT"))

        # Reading-list items keep the Metron volume so the (resumable) series
        # linker can pick the right volume when two start the same year.
        if "reading_list_items" in tables:
            rli_cols = [c["name"] for c in inspector.get_columns("reading_list_items")]
            if "series_volume" not in rli_cols:
                conn.execute(text("ALTER TABLE reading_list_items ADD COLUMN series_volume INTEGER"))
            if "link_checked" not in rli_cols:
                conn.execute(text("ALTER TABLE reading_list_items ADD COLUMN link_checked BOOLEAN NOT NULL DEFAULT 0"))

        conn.commit()


def init_db():
    from web.models import (  # noqa: F401
        Series, MetronCache, MetronIssueCache, DownloadJob, MonitoredIssue, AppSetting,
        ReadingList, ReadingListItem, SuggestedReadingList,
    )
    Base.metadata.create_all(bind=engine)
    migrate_columns()
