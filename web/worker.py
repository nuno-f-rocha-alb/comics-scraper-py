"""Background download worker.

A single daemon thread pulls job IDs from a queue and processes them one at a
time, updating the DownloadJob row in SQLite as status changes.

On startup, any jobs left in 'queued' or 'downloading' state (from a previous
process crash) are automatically re-enqueued.
"""
import logging
import os
import queue
import re
import threading
import time
from datetime import datetime, timezone

_q: queue.Queue = queue.Queue()
_thread: threading.Thread | None = None

# Job IDs the user has asked to cancel while the worker is mid-flight.
# Checked at the start of _process (before HTTP work begins) and inside
# download_file's chunk loop.
_cancel_requested: set[int] = set()
_cancel_lock = threading.Lock()

# Transient-failure retry bookkeeping. In-memory (lost on restart, but start()
# re-enqueues in-flight jobs anyway). job_id -> attempts made so far.
_attempts: dict[int, int] = {}
MAX_RETRIES = int(os.getenv("DOWNLOAD_MAX_RETRIES", 3))
RETRY_BACKOFF_S = int(os.getenv("DOWNLOAD_RETRY_BACKOFF_S", 30))


def _is_transient(exc: Exception) -> bool:
    """Network blips / rate limits are worth retrying; a missing download link
    or bad metadata is not."""
    import requests
    from downloader.download_file import IncompleteDownload
    # ChunkedEncodingError = connection dropped mid-body (BrokenPipe/reset) — not a
    # ConnectionError subclass, so it needs listing; IncompleteDownload = short body.
    if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                        requests.exceptions.ChunkedEncodingError, IncompleteDownload)):
        return True
    if isinstance(exc, requests.exceptions.HTTPError):
        resp = getattr(exc, "response", None)
        return resp is not None and resp.status_code in (429, 500, 502, 503, 504)
    return False


# Live download progress, in-memory only. Cleared when a job finishes (any
# status) or when the process restarts (in which case the job is also
# re-enqueued from scratch by start()).
#   job_id -> {bytes, total, rate_bps, started_at, last_at, last_bytes}
_progress: dict[int, dict] = {}
_progress_lock = threading.Lock()


def _set_progress(job_id: int, bytes_written: int, total_size: int) -> None:
    """Record current byte counts for a job and roll a smoothed rate."""
    now = time.time()
    with _progress_lock:
        existing = _progress.get(job_id)
        if existing is None:
            _progress[job_id] = {
                "bytes": bytes_written,
                "total": total_size,
                "rate_bps": 0.0,
                "started_at": now,
                "last_at": now,
                "last_bytes": bytes_written,
            }
            return
        dt = max(now - existing["last_at"], 1e-3)
        db = max(bytes_written - existing["last_bytes"], 0)
        instant = db / dt
        # Exponential moving average so the displayed speed doesn't bounce
        # around the way the raw chunk-to-chunk delta would.
        existing["rate_bps"] = 0.6 * existing["rate_bps"] + 0.4 * instant
        existing["bytes"] = bytes_written
        existing["total"] = total_size
        existing["last_at"] = now
        existing["last_bytes"] = bytes_written


def get_progress(job_id: int) -> dict | None:
    with _progress_lock:
        p = _progress.get(job_id)
        return dict(p) if p else None


def _clear_progress(job_id: int) -> None:
    with _progress_lock:
        _progress.pop(job_id, None)


def enqueue(job_id: int) -> None:
    _q.put(job_id)


def request_cancel(job_id: int) -> None:
    """Mark a job to abort the next time the worker checks (between HTTP calls
    or every ~0.5MB of file download). Safe to call repeatedly."""
    with _cancel_lock:
        _cancel_requested.add(job_id)


def _is_cancelled(job_id: int) -> bool:
    with _cancel_lock:
        return job_id in _cancel_requested


def _clear_cancel(job_id: int) -> None:
    with _cancel_lock:
        _cancel_requested.discard(job_id)


