import os
import time
import re
from datetime import datetime, timezone

from config import *
from downloader.download_file import download_file
from downloader.get_comic_download_url import get_comic_download_url
from downloader.process_downloaded_comic import process_downloaded_comic
from util import (
    normalize_title, norm_issue_number, strip_year_suffix, extract_year_from_comic_title, sanitize_filename, series_file_name,
    install_to_library, staging_dir,
)


def _record_job(series_id, issue_number, search_term, status, filename=None, error=None):
    """Write a DownloadJob record to the DB. Silent no-op if series_id is None."""
    if series_id is None:
        return
    try:
        from web.database import SessionLocal
        from web.models import DownloadJob
        with SessionLocal() as db:
            db.add(DownloadJob(
                series_id=series_id,
                issue_number=issue_number,
                search_term=search_term,
                status=status,
                source="scraper",
                filename=os.path.basename(filename) if filename else None,
                error=error,
                finished_at=datetime.now(timezone.utc),
            ))
            db.commit()
    except Exception as exc:
        logging.warning("Failed to record download job: %s", exc)


def _active_job_exists(series_id, issue_number):
    """True if a web-worker job (manual / RSS) is already queued or downloading
    this issue. The scraper skips it then, so the two engines don't race the
    same file into staging (shared .part path) — the loser hit `Errno 2` on the
    vanished .part. Decimal-safe match ('001' == '1', '1.5' ≠ '1').

    shortcut: only covers worker-first. A scraper download already in flight has
    no active job row, so a manual click during it can still collide; close that
    by giving the scraper a start-claim row if it ever recurs."""
    if series_id is None:
        return False
    try:
        from web.database import SessionLocal
        from web.models import DownloadJob
        target = norm_issue_number(issue_number)
        with SessionLocal() as db:
            jobs = db.query(DownloadJob).filter(
                DownloadJob.series_id == series_id,
                DownloadJob.status.in_(["queued", "downloading"]),
            ).all()
        return any(norm_issue_number(j.issue_number) == target for j in jobs)
    except Exception as exc:
        logging.warning("Active-job check failed for series %s #%s: %s", series_id, issue_number, exc)
        return False  # never block a scraper download on a transient DB hiccup


def _handle_download_error(series_id, issue_number, title, exc):
    """Record + log a per-issue download failure and say how the loop should react.

    Returns "break" for a Cloudflare 403 (mirror/series-wide → stop this series and
    let the batch block install what already downloaded) or "continue" for a one-off
    failure (a bad link shouldn't skip the rest of the series). 403 is duck-typed off
    the exception's response so we don't import main (circular)."""
    is_cf_403 = getattr(getattr(exc, "response", None), "status_code", None) == 403
    _record_job(series_id, issue_number, title, "failed", error=str(exc))
    if is_cf_403:
        logging.warning(
            "Cloudflare 403 at %s #%s — stopping this series; installing the "
            "already-downloaded issues now and retrying the rest next run.",
            title, issue_number,
        )
        return "break"
    logging.warning("Download failed for %s #%s: %s — skipping this issue.", title, issue_number, exc)
    return "continue"


def _issue_file_exists(files, normalized_name, formatted_issue_number):
    """True if some file is '<series> #<number>…' where <series> equals the series name
    after normalize_title — so 'Name – Sub', 'Name: Sub' and 'Name - Sub' (colon/dash
    variants of the same title, e.g. folders from older versions) all count as present."""
    tail = re.compile(fr"#{re.escape(formatted_issue_number)}\s*.*\.(cbr|cbz)$", re.IGNORECASE)
    for f in files:
        head, sep, rest = f.partition("#")
        # '(YYYY)' tokens are ignored: 'Name (2026) #1' (older files) and 'Name #1' are the same series.
        head = re.sub(r"\s*\(\d{4}\)", "", head)
        if sep and normalize_title(head.strip()) == normalized_name and tail.match(sep + rest):
            return True
    return False


def check_and_download_comics(
    entry,
    available_comics,
    local_dir,
    *,
    series_id=None,
    monitored_regular=None,
    monitored_annual=None,
    # Legacy kwarg kept for callers that haven't been updated yet
    monitored_set=None,
):
    """Compare available comics with local files and download new ones.

    Downloads all new issues first, then processes metadata in batch at the end.
    series_id: DB id used to write DownloadJob records (None = don't record).
    monitored_regular / monitored_annual: frozenset of issue numbers to download per type.
      None means "all" (default); an empty set means "none selected".
    monitored_set: legacy single-set kwarg; used only if the typed sets are both None.
    """

    # Back-compat: if old callers pass monitored_set, apply it to both types
    if monitored_regular is None and monitored_annual is None and monitored_set is not None:
        monitored_regular = monitored_set
        monitored_annual  = monitored_set

    normalized_series_name = normalize_title(strip_year_suffix(entry[1]))
    normalized_annual_name = normalized_series_name + " annual"

    annual_volume_id = entry[4] if len(entry) > 4 else None
    issue_min = entry[7] if len(entry) > 7 and entry[7] is not None else 1
    issue_max = entry[8] if len(entry) > 8 and entry[8] is not None else None

    ignore_keywords = ['Access', 'Preview', 'TPB']

    existing_files = {f for f in os.listdir(local_dir)}
    # Clean up leftover .part files from interrupted downloads
    for f in list(existing_files):
        if f.endswith(".part"):
            try:
                os.remove(os.path.join(local_dir, f))
                logging.info("Removed orphan .part file: %s", f)
            except OSError as exc:
                logging.warning("Could not remove .part file %s: %s", f, exc)
            existing_files.discard(f)
    annuals_dir = os.path.join(local_dir, "Annuals")
    existing_annual_files = None

    # Collect all (entry, staged_path, issue_number, dest_dir) to process
    # metadata and install into the library in batch at the end.
    downloaded: list[tuple] = []

    # Later volumes with the same name ("Runaways #1 (2017)") share the series search and
    # the staged file name, so a later download overwrote the real issue. Earliest year
    # first + one post per (type, issue number) keeps the series' own volume.
    available_comics = sorted(available_comics, key=lambda t: int(extract_year_from_comic_title(t[0]) or 9999))
    taken_issues = set()

    for title, comic_url in available_comics:

        normalized_title = normalize_title(title)

        base_title_match = re.match(r"^(.*?)\s*#([\d.]+(?:\.\w+)?)\s*\(\d{4}\)", normalized_title)
        if base_title_match:
            base_title = base_title_match.group(1).strip()
        else:
            logging.info(f"Ignoring {title} as it does not have the expected format.")
            continue

        base_title_clean = ' '.join(re.sub(r'\b\d{4}\b', '', base_title).split())

        is_main   = base_title == normalized_series_name
        is_annual = base_title == normalized_annual_name or base_title_clean == normalized_annual_name

        if not is_main and not is_annual:
            logging.info(f"Ignoring {title} as it does not match the series name {entry[1]}.")
            continue

        if is_annual and not annual_volume_id:
            logging.info(f"Ignoring {title} (annual) as no annual volume ID is configured.")
            continue

        if normalized_series_name not in normalized_title:
            logging.info(f"Ignoring {title} as it does not match the series name {entry[1]}.")
            continue

        year_match = extract_year_from_comic_title(title)
        if year_match is None:
            logging.info(f"Year not found in title: {title}. Ignoring.")
            continue

        comic_year = int(year_match)
        if entry[2] and comic_year < int(entry[2]):  # year-less series: no lower bound
            logging.info(f"Ignoring {title} as its year {comic_year} is older than the directory year {entry[2]}.")
            continue

        if any(keyword in title for keyword in ignore_keywords):
            logging.info(f"Ignoring {title} due to unwanted keyword in title.")
            continue

        issue_match = re.search(r"#(\d+(?:\.\d+)?)", title)
        issue_number = issue_match.group(1) if issue_match else "000"
        if "." in issue_number:  # decimal issue e.g. 1.5 -> 001.5 (avoid collision with #1)
            int_part, frac = issue_number.split(".", 1)
            formatted_issue_number = f"{int(int_part):03}.{frac}"
        elif issue_number.isdigit():
            formatted_issue_number = f"{int(issue_number):03}"
        else:
            formatted_issue_number = "000"

        # Apply issue number bounds (decimal-aware so #1.5 is bounded like #1/#2)
        try:
            num = float(issue_number)
        except (ValueError, TypeError):
            num = None
        if num is not None:
            if issue_min is not None and num < issue_min:
                logging.info(f"Ignoring {title}: issue #{issue_number} is below issue_min={issue_min}.")
                continue
            if issue_max is not None and num > issue_max:
                logging.info(f"Ignoring {title}: issue #{issue_number} is above issue_max={issue_max}.")
                continue

        # Apply selective monitoring per type
        monitored = monitored_annual if is_annual else monitored_regular
        if monitored is not None:
            if norm_issue_number(issue_number) not in monitored:
                logging.info(f"Ignoring {title}: issue #{issue_number} not in monitored set.")
                continue

        issue_key = (is_annual, norm_issue_number(issue_number))
        if issue_key in taken_issues:
            logging.info(f"Ignoring {title}: issue #{issue_number} already taken by an earlier-year post (another volume).")
            continue
        taken_issues.add(issue_key)

        if is_annual:
            if existing_annual_files is None:
                os.makedirs(annuals_dir, exist_ok=True)
                os.chown(annuals_dir, PUID, PGID)
                existing_annual_files = {f for f in os.listdir(annuals_dir)}

            annual_series_name = series_file_name(entry[1]) + " Annual"
            annual_entry = (entry[0], annual_series_name, entry[2], annual_volume_id)
            comic_file_regex = re.compile(
                fr"^{re.escape(annual_series_name)}\s*#{formatted_issue_number}\s*.*\.(cbr|cbz)$",
                re.IGNORECASE
            )

            if not (any(comic_file_regex.match(f) for f in existing_annual_files)
                    or _issue_file_exists(existing_annual_files, normalized_annual_name, formatted_issue_number)):
                logging.info(f"New annual found: {title}. Downloading...")
                if _active_job_exists(series_id, issue_number):
                    logging.info("%s already queued/downloading via the web worker — skipping scraper download.", title)
                    continue
                try:
                    download_url = get_comic_download_url(comic_url)
                    if download_url:
                        save_path = download_file(download_url, staging_dir(), annual_series_name, formatted_issue_number, entry[2])
                        downloaded.append((annual_entry, save_path, issue_number, annuals_dir, title))
                        # Job recorded "done" only after install succeeds (batch step below).
                        # ponytail: in-run re-scan dropped — staged files aren't in the
                        # dest until batch install; duplicate issue URLs per run aren't expected.
                    else:
                        logging.warning(f"Download link not found for {title}.")
                        _record_job(series_id, issue_number, title, "failed", error="Download link not found")
                except Exception as exc:
                    if _handle_download_error(series_id, issue_number, title, exc) == "break":
                        break
                    continue
                time.sleep(1)
            else:
                logging.info(f"{title} already exists locally in an alternate format.")

        else:
            comic_file_regex = re.compile(
                fr"^{re.escape(series_file_name(entry[1]))}\s*#{formatted_issue_number}\s*.*\.(cbr|cbz)$",
                re.IGNORECASE
            )

            if not (any(comic_file_regex.match(file) for file in existing_files)
                    or _issue_file_exists(existing_files, normalized_series_name, formatted_issue_number)):
                logging.info(f"New comic found: {title}. Downloading...")
                if _active_job_exists(series_id, issue_number):
                    logging.info("%s already queued/downloading via the web worker — skipping scraper download.", title)
                    continue
                try:
                    download_url = get_comic_download_url(comic_url)
                    if download_url:
                        save_path = download_file(download_url, staging_dir(), entry[1], formatted_issue_number, entry[2])
                        downloaded.append((entry, save_path, issue_number, local_dir, title))
                        # Job recorded "done" only after install succeeds (batch step below).
                        # ponytail: in-run re-scan dropped — staged files aren't in the
                        # dest until batch install; duplicate issue URLs per run aren't expected.
                    else:
                        logging.warning(f"Download link not found for {title}.")
                        _record_job(series_id, issue_number, title, "failed", error="Download link not found")
                except Exception as exc:
                    if _handle_download_error(series_id, issue_number, title, exc) == "break":
                        break
                    continue
                time.sleep(1)
            else:
                logging.info(f"{title} already exists locally in an alternate format.")

    # Process metadata + install into the library for all downloaded issues in batch.
    # Job status is recorded here (not at download time) so a tag/install failure
    # is reflected as "failed" and "done" carries the final installed path.
    if downloaded:
        logging.info(f"Processing metadata for {len(downloaded)} downloaded issue(s)...")
        for proc_entry, save_path, issue_number, dest_dir, title in downloaded:
            staged = save_path
            try:
                staged = process_downloaded_comic(proc_entry, save_path, issue_number)
                installed = install_to_library(staged, dest_dir)
                _record_job(series_id, issue_number, title, "done", filename=installed)
            except Exception as exc:
                logging.error("Failed to process/install %s #%s: %s", title, issue_number, exc)
                _record_job(series_id, issue_number, title, "failed", error=str(exc))
                for path in {save_path, staged}:
                    if not path:
                        continue
                    try:
                        os.remove(path)
                    except OSError:
                        pass
