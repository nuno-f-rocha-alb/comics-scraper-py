import shutil
import zipfile
import rarfile
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse
from config import *
from metadata.atomic_write import atomic_write


def norm_issue_number(n) -> str:
    """Normalise an issue number for comparison: '001' == '1' == '1.0', but
    '1.5' stays distinct from '1' (decimal issues must not collide). Use on the
    RSS-matching path where feed/monitored numbers are compared."""
    raw = "" if n is None else str(n).strip()  # keep "0" (don't let falsy 0 → "")
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError, TypeError):
        return raw
    return str(int(value)) if value == value.to_integral_value() else format(value.normalize(), "f")


def staging_dir():
    """Hidden staging folder inside the comics volume (same filesystem as the
    library, so the final landing is an atomic rename). Created on demand."""
    path = os.path.join(COMICS_BASE_DIR, STAGING_SUBDIR)
    os.makedirs(path, exist_ok=True)
    os.chown(path, PUID, PGID)
    return path


def install_to_library(staged_path, dest_dir):
    """Move a finished comic from staging into the library without ever exposing
    a partial file to Komga. Returns the final path."""
    os.makedirs(dest_dir, exist_ok=True)
    os.chown(dest_dir, PUID, PGID)
    final = os.path.join(dest_dir, os.path.basename(staged_path))
    # shutil.move handles staging/dest on different mergerfs branches; the hidden
    # dot-temp + os.replace guarantees the visible final name appears atomically.
    tmp = os.path.join(dest_dir, "." + os.path.basename(staged_path) + ".tmp")
    shutil.move(staged_path, tmp)
    os.replace(tmp, final)  # overwrites an existing file on re-download
    os.chown(final, PUID, PGID)
    return final


def is_getcomics_url(u: str | None) -> bool:
    """True only for https://getcomics.org (or *.getcomics.org) URLs.

    Guards the worker's direct-download path against SSRF: a stored job url is
    later fetched server-side, so a client-supplied url must be allowlisted.
    """
    if not u:
        return False
    try:
        p = urlparse(u)
    except (ValueError, TypeError):
        return False
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "getcomics.org" or host.endswith(".getcomics.org"))


def convert_cbr_to_cbz(cbr_path):
    cbz_path = os.path.splitext(cbr_path)[0] + ".cbz"
    written = 0
    failed = 0

    def write(tmp):
        nonlocal written, failed
        with rarfile.RarFile(cbr_path) as rar, zipfile.ZipFile(tmp, "w") as cbz:
            for file_info in rar.infolist():
                # Directory entries carry no data — rar.open() on them raises
                # "Directory does not have any data". They're implied by the file
                # paths, so skip them; otherwise a single folder entry counts as a
                # failed conversion and the .cbr is kept forever (orphaning staging).
                is_dir = file_info.is_dir() if hasattr(file_info, "is_dir") else file_info.filename.endswith("/")
                if is_dir:
                    continue
                try:
                    with rar.open(file_info) as file:
                        cbz.writestr(file_info.filename, file.read())
                        written += 1
                except Exception as e:
                    logging.error(f"Error converting {cbr_path} to {cbz_path}: {e}")
                    failed += 1
                    continue
        # A partial one (any entry failed) is discarded: it would be missing pages.
        # (Empty zips are ~22 bytes, so we count writes, not file size.)
        return written > 0 and failed == 0

    # Only delete the source CBR on a fully clean conversion.
    if atomic_write(cbz_path, write):
        os.remove(cbr_path)
        logging.info(f"Converted {cbr_path} to {cbz_path}.")
    else:
        logging.error(
            f"Conversion of {cbr_path} incomplete ({written} ok, {failed} failed) "
            f"or output missing — keeping original."
        )
    return cbz_path


def _nested_archive_name(zf):
    """Name of the single archive a zip wraps (besides our ComicInfo.xml), else None."""
    names = [i.filename for i in zf.infolist()
             if not i.is_dir() and os.path.basename(i.filename).lower() != "comicinfo.xml"]
    if len(names) == 1 and names[0].lower().endswith((".cbr", ".cbz", ".rar", ".zip")):
        return names[0]
    return None


class NotASingleIssue(Exception):
    """A download that is a pack of several comics (a collection post), not one issue."""


