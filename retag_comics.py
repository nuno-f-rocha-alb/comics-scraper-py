"""
Scan the local comics library and (re)tag CBZ files with Metron/ComicVine metadata.

Usage:
  python retag_comics.py                       # tag files missing metadata
  python retag_comics.py --force               # retag everything
  python retag_comics.py --dry-run             # show what would be tagged without writing
  python retag_comics.py --series "Batman"     # limit to one series (partial match)
"""
import argparse
import os
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

from comicapi.comicarchive import ComicArchive, load_archive_plugins
from comicapi.comicinfoxml import ComicInfoXml

from config import COMICS_BASE_DIR, PUID, PGID
from metadata.get_comic_metadata import get_comic_metadata
from metadata.tag_cbz_file import tag_cbz_file
from util import ensure_cbz
import logging

# Plugin loading fills a global list and isn't thread-safe: do it once, before any precheck thread.
load_archive_plugins()

PRECHECK_WORKERS = 8
_PAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def _zip_has_metadata(path: str) -> bool | None:
    """has_metadata for a plain readable zip, opened once; mirrors comicapi 3.2.0. None = let comicapi decide."""
    try:
        with open(path, "rb") as fp:
            if fp.read(4) != b"PK\x03\x04":
                return None
            with zipfile.ZipFile(fp) as zf:
                names = [i.filename for i in zf.infolist() if not i.is_dir()]
                # comicapi looks for a RAR signature in the first 2 MB before it tries zip
                if any(n.lower().endswith((".rar", ".cbr")) for n in names):
                    return None
                if not any(os.path.splitext(n)[1].casefold() in _PAGE_EXTS and os.path.basename(n)[0] != "."
                           for n in names):
                    return False
                if "ComicInfo.xml" not in names:
                    return False
                raw = zf.read("ComicInfo.xml")
    except Exception:
        return None
    # parsed outside the try: a parse error propagates, as it does through comicapi
    return bool(raw) and bool(ComicInfoXml().metadata_from_string(raw).series)


def has_metadata(cbz_path: str) -> bool:
    found = _zip_has_metadata(cbz_path)
    if found is None:
        found = bool(ComicArchive(cbz_path).read_metadata(1).series)
    return found


def _issue_number(filename: str) -> str | None:
    name = os.path.splitext(filename)[0]
    # Prefer explicit "#NNN" (decimals like #1.5 preserved, not truncated to #1)
    m = re.search(r"#(\d+(?:\.\d+)?)", name)
    if m:
        n = m.group(1)
        return str(float(n)) if "." in n else str(int(n))
    # "NNN (of MM)" — miniseries format: the issue number precedes "(of N)"
    m = re.search(r"(\d+)\s*\(of\s*\d+\)", name, re.IGNORECASE)
    if m:
        return str(int(m.group(1)))
    # "NNN (YYYY)" — number immediately before a year in parens
    m = re.search(r"(\d+)\s*\(\d{4}\)", name)
    if m:
        return str(int(m.group(1)))
    # Fallback: last 1-3 digit number (avoids matching 4-digit years)
    candidates = re.findall(r"\b(\d{1,3})\b", name)
    if candidates:
        return str(int(candidates[-1]))
    return None


def expected_filename(entry: tuple, issue_number: str, ext: str) -> str:
    from util import series_file_name
    if "." in issue_number:  # decimal issue e.g. 1.5 -> 001.5 (matches downloader naming)
        int_part, frac = issue_number.split(".", 1)
        formatted = f"{int(int_part):03d}.{frac}"
    else:
        formatted = f"{int(issue_number):03d}"
    return f"{series_file_name(entry[1])} #{formatted} ({entry[2]}){ext}"


