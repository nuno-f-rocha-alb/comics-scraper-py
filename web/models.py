from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from web.database import Base


class Series(Base):
    __tablename__ = "series"
    __table_args__ = (UniqueConstraint("publisher", "series_name", "year", name="uq_series"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publisher: Mapped[str] = mapped_column(String, nullable=False)
    series_name: Mapped[str] = mapped_column(String, nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)

    comicvine_volume_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metron_series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Annual: separate CV volume; Metron annuals are auto-detected from parent
    annual_comicvine_volume_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Override the search term used on getcomics.org (defaults to series_name at query time)
    getcomics_search_name: Mapped[str | None] = mapped_column(String, nullable=True)

    # Lower bound — scraper ignores issues below this number (default 1)
    issue_min: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # issue_max column exists in DB but is unused — upper bound comes from total_issues

    metron_annual_series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    cover_image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    total_issues: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Last successful Metron detail refresh — drives the TTL that skips redundant
    # per-series detail calls on scheduled refreshes (manual refresh always runs).
    metron_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Metron series classification — used to detect ended/concluded series so
    # the scraper can stop searching for new issues. `status` is the primary
    # signal (e.g. "Ongoing", "Cancelled", "Completed"); series_type/year_end
    # are fallbacks for older rows that haven't been refreshed yet.
    series_type: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, nullable=True)
    year_end: Mapped[int | None] = mapped_column(Integer, nullable=True)

    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )

    def to_scraper_tuple(self) -> tuple:
        """Returns the tuple shape the scraper expects.

        [0] publisher  [1] series_name  [2] year  [3] cv_id  [4] annual_cv_id
        [5] metron_series_id  [6] getcomics_search_name
        """
        return (
            self.publisher,
            self.series_name,
            str(self.year) if self.year is not None else "",
            str(self.comicvine_volume_id) if self.comicvine_volume_id is not None else None,
            str(self.annual_comicvine_volume_id) if self.annual_comicvine_volume_id is not None else None,
            str(self.metron_series_id) if self.metron_series_id is not None else None,
            self.getcomics_search_name or None,
            self.issue_min,    # [7] — manual lower bound
            self.total_issues, # [8] — Metron upper bound (updated by Sync Covers)
        )

    def __repr__(self) -> str:
        return f"<Series {self.publisher}/{self.series_name} ({self.year})>"