def _download_issue(series, issue_number: str, is_cancelled=None, on_progress=None, post_url=None) -> str:
    from downloader.download_file import download_file, DownloadCancelled
    from downloader.get_comic_download_url import get_comic_download_url
    from downloader.process_downloaded_comic import process_downloaded_comic
    from util import create_series_directory, fold_search_term, install_to_library, is_getcomics_url, norm_issue_number, normalize_title, staging_dir, strip_year_suffix

    entry = series.to_scraper_tuple()
    # Fold curly apostrophe → straight: getcomics search returns 0 results for %E2%80%99.
    search_name = fold_search_term(entry[6] or strip_year_suffix(entry[1]))
    normalized_series = normalize_title(strip_year_suffix(entry[1]))

    # Decimal-safe: '1.5' must not truncate to '1' and match issue 1's post.
    target_num = norm_issue_number(issue_number)

    # RSS / Releases supply the exact getcomics post URL — skip the search and
    # resolve the download link straight from it (lighter, no search mismatch).
    if post_url:
        # Defense-in-depth: job.url is validated at every creation boundary, but
        # this is the sink that fetches it server-side, so re-check here too.
        if not is_getcomics_url(post_url):
            raise Exception(f"Refusing to fetch non-getcomics URL: {post_url}")
        comic_url, comic_title = post_url, post_url
    else:
        comic_url, comic_title = _search_for_issue(
            search_name, normalized_series, issue_number, target_num, is_cancelled,
            series_year=entry[2],
        )

    if is_cancelled and is_cancelled():
        raise DownloadCancelled("cancelled before resolving download URL")

    logging.info("Download worker: found '%s', fetching download link…", comic_title)

    download_url = get_comic_download_url(comic_url)
    if not download_url:
        raise Exception(f"No download link found on page: {comic_url}")

    # Preserve decimal issues (#1.5 → 001.5) the same way the scraper does in
    # check_and_download_comics.py, so 1.5 doesn't collapse onto issue 1's file.
    issue_str = str(issue_number)
    if "." in issue_str:
        int_part, frac = issue_str.split(".", 1)
        try:
            formatted = f"{int(int_part):03}.{frac}"
        except (ValueError, TypeError):
            formatted = issue_str
    elif issue_str.isdigit():
        formatted = f"{int(issue_str):03}"
    else:
        formatted = issue_str

    save_path = download_file(
        download_url, staging_dir(), entry[1], formatted, entry[2],
        is_cancelled=is_cancelled,
        on_progress=on_progress,
    )
    staged = save_path
    try:
        staged = process_downloaded_comic(entry, save_path, issue_number)
        installed = install_to_library(staged, create_series_directory(entry))
    except Exception:
        # Don't leave a staged artifact behind on a tag/convert/install failure.
        for path in {save_path, staged}:
            if not path:
                continue
            try:
                os.remove(path)
            except OSError:
                pass
        raise

    return os.path.basename(installed)


def _safe_int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _page_delay() -> None:
    time.sleep(1)  # be polite to getcomics between result pages


SEARCH_MAX_PAGES = 15  # hard cap on getcomics result pages per query (the walk normally ends sooner, see _scan)


def _year_plausible(post_title: str, series_year, target_num: str) -> bool:
    from util import year_plausible
    years = re.findall(r"\((\d{4})\)", post_title)
    return year_plausible(years[-1] if years else None, series_year, target_num)