def retag_directory(entry: tuple, directory: str, force: bool = False, dry_run: bool = False) -> tuple[int, int]:
    """Tag CBZ files in a directory. Returns (tagged, skipped)."""
    tagged = skipped = 0
    filenames = [f for f in sorted(os.listdir(directory)) if f.lower().endswith((".cbz", ".cbr"))]

    # Prechecks only read, so they run ahead in threads (slow NFS). Not with a .cbr around: converting it
    # can overwrite a sibling .cbz between that file's check and its use.
    pool = ThreadPoolExecutor(PRECHECK_WORKERS)
    checks = {}
    try:
        if not force and not any(f.lower().endswith(".cbr") for f in filenames):
            checks = {f: pool.submit(has_metadata, os.path.join(directory, f))
                      for f in filenames if _issue_number(f)}

        for filename in filenames:
            issue_number = _issue_number(filename)
            if not issue_number:
                logging.warning(f"Could not parse issue number from: {filename}")
                continue

            cbz_path = os.path.join(directory, filename)

            if not force and (checks[filename].result() if filename in checks else has_metadata(cbz_path)):
                skipped += 1
                continue

            if dry_run:
                logging.info(f"[DRY RUN] Would tag: {cbz_path}")
                tagged += 1
                continue

            metadata = get_comic_metadata(entry, issue_number)
            if metadata:
                cbz_path = ensure_cbz(cbz_path)  # convert .cbr first — CIX can't be written into RAR
                tag_cbz_file(cbz_path, metadata)
                os.chown(cbz_path, PUID, PGID)
                tagged += 1
            else:
                logging.warning(f"No metadata found for {filename}")
    finally:
        pool.shutdown(cancel_futures=True)

    return tagged, skipped


def retag_series(entry: tuple, force: bool = False, dry_run: bool = False):
    """Tag all CBZ files for a series entry (main issues + annuals if configured)."""
    from util import publisher_folder, series_folder_name
    series_dir = os.path.join(COMICS_BASE_DIR, publisher_folder(entry[0]), series_folder_name(entry[1], entry[2]))

    if not os.path.exists(series_dir):
        logging.info(f"Not found locally, skipping: {series_dir}")
        return

    logging.info(f"Scanning: {entry[1]} ({entry[2]})")
    tagged, skipped = retag_directory(entry, series_dir, force, dry_run)
    logging.info(f"  Main — tagged: {tagged}, skipped: {skipped}")

    annual_volume_id = entry[4] if len(entry) > 4 else None
    if annual_volume_id:
        annuals_dir = os.path.join(series_dir, "Annuals")
        if os.path.exists(annuals_dir):
            # Full 7-slot shape: swap only series name + CV volume to the annual's.
            # metron_series_id/getcomics override are nulled — the main series' Metron
            # id would mis-resolve annuals; Metron finds the annual via its CV id at [3].
            annual_entry = (entry[0], f"{entry[1]} Annual", entry[2], annual_volume_id, None, None, None)
            tagged, skipped = retag_directory(annual_entry, annuals_dir, force, dry_run)
            logging.info(f"  Annuals — tagged: {tagged}, skipped: {skipped}")


def load_series_from_db() -> list[tuple]:
    """Load ALL series from the DB (enabled and paused) for library scanning."""
    from web.database import SessionLocal
    from web.models import Series
    db = SessionLocal()
    try:
        rows = db.query(Series).order_by(Series.publisher, Series.series_name).all()
        return [s.to_scraper_tuple() for s in rows]
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description="Retag comics with Metron/ComicVine metadata")
    parser.add_argument("--force", action="store_true", help="Retag even if metadata already exists")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be tagged without writing")
    parser.add_argument("--series", metavar="NAME", help="Only process series whose name contains NAME")
    args = parser.parse_args()

    series_list = load_series_from_db()

    if args.series:
        series_list = [e for e in series_list if args.series.lower() in e[1].lower()]
        if not series_list:
            logging.warning(f"No series matching '{args.series}' found in DB")
            return

    for entry in series_list:
        retag_series(entry, force=args.force, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
