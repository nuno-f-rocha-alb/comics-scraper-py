"""Metron API client — the only module that talks to mokkari.

mokkari validates every response into pydantic models; this module dumps them back
to plain dicts (`model_dump(mode="json", by_alias=True)`, i.e. the raw Metron JSON
shape) so the app, the DB caches and the tests keep one format.

Pacing is ours, not mokkari's: a `_Limiter` is injected so that
  * block=True  (background jobs) sleeps out short waits (<= _MAX_SLEEP) and
    raises RateLimitedError for long ones (e.g. the daily window) — a job must
    never sleep for hours holding a lock; it stops and resumes on its next run;
  * block=False (web handlers) raises RateLimitedError at once, never sleeps;
  * background calls stop early once the daily budget is nearly spent
    (_DAILY_RESERVE left), so a nightly run can't burn the whole day's quota.
"""
import logging
import threading
import time
from datetime import datetime, timezone

import requests
from mokkari.exceptions import ApiError, RateLimitError as _MkRateLimitError
from mokkari.session import Session as _MokkariSession
from pydantic import ValidationError
from mokkari.schemas.issue import BaseIssue
from mokkari.schemas.series import BaseSeries

from config import METRON_API_TOKEN, METRON_BASE_URL, METRON_PASS, METRON_PROXY_URL, METRON_USER

log = logging.getLogger(__name__)

_APP_UA = "ComicApp/1.0 (+https://comics.bifesserver.site)"
_MAX_SLEEP = 300       # block=True waits at most this long; longer → RateLimitedError
_DAILY_RESERVE = 100   # background calls stop when this few daily requests remain
_DOWN_SECONDS = 90

_available_after: float = 0  # epoch time when the rate limit window resets
_down_until: float = 0       # epoch time until which Metron counts as unreachable
_tls = threading.local()     # per-call block flag, read by _Limiter.acquire
_session = None
_session_lock = threading.Lock()
_warned_no_token = False


class RateLimitedError(Exception):
    def __init__(self, seconds: float):
        self.seconds = seconds
        super().__init__(f"Metron rate limited, available in {seconds:.0f}s")


class MetronUnavailable(requests.ConnectionError):
    """Metron can't be used at all (e.g. no API token). A ConnectionError so every
    handler that already falls back when Metron is unreachable keeps working."""


def seconds_remaining() -> float:
    return max(0.0, _available_after - time.time())


def _set_cooldown(seconds: float) -> None:
    global _available_after
    _available_after = time.time() + seconds


def _blocking() -> bool:
    return getattr(_tls, "block", True)


def _wait(seconds: float, why: str) -> None:
    """Sleep out a short wait (background) or raise RateLimitedError (handlers / long waits)."""
    if seconds <= 0:
        return
    if not _blocking() or seconds > _MAX_SLEEP:
        raise RateLimitedError(seconds)
    log.info("Metron %s, waiting %.0fs", why, seconds)
    time.sleep(seconds)


class _Limiter:
    """mokkari RateLimiter protocol, called before every HTTP send (also each page)."""

    def acquire(self, status) -> None:
        now = datetime.now(timezone.utc)
        wait = max(seconds_remaining(),
                   status.burst.seconds_until_reset(now),
                   status.sustained.seconds_until_reset(now))
        _wait(wait, "rate limit")
        # Daily reserve: background work only; user actions may use the last requests.
        sus = status.sustained
        if _blocking() and sus.remaining is not None and sus.remaining <= _DAILY_RESERVE:
            until = (sus.reset - now).total_seconds() if sus.reset else 3600.0
            log.warning("Metron daily budget nearly spent (%d left) — background work stops "
                        "(tagging falls back to ComicVine; user actions still work)", sus.remaining)
            raise RateLimitedError(max(until, 60.0))

    def on_rate_limited(self, retry_after: float) -> None:
        _set_cooldown(max(retry_after, 60))

    def release(self, status) -> None:
        pass


class _Session(_MokkariSession):
    def __init__(self, token: str):
        super().__init__(token, user_agent=_APP_UA, rate_limiter=_Limiter())
        # mokkari hard-codes the production URL; tests point it at a fake server.
        self.api_url = METRON_BASE_URL + "/{}/"

    @staticmethod
    def _build_http_session() -> requests.Session:
        http = _MokkariSession._build_http_session()
        if METRON_PROXY_URL:
            # trust_env off: requests lets an env HTTPS_PROXY override Session.proxies,
            # which would silently bypass this proxy.
            http.proxies = {"http": METRON_PROXY_URL, "https": METRON_PROXY_URL}
            http.trust_env = False
        return http


def _get_session():
    """Build the mokkari session on first use (no side effects at import)."""
    global _session, _warned_no_token
    if _session is not None:
        return _session
    with _session_lock:
        if _session is None:
            if not METRON_API_TOKEN:
                if not _warned_no_token:
                    _warned_no_token = True
                    legacy = " (METRON_USER/METRON_PASS are no longer used)" if METRON_USER or METRON_PASS else ""
                    log.error("METRON_API_TOKEN is not set — Metron is unavailable%s", legacy)
                raise MetronUnavailable("METRON_API_TOKEN is not set")
            _session = _Session(METRON_API_TOKEN)
    return _session


def _call(fn, *, block: bool):
    """Run fn(session) with pacing, fail-fast and error translation.
    Raises RateLimitedError / requests.ConnectionError / requests.HTTPError."""
    global _down_until
    if time.time() < _down_until:
        # Unreachable a moment ago: fail at once instead of burning another connect
        # timeout per call — callers already fall back (ComicVine / cache).
        raise requests.ConnectionError("Metron unreachable (cooling down)")
    session = _get_session()
    _tls.block = block
    t0 = time.monotonic()
    for attempt in (1, 2):
        try:
            out = fn(session)
            log.debug("Metron call ok in %.0fms block=%s", (time.monotonic() - t0) * 1000, block)
            return out
        except _MkRateLimitError as exc:  # server 429 (the limiter handles local pacing)
            wait = max(exc.retry_after, 60)
            _set_cooldown(wait)
            log.warning("Metron rate limited (429), %ds", wait)
            if attempt == 2 or not block or wait > _MAX_SLEEP:
                raise RateLimitedError(wait) from exc
            time.sleep(wait)
        except ApiError as exc:
            if isinstance(exc.__cause__, (requests.ConnectionError, requests.Timeout)):
                _down_until = time.time() + _DOWN_SECONDS
                log.warning("Metron unreachable — failing fast for %ds", _DOWN_SECONDS)
                raise requests.ConnectionError(str(exc)) from exc
            status = getattr(getattr(exc.__cause__, "response", None), "status_code", None)
            if status in (401, 403):
                # Bad/revoked token (or the compose placeholder): every call would be
                # rejected, so stop sending them for a while instead of hammering Metron.
                _down_until = time.time() + _DOWN_SECONDS
                log.error("Metron rejected METRON_API_TOKEN (HTTP %s) — pausing Metron for %ds",
                          status, _DOWN_SECONDS)
                raise MetronUnavailable(f"Metron rejected the API token (HTTP {status})") from exc
            if isinstance(exc.__cause__, ValidationError):
                raise requests.HTTPError(f"Metron response invalid: {exc}") from exc
            log.debug("Metron call failed in %.0fms: %s", (time.monotonic() - t0) * 1000, exc)
            raise requests.HTTPError(str(exc)) from exc


def _dump(obj):
    if isinstance(obj, list):
        return [_dump(o) for o in obj]
    return obj.model_dump(mode="json", by_alias=True)


def _page(session, endpoint: list, params: dict, model) -> list:
    """First page only (one request) — searches must not paginate through thousands."""
    raw = session._get(endpoint, params or None, kind="list")
    return session._validate_list_response(raw, model)


# ── Public API (dicts in the raw Metron JSON shape) ───────────────────────────

def series(series_id: int, *, block: bool = True) -> dict:
    return _dump(_call(lambda s: s.series(series_id), block=block))


def series_search(*, block: bool = True, **params) -> list[dict]:
    """First page of /series/ matching the filters (name, cv_id, year_began, …)."""
    return _dump(_call(lambda s: _page(s, ["series"], params, BaseSeries), block=block))


def issue(issue_id: int, *, block: bool = True) -> dict:
    return _dump(_call(lambda s: s.issue(issue_id), block=block))


def issues_page(*, block: bool = True, **params) -> list[dict]:
    """First page of /issue/ matching the filters (series_id, number, ordering, limit)."""
    return _dump(_call(lambda s: _page(s, ["issue"], params, BaseIssue), block=block))


def series_issues(series_id: int, *, block: bool = True) -> list[dict]:
    """Every issue of a series (all pages), ordered by number."""
    params = {"series_id": series_id, "ordering": "number"}
    return _dump(_call(lambda s: s.issues_list(params), block=block))


# Reading lists use mokkari's transport (auth, proxy, pacing, pagination) but NOT its
# models: Metron's /items/ payload has no `series.id` (the app links items by name +
# year, see parse_item) and mokkari's ReadingListIssue requires one, so validating
# would reject real data.

def reading_list(list_id: int, *, block: bool = True) -> dict:
    return _call(lambda s: s._get(["reading_list", list_id]), block=block)


def reading_lists_page(*, block: bool = True, **params) -> list[dict]:
    """First page of /reading_list/ matching the filters."""
    return _call(lambda s: s._get(["reading_list"], params or None, kind="list"), block=block)["results"]


def reading_list_items(list_id: int, *, block: bool = True) -> list[dict]:
    """Every item of a reading list (all pages), in reading order."""
    return _call(lambda s: s._get_results(["reading_list", list_id, "items"]), block=block)["results"]