_COLLECTION_RE = re.compile(r"#\d+(?:\.\d+)?\s*[-\u2010-\u2015]\s*\d|\bTPBs?\b|\bOmnibus\b", re.IGNORECASE)


def is_collection_post(title) -> bool:
    """getcomics post titles that bundle several issues or a collected edition: '#1 \u2013 8 (2015)', '#1-10 + TPBs',
    '(TPB)', 'Omnibus'. Such a post is never 'issue N' of a series, however well its '#N' matches."""
    return bool(_COLLECTION_RE.search(title or ""))


def unwrap_download(path):
    """Normalise a downloaded .zip to a real comic archive and return its new path.

    getcomics serves ".zip" files that are a container around a single .cbr/.cbz (not
    the pages). Extract the inner archive next to `path` (.cbz if it is a zip, else
    .cbr), drop the container. A .zip that really holds the pages is just renamed .cbz.
    Non-.zip paths pass through unchanged."""
    if not path.lower().endswith(".zip"):
        return path
    base = os.path.splitext(path)[0]
    with zipfile.ZipFile(path) as zf:
        packed = [i.filename for i in zf.infolist()
                  if not i.is_dir() and i.filename.lower().endswith((".cbr", ".cbz", ".rar", ".zip"))]
        if len(packed) >= 2:
            raise NotASingleIssue(f"{os.path.basename(path)} holds {len(packed)} comic files (a collection), not a single issue")
        inner = _nested_archive_name(zf)
        if inner is None:
            os.replace(path, base + ".cbz")
            return base + ".cbz"
        tmp = path + ".unwrap"
        with zf.open(inner) as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
    out = base + (".cbz" if zipfile.is_zipfile(tmp) else ".cbr")
    os.remove(path)
    os.replace(tmp, out)
    return out


def repair_nested_cbz(path):
    """Fix a library .cbz that wraps a single .cbr/.cbz (a getcomics .zip wrongly renamed
    .cbz): replace it by the real comic archive, keeping the ComicInfo.xml we wrote.
    Returns True if repaired, False if `path` was fine. The original is only replaced
    after the new file is complete."""
    with zipfile.ZipFile(path) as zf:
        if _nested_archive_name(zf) is None:
            return False
        xml = next((zf.read(i) for i in zf.infolist()
                    if os.path.basename(i.filename).lower() == "comicinfo.xml"), None)
    work = os.path.join(os.path.dirname(path), "." + "repair-" + os.path.splitext(os.path.basename(path))[0] + ".zip")
    result = None
    try:
        shutil.copyfile(path, work)
        result = unwrap_download(work)
        if result.lower().endswith(".cbr"):
            result = convert_cbr_to_cbz(result)
            if not os.path.exists(result) or os.path.exists(os.path.splitext(result)[0] + ".cbr"):
                raise IOError("cbr→cbz conversion incomplete")
        if xml is not None:
            with zipfile.ZipFile(result, "a") as z:
                if not any(os.path.basename(n).lower() == "comicinfo.xml" for n in z.namelist()):
                    z.writestr("ComicInfo.xml", xml)
        os.replace(result, path)
        return True
    finally:
        for f in (work, work + ".unwrap", result, os.path.splitext(work)[0] + ".cbr", os.path.splitext(work)[0] + ".cbz"):
            if f and f != path and os.path.exists(f):
                os.remove(f)


def ensure_cbz(path):
    """Return a .cbz path for `path`, converting a .cbr in place if needed.

    comicapi can read RAR but can only *write* ComicInfo.xml into it via the
    proprietary `rar` binary (not in the image), so any library-facing tag/save
    must operate on a .cbz. Non-.cbr paths pass through unchanged. On a failed or
    partial conversion the .cbr is kept (convert_cbr_to_cbz only deletes the source
    on a clean run), so we return the original path — no worse than today, the
    caller then logs the same tag error rather than a fake success."""
    if not path.lower().endswith(".cbr"):
        return path
    cbz = convert_cbr_to_cbz(path)
    # clean conversion removes the source .cbr; if it's still there it was partial.
    return cbz if not os.path.exists(path) else path