def _search_for_issue(search_name, normalized_series, issue_number, target_num, is_cancelled, series_year=None):
    """Resolve a getcomics post URL by searching (the back-catalog/manual path).
    Returns (comic_url, comic_title); raises if not found."""
    import requests
    from bs4 import BeautifulSoup
    from config import BASE_SEARCH_URL, HEADERS
    from downloader.download_file import DownloadCancelled
    from util import is_collection_post, norm_issue_number, normalize_title

    # Right issue number + title shape but a series name the deterministic match
    # rejected — the only posts the optional LLM fallback is allowed to consider.
    candidates: list[tuple[str, str]] = []

    def _find_in_page(html: str) -> tuple[str | None, str | None]:
        soup = BeautifulSoup(html, "html.parser")
        for link in soup.select("div.post-info h1.post-title a"):
            title = link.get_text(strip=True)
            norm = normalize_title(title)
            # Extract base title (everything before "#N (YYYY)") for exact match
            base_m = re.match(r"^(.*?)\s*#[\d.]+.*?\(\d{4}\)", norm)
            if not base_m:
                continue
            base_title = base_m.group(1).strip()
            num_m = re.search(r"#(\d+(?:\.\d+)?)", title)
            # Decimal-safe both ways: a '#1.5' post must not satisfy a request for #1.
            num_ok = bool(num_m) and norm_issue_number(num_m.group(1)) == target_num
            if is_collection_post(title):  # '#1 – 8 (2015)', TPB, omnibus: a pack, never issue #1
                continue
            if base_title != normalized_series:
                if num_ok and _year_plausible(title, series_year, target_num) and all(h != link["href"] for h, _ in candidates):
                    candidates.append((link["href"], title))
                continue
            if not num_ok or not _year_plausible(title, series_year, target_num):
                continue
            return link["href"], title
        return None, None

    def _scan(term: str, max_pages: int = SEARCH_MAX_PAGES) -> tuple[str | None, str | None]:
        """Walk the search result pages (newest first) until the post is found. One page is not
        enough: an old volume's post ('Spider-Verse #1 (2015)') sits behind newer ones that share the name."""
        seen_hrefs: set[tuple] = set()
        for page in range(1, max_pages + 1):
            resp = requests.get(f"{BASE_SEARCH_URL.format(page)}{term}", headers=HEADERS, timeout=15)
            # Surface rate-limit / server blips as HTTPError so the worker's retry path
            # sees them; a clean 200 with no match still falls through to "not found".
            if resp.status_code in (429, 500, 502, 503, 504):
                resp.raise_for_status()
            if resp.status_code != 200 or "No Results Found" in resp.text:
                return None, None
            hrefs = tuple(a["href"] for a in BeautifulSoup(resp.text, "html.parser").select("div.post-info h1.post-title a"))
            if not hrefs or hrefs in seen_hrefs:   # empty page, or the site repeating its last page
                return None, None
            seen_hrefs.add(hrefs)
            url_, title_ = _find_in_page(resp.text)
            if url_:
                return url_, title_
            # Results are newest first: once every post on a page predates the series, older pages can't hold it.
            page_years = [int(y) for a in BeautifulSoup(resp.text, "html.parser").select("div.post-info h1.post-title a")
                          for y in re.findall(r"\((\d{4})\)", a.get_text())[-1:]]
            if series_year and page_years and max(page_years) < _safe_int(series_year, 0) - 1:
                return None, None
            if is_cancelled and is_cancelled():
                raise DownloadCancelled("cancelled during search")
            _page_delay()
        return None, None

    comic_url, comic_title = None, None

    # 1) name + start year ('Spider-Verse 2015'): getcomics ranks that volume's posts first, so the
    #    right post is usually on page 1 instead of behind newer same-name volumes.
    year_s = str(series_year or "").strip()
    if year_s.isdigit():
        comic_url, comic_title = _scan(f"{search_name} {year_s}".replace(' ', '+'), max_pages=3)

    # 2) name + issue number
    # '#' must be percent-encoded — bare '#' is a URL fragment separator and
    # never reaches the server, so the issue number would be silently dropped
    if not comic_url:
        if is_cancelled and is_cancelled():
            raise DownloadCancelled("cancelled before issue search")
        term1 = f"{search_name} #{issue_number}"
        comic_url, comic_title = _scan(term1.replace(' ', '+').replace('#', '%23'))

    # 3) broader fallback: series name only
    if not comic_url:
        if is_cancelled and is_cancelled():
            raise DownloadCancelled("cancelled before broader search")
        comic_url, comic_title = _scan(search_name.replace(' ', '+'))

    # Opt-in Haiku fallback (no-op without ANTHROPIC_API_KEY): the name matcher found
    # nothing but posts for this exact issue exist — ask whether one is the same series.
    if not comic_url and candidates:
        import difflib
        from comic_search.llm_match import pick_matching_post
        # Closest names first, so unrelated same-number posts can't crowd the real one out of the cap.
        ranked = sorted(
            candidates,
            key=lambda c: -difflib.SequenceMatcher(None, normalize_title(c[1]), normalized_series).ratio(),
        )[:5]
        # Ask about the series name the matcher compares against, not the search override
        # (which can be a shortened query like "Absolute Cassandra Cain").
        idx = pick_matching_post(normalized_series, [t for _, t in ranked])
        if idx is not None:
            comic_url, comic_title = ranked[idx]
            logging.info("Haiku fallback used: %r resolved to post %r", search_name, comic_title)

    if not comic_url:
        raise Exception(
            f"Issue #{issue_number} of '{search_name}' not found on getcomics.org"
        )
    return comic_url, comic_title