class AppSetting(Base):
    """Key-value store for persistent application settings."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String, nullable=False)


class MonitoredIssue(Base):
    """Explicit issue-level monitoring. When any rows exist for a series,
    the scraper only downloads issues listed here (selective mode).
    When no rows exist, all issues are downloaded (default mode).
    issue_type: 'regular' or 'annual' — prevents #1 regular and #1 annual from colliding."""
    __tablename__ = "monitored_issues"
    __table_args__ = (UniqueConstraint("series_id", "issue_number", "issue_type", name="uq_monitored_issue"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    issue_number: Mapped[str] = mapped_column(String, nullable=False)
    issue_type: Mapped[str] = mapped_column(String, nullable=False, default="regular", server_default="regular")


def monitored_sets(db, series_id: int) -> tuple[set[str] | None, set[str] | None]:
    """(regular, annual) monitored issue numbers, normalised. Per type: None = no
    rows of that type = monitor all of it. The one rule the scraper, RSS poll,
    pause logic and reading lists share."""
    from util import norm_issue_number
    rows = (
        db.query(MonitoredIssue.issue_number, MonitoredIssue.issue_type)
        .filter(MonitoredIssue.series_id == series_id)
        .all()
    )
    regular = {norm_issue_number(n) for n, t in rows if t == "regular"}
    annual = {norm_issue_number(n) for n, t in rows if t == "annual"}
    return regular or None, annual or None


class DownloadJob(Base):
    __tablename__ = "download_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    issue_number: Mapped[str] = mapped_column(String, nullable=False)
    search_term: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="queued")
    # 'manual' = web UI; 'scraper' = scheduled search; 'rss' = scheduled feed poll
    source: Mapped[str] = mapped_column(String, nullable=False, default="manual", server_default="manual")
    # getcomics post URL when known (RSS / Releases) — worker downloads it directly
    # instead of re-searching. None → resolve via search.
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    filename: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def __repr__(self) -> str:
        return f"<DownloadJob series={self.series_id} issue={self.issue_number} status={self.status}>"


class MetronCache(Base):
    """Local mirror of Metron series metadata — avoids repeated API calls."""
    __tablename__ = "metron_cache"
    __table_args__ = (Index("ix_metron_cache_name", "name"),)

    metron_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    publisher_name: Mapped[str | None] = mapped_column(String, nullable=True)
    year_began: Mapped[int | None] = mapped_column(Integer, nullable=True)
    issue_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    series_type: Mapped[str | None] = mapped_column(String, nullable=True)
    cv_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    cached_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class ReadingList(Base):
    """A Metron reading list mirrored locally. These rows + ReadingListItem are
    the backup: CBL export, status and monitoring all read from here, so Metron
    is hit only on add / re-sync."""
    __tablename__ = "reading_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metron_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    slug: Mapped[str | None] = mapped_column(String, nullable=True)
    list_type: Mapped[str | None] = mapped_column(String, nullable=True)
    attribution_source: Mapped[str | None] = mapped_column(String, nullable=True)
    attribution_url: Mapped[str | None] = mapped_column(String, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    desc: Mapped[str | None] = mapped_column(String, nullable=True)
    average_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # CSV of issue_types monitored on add (e.g. "Core Issue,Tie-In"); empty = all.
    monitored_issue_types: Mapped[str] = mapped_column(String, nullable=False, default="", server_default="")
    added_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ReadingListItem(Base):
    """One issue in a reading list, in reading order."""
    __tablename__ = "reading_list_items"
    __table_args__ = (
        UniqueConstraint("reading_list_id", "metron_issue_id", name="uq_reading_list_item"),
        Index("ix_reading_list_items_list", "reading_list_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # FK is declarative only — SQLite doesn't enforce it without PRAGMA
    # foreign_keys=ON (not enabled); orphan cleanup is done in app code on
    # delete/resync. The constraint documents ownership and orders create_all.
    reading_list_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("reading_lists.id", ondelete="CASCADE"), nullable=False
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    issue_type: Mapped[str] = mapped_column(String, nullable=False, default="", server_default="")
    metron_issue_id: Mapped[int] = mapped_column(Integer, nullable=False)
    metron_series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    series_name: Mapped[str | None] = mapped_column(String, nullable=True)
    series_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    series_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    number: Mapped[str | None] = mapped_column(String, nullable=True)
    cover_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cv_issue_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cv_series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # True once the linker resolved the series from this item's own Metron issue: its name may then
    # legitimately differ from the series' name, so the mislink heal must leave it alone.
    link_checked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    # Local Series this item maps to, once created/matched.
    series_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("series.id", ondelete="SET NULL"), nullable=True
    )


class SuggestedReadingList(Base):
    """Cached result of the Phase-B coverage scan: public Metron lists the user
    already owns a good chunk of. Recomputed by the manual background scan."""
    __tablename__ = "suggested_reading_lists"

    metron_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    list_type: Mapped[str | None] = mapped_column(String, nullable=True)
    attribution_source: Mapped[str | None] = mapped_column(String, nullable=True)
    average_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    owned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class MetronIssueCache(Base):
    """Local mirror of Metron issue list per series — avoids repeated API calls."""
    __tablename__ = "metron_issue_cache"
    __table_args__ = (Index("ix_metron_issue_cache_series", "series_id"),)

    metron_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(Integer, nullable=False)
    number: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    cover_date: Mapped[str | None] = mapped_column(String, nullable=True)
    store_date: Mapped[str | None] = mapped_column(String, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    cached_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