def extract_year_from_comic_title(title):
    """Extracts the release year from the comic title if available, defaults to 'Unknown' otherwise."""

    if re.search(r'\(\d{4}-\d{4}\)', title):
        return None # Return None to indicate that this comic should be ignored

    year_match = re.search(r"\((\d{4})\)", title)
    return year_match.group(1) if year_match else None # Return the year if found


def publisher_folder(publisher) -> str:
    """Library folder of a publisher: PUBLISHER_ALIASES ('DC Comics=DC,DC Studios=DC') or the sanitized name."""
    wanted = (publisher or "").strip().lower()
    for pair in (PUBLISHER_ALIASES or "").split(","):
        alias, sep, folder = pair.partition("=")
        if sep and alias.strip().lower() == wanted and folder.strip():
            return sanitize_filename(folder.strip())
    return sanitize_filename(publisher)


def series_folder_name(series_name, year) -> str:
    """'<name> (<year>)'. A series named 'Midnight Spider-Man (2026)' (suffix kept to tell volumes apart) must
    not become 'Midnight Spider-Man (2026) (2026)': the year is added once."""
    return f"{sanitize_filename(strip_year_suffix(series_name))} ({year})"


def series_file_name(series_name) -> str:
    """Series part of a comic's file name: 'Name #001 (2026).cbz'. Same rule as the folder: the disambiguating
    '(YYYY)' suffix of the series name is not repeated ('Name (2026) #001 (2026)' was redundant)."""
    return sanitize_filename(strip_year_suffix(series_name))


def rename_legacy_series_files(folder, series_name) -> list[str]:
    """'Name (2026) #001 (2026).cbz' -> 'Name #001 (2026).cbz' (also '... Annual #N' inside Annuals/).
    Skips a file whose new name already exists. Returns log lines."""
    old_base, new_base = sanitize_filename(series_name), series_file_name(series_name)
    if old_base == new_base or not os.path.isdir(folder):
        return []
    out = []
    for sub_dir in (folder, os.path.join(folder, "Annuals")):
        if not os.path.isdir(sub_dir):
            continue
        for f in sorted(os.listdir(sub_dir)):
            for tail in (" #", " Annual #"):
                if f.startswith(old_base + tail):
                    new = new_base + f[len(old_base):]
                    dst = os.path.join(sub_dir, new)
                    if os.path.exists(dst):
                        out.append(f"File not renamed, '{new}' already exists in {sub_dir}")
                    else:
                        os.rename(os.path.join(sub_dir, f), dst)
                        out.append(f"Renamed file '{f}' -> '{new}'")
                    break
    return out


def series_path(publisher, series_name, year) -> str:
    return os.path.join(COMICS_BASE_DIR, publisher_folder(publisher), series_folder_name(series_name, year))


def rename_legacy_series_folder(publisher, series_name, year) -> str | None:
    """Move a series folder made under an older naming rule ('<name> (YYYY) (YYYY)', or under the publisher's
    un-aliased folder such as 'DC Studios') to its current path. Returns a log line, or None when there is nothing
    to do. Never merges: if the current folder exists, or several old ones do, it only reports."""
    new = series_path(publisher, series_name, year)
    pub_dirs = {sanitize_filename(publisher), publisher_folder(publisher)}
    names = {f"{sanitize_filename(series_name)} ({year})", series_folder_name(series_name, year)}
    old = [p for p in (os.path.join(COMICS_BASE_DIR, d, n) for d in pub_dirs for n in names)
           if p != new and os.path.isdir(p)]
    if not old:
        return None
    if os.path.exists(new) or len(old) > 1:
        return f"Series folder not moved to '{new}' (already exists / several candidates: {old})"
    os.makedirs(os.path.dirname(new), exist_ok=True)
    os.rename(old[0], new)
    return f"Renamed series folder '{old[0]}' -> '{new}'"