def _process(job_id: int) -> None:
    from web.database import SessionLocal
    from web.models import DownloadJob, Series
    from downloader.download_file import DownloadCancelled

    with SessionLocal() as db:
        job = db.get(DownloadJob, job_id)
        if not job:
            return

        # Cancelled while still in the queue — drop it without touching the network.
        # Mirror the finally-block cleanup so a job cancelled after a prior
        # transient attempt ends fully terminal: no leftover retry count or
        # stale "retrying…" error text.
        if job.status == "cancelled" or _is_cancelled(job_id):
            job.status = "cancelled"
            job.error = None
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            _clear_cancel(job_id)
            _attempts.pop(job_id, None)
            _clear_progress(job_id)
            return

        job.status = "downloading"
        db.commit()

        retrying = False
        try:
            s = db.get(Series, job.series_id)
            if not s:
                raise Exception("Series not found in DB")
            filename = _download_issue(
                s, job.issue_number,
                is_cancelled=lambda: _is_cancelled(job_id),
                on_progress=lambda b, t: _set_progress(job_id, b, t),
                post_url=job.url,
            )
            job.status = "done"
            job.filename = filename
            job.error = None  # drop any "retrying…" text from an earlier attempt
        except DownloadCancelled as exc:
            logging.info("Download job %d cancelled: %s", job_id, exc)
            job.status = "cancelled"
            job.error = None
        except Exception as exc:
            attempts = _attempts.get(job_id, 0) + 1
            if _is_transient(exc) and attempts < MAX_RETRIES:
                retrying = True
                _attempts[job_id] = attempts
                delay = RETRY_BACKOFF_S * attempts  # linear backoff
                logging.warning(
                    "Download job %d transient failure (attempt %d/%d): %s — retrying in %ds",
                    job_id, attempts, MAX_RETRIES, exc, delay,
                )
                job.status = "queued"
                job.error = f"retrying ({attempts}/{MAX_RETRIES}): {exc}"
                t = threading.Timer(delay, _q.put, args=(job_id,))
                t.daemon = True
                t.start()
            else:
                logging.error("Download job %d failed: %s", job_id, exc)
                job.status = "failed"
                job.error = str(exc)
        finally:
            _clear_progress(job_id)
            # Keep cancel state across a scheduled retry so a cancel requested
            # during the failed attempt still aborts the next one.
            if not retrying:
                _clear_cancel(job_id)
                _attempts.pop(job_id, None)
                job.finished_at = datetime.now(timezone.utc)
            db.commit()


def _run() -> None:
    while True:
        job_id = _q.get()
        try:
            _process(job_id)
        except Exception:
            # An escape here (e.g. a DB commit error) would kill the only worker
            # thread and silently stall every queued download.
            logging.exception("Download worker: job %s crashed", job_id)
        finally:
            _q.task_done()


def _wipe_staging(staging: str) -> None:
    """Delete everything in staging, incl. import/<token>/ dirs of interrupted uploads."""
    import shutil
    for f in os.listdir(staging):
        path = os.path.join(staging, f)
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            logging.info("Removed staging orphan: %s", f)
        except OSError as exc:
            logging.warning("Could not remove staging orphan %s: %s", f, exc)


def start() -> None:
    global _thread

    # Remove staging orphans from a crash between download and install — downloads
    # always re-fetch, so abandoned staging files are safe to delete. Done before
    # the worker thread starts so it can't race a fresh download into staging.
    from util import staging_dir
    staging = staging_dir()
    _wipe_staging(staging)

    _thread = threading.Thread(target=_run, daemon=True, name="download-worker")
    _thread.start()

    # Re-enqueue jobs left in-flight from a previous process crash
    from web.database import SessionLocal
    from web.models import DownloadJob

    with SessionLocal() as db:
        stuck = (
            db.query(DownloadJob)
            .filter(DownloadJob.status.in_(["queued", "downloading"]))
            .order_by(DownloadJob.created_at)
            .all()
        )
        for job in stuck:
            job.status = "queued"
        db.commit()
        for job in stuck:
            _q.put(job.id)

    if stuck:
        logging.info("Download worker: re-enqueued %d stuck jobs.", len(stuck))
    else:
        logging.info("Download worker: started.")
