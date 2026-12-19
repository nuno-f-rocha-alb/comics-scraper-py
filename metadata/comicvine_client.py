"""ComicVine client — the only module that talks to Simyan.

ComicVine is the fallback metadata source, so every function here returns None
(after logging) instead of raising: a ComicVine hiccup must never break tagging.
Simyan brings its own SQLite HTTP cache and rate limiter (1 req/s, 200/h); both
live in COMICVINE_CACHE_DIR so they survive container recreation.
"""
import logging
import os
import threading
from datetime import timedelta
from pathlib import Path

from simyan.comicvine import Comicvine
from simyan.errors import AuthenticationError, RateLimitError, ServiceError

from config import API_KEY, BASE_URL, COMICVINE_CACHE_DIR, HEADERS_APP

log = logging.getLogger(__name__)

_CACHE_EXPIRY = timedelta(days=1)   # short: a miss (new volume) must not stick for weeks
_SEARCH_MAX = 20                    # volumes inspected per name search (10 per request page)
_cv = None
_cv_lock = threading.Lock()
_warned_no_key = False


def _client():
    """Build the Simyan client on first use (no side effects at import); None without a key."""
    global _cv, _warned_no_key
    if _cv is not None:
        return _cv
    with _cv_lock:
        if _cv is None:
            if not API_KEY:
                if not _warned_no_key:
                    _warned_no_key = True
                    log.warning("COMICVINE_API_KEY is not set — ComicVine fallback disabled")
                return None
            os.makedirs(COMICVINE_CACHE_DIR, exist_ok=True)
            base = Path(COMICVINE_CACHE_DIR)
            _cv = Comicvine(
                api_key=API_KEY,
                base_url=BASE_URL,
                user_agent=HEADERS_APP["User-Agent"],
                cache_path=base / "cache.sqlite",
                ratelimit_path=base / "ratelimits.sqlite",
                cache_expiry=_CACHE_EXPIRY,
            )
    return _cv


def _safe(what: str, fn):
    """Run fn(client); None when ComicVine is unconfigured or fails (logged)."""
    cv = _client()
    if cv is None:
        return None
    try:
        return fn(cv)
    except AuthenticationError:
        log.error("ComicVine: access denied (%s). Check COMICVINE_API_KEY.", what)
    except RateLimitError as exc:
        log.warning("ComicVine rate limited (%s): %s", what, exc)
    except ServiceError as exc:
        log.warning("ComicVine request failed (%s): %s", what, exc)
    except Exception as exc:  # limiter timeout, SQLite cache error…: the fallback never breaks tagging
        log.warning("ComicVine lookup failed (%s): %s: %s", what, type(exc).__name__, exc)
    return None


def find_volume(series_name: str, target_year=None) -> tuple[int, str, int] | None:
    """(volume_id, publisher, issue_count) of the volume named exactly `series_name`
    (case-insensitive); with `target_year` its start year must match too."""
    results = _safe(f"search {series_name!r}", lambda cv: cv.search_volumes(series_name, max_results=_SEARCH_MAX))
    if results is None:
        return None
    for volume in results:
        if volume.name.lower() != series_name.lower():
            continue
        # the series tuple carries the year as a string ("2012" / ""), Simyan's start_year is an int
        if target_year is not None and str(volume.start_year or "") != str(target_year):
            continue
        publisher = volume.publisher.name if volume.publisher else ""
        log.info("Found volume ID %s for series %s%s.", volume.id, series_name,
                 f" ({target_year})" if target_year is not None else "")
        return volume.id, publisher, volume.issue_count
    log.warning("No exact match found for series name: %s with year filter: %s", series_name, target_year)
    return None


def volume_details(volume_id: int) -> tuple[str, int] | None:
    """(publisher, issue_count) of a volume."""
    volume = _safe(f"volume {volume_id}", lambda cv: cv.get_volume(int(volume_id)))
    if volume is None:
        return None
    log.info("Found volume details for volume ID %s.", volume_id)
    return (volume.publisher.name if volume.publisher else ""), volume.issue_count


def find_issue(volume_id: int, issue_number) -> dict | None:
    """Raw-ish fields of issue `issue_number` in the volume, or None."""
    params = {"filter": f"volume:{volume_id},issue_number:{issue_number}", "limit": "1"}
    issues = _safe(f"issue {volume_id} #{issue_number}", lambda cv: cv.list_issues(params, max_results=1))
    if not issues:
        return None
    issue = issues[0]
    return {
        "volume_name": issue.volume.name or "",
        "issue_number": issue.number or "",
        "name": issue.name or "",
        "description": issue.description or "",
        "store_date": issue.store_date.isoformat() if issue.store_date else "",
        "cover_date": issue.cover_date.isoformat() if issue.cover_date else "",
        "comicvine_issue_id": issue.id,
    }