def create_series_directory(entry):
    """Creates a directory path based on publisher, series title, and year."""
    publisher_dir = str(os.path.join(COMICS_BASE_DIR, publisher_folder(entry[0])))
    series_dir = os.path.join(publisher_dir, series_folder_name(entry[1], entry[2]))
    # sanitize_filename leaves dots alone, so a publisher of ".." would climb out
    # of the library. Lexical check (not realpath: library folders may be symlinks).
    base = os.path.normpath(COMICS_BASE_DIR)
    if os.path.commonpath([base, os.path.normpath(series_dir)]) != base:
        raise ValueError(f"Series folder escapes the library: {series_dir!r}")
    # The startup migration may not have run yet (the scraper fires at once): move an old-style folder first,
    # or an empty new one would be created beside it and the series would look empty.
    if not os.path.exists(series_dir):
        msg = rename_legacy_series_folder(entry[0], entry[1], entry[2])
        if msg:
            logging.warning(msg)
    is_new = not os.path.exists(series_dir)
    os.makedirs(series_dir, exist_ok=True)

    # Change ownership
    os.chown(series_dir, PUID, PGID)
    os.chown(publisher_dir, PUID, PGID)

    if is_new:
        logging.info(f"Created directory {series_dir}.")
    return str(series_dir)


_INVALID_CHARS = re.compile(r'[\\/*?"<>|;]')


def sanitize_filename(name: str) -> str:
    """Replace OS-invalid characters so names are safe on Windows and Linux.

    ':' and '/' (common Metron separators) → ' - ' to match the getcomics
    naming convention: "Batman/Superman: World's Finest" → "Batman - Superman - World's Finest"
    All other invalid chars (\\*?"<>|;) → '-'
    Collapses consecutive separators and trims.
    """
    name = re.sub(r'\s*:\s*', ' - ', name)   # "Batman: Year One" → "Batman - Year One"
    name = re.sub(r'\s*/\s*', ' - ', name)   # "Batman/Superman" → "Batman - Superman"
    name = _INVALID_CHARS.sub("-", name)
    name = re.sub(r' - - ', ' - ', name)     # collapse doubled separators
    name = re.sub(r'-{2,}', '-', name)       # collapse consecutive dashes
    name = re.sub(r' {2,}', ' ', name)       # collapse double spaces
    return name.strip(" -")


def strip_year_suffix(name):
    """'Midnight Spider-Man (2026)' -> 'Midnight Spider-Man'. series_name may carry
    a trailing '(YYYY)' for disambiguation; getcomics post titles never do
    ('<name> #N (YYYY)'), so matching and searching must ignore it."""
    return re.sub(r"\s*\(\d{4}\)\s*$", "", name or "").strip()


def normalize_title(title):
    """Normalize a title for comparison: lowercase, strip common prefixes,
    and reduce separators (en-dash, colon, slash) to ' - ' so that
    'Batman/Superman: World's Finest' and 'Batman – Superman – World's Finest'
    both become 'batman - superman - world's finest'."""
    title = title.lower()
    common_prefixes = ["the ", "a ", "an "]
    for prefix in common_prefixes:
        if title.startswith(prefix):
            title = title[len(prefix):]
    title = title.replace("–", "-").replace("—", "-")  # en/em dash → hyphen (keeps spaces)
    title = title.replace("’", "'").replace("‘", "'")  # curly apostrophe → straight (WordPress wptexturize)
    title = re.sub(r'\s*/\s*', ' - ', title)  # "/" → " - "
    title = re.sub(r'\s*:\s*', ' - ', title)  # ":" → " - "
    title = re.sub(r' {2,}', ' ', title)      # collapse double spaces
    return title.strip()


def year_plausible(post_year, series_year, target_num) -> bool:
    """False when a getcomics post's year is clearly another volume of the same name (a 2019 'Spider-Verse #1'
    for the 2015 series). A run keeps its start year for a while (issues of a 2015 series are titled (2015),
    (2016)…), so allow one year before the start and about one year per ~10 issues after. Anything unknown → True."""
    try:
        start = int(series_year)
        post = int(post_year)
        n = int(float(target_num))
    except (TypeError, ValueError):
        return True
    return start - 1 <= post <= start + 1 + n // 10


def fold_search_term(term):
    """Fold typographic quotes/dashes to ASCII before querying getcomics.org.

    getcomics' search returns ZERO results for a query containing a curly
    apostrophe (sent as %E2%80%99), so a name copied from getcomics/Metron
    (e.g. "Shadow’s" with U+2019) finds nothing until it is straightened.
    Unlike normalize_title this preserves case/words — it only sanitises the
    query, it doesn't normalise for comparison."""
    return (term.replace("’", "'").replace("‘", "'")
                .replace("“", '"').replace("”", '"')
                .replace("—", "-").replace("–", "-"))