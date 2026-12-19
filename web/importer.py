"""Manual comic import: detect series/number from a file, then stage → tag → install.

Detection is pure (no DB/network) so it is unit-testable; the upload/commit
plumbing lives further down and is wired to routes in web/app.py."""
import re

_YEAR = re.compile(r"\((19|20)\d{2}\)")
_NUM_PATTERNS = (
    re.compile(r"#\s*(\d+(?:\.\d+)?)"),                 # explicit "#12" / "#1.5"
    re.compile(r"(\d+)\s*\(of\s*\d+\)", re.IGNORECASE),  # "004 (of 009)" miniseries
    re.compile(r"(\d+)\s*\(\d{4}\)"),                   # "012 (2020)"
)


def _split_stem(stem: str) -> tuple[str, str | None]:
    """(series part, issue number) from a filename stem; number None if unfound."""
    for pat in _NUM_PATTERNS:
        m = pat.search(stem)
        if m:
            return stem[: m.start()], m.group(1)
    # Last bare 1-3 digit number (4 digits are years) — "Series 004 (Digital)".
    nums = list(re.finditer(r"\b(\d{1,3})\b", stem))
    if nums:
        return stem[: nums[-1].start()], nums[-1].group(1)
    return stem, None


def _clean_series(part: str) -> str:
    part = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", part)  # (2015) (Digital) [group]
    part = part.replace("_", " ")
    return re.sub(r"\s+", " ", part).strip(" -–.,")


def detect_comic(filename: str, comicinfo: dict | None = None) -> dict:
    """Series/number/year/publisher for an uploaded file. ComicInfo.xml wins when
    it has Series + Number; the filename fills anything it lacks (notably the
    series start year — ComicInfo's Year is the issue's year)."""
    import os
    stem = os.path.splitext(os.path.basename(filename))[0].replace("_", " ")
    part, fname_num = _split_stem(stem)
    ym = _YEAR.search(stem)
    fname_year = int(ym.group(0)[1:-1]) if ym else None
    info = comicinfo or {}
    ci_series = (info.get("Series") or "").strip()
    ci_number = (info.get("Number") or "").strip()
    if ci_series and ci_number:
        return {
            "series": ci_series,
            "number": ci_number,
            "year": fname_year,
            "publisher": (info.get("Publisher") or "").strip() or None,
            "source": "comicinfo",
        }
    return {
        "series": _clean_series(part),
        "number": fname_num,
        "year": fname_year,
        "publisher": None,
        "source": "filename",
    }


# ───────────────────────── upload / analyse / commit ─────────────────────────
import logging
import os
import shutil
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from web.database import SessionLocal
from web.models import ReadingListItem, Series
from util import norm_issue_number

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/import")

MAX_FILE = 1 << 30                 # 1 GiB per file
MAX_TOKENS = 50
STALE_SECONDS = 24 * 3600
DISK_MARGIN = 256 << 20
MAX_UNPACKED = 2 << 30             # rar-bomb guard (sum of entry sizes)
MAX_RAR_ENTRIES = 20000
MAX_COMICINFO = 1 << 20
_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")

# token -> {filename, dir, path, ext, detected, state, final, detail, created}
# state: staged | queued | processing | done | skipped | error
_lock = threading.Lock()
_tokens: dict[str, dict] = {}
_running = False


def import_root() -> str:
    from util import staging_dir
    root = os.path.join(staging_dir(), "import")
    os.makedirs(root, exist_ok=True)
    return root


def _rm_token_dir(path: str | None) -> None:
    if path:
        shutil.rmtree(path, ignore_errors=True)


_TERMINAL = ("done", "skipped", "error")
RESULT_SECONDS = 3600  # how long a finished item's result stays pollable


def purge_stale(now: float | None = None) -> None:
    """Drop staged (never committed) uploads older than 24 h and results older than 1 h."""
    now = now or time.time()
    with _lock:
        old = [t for t, r in _tokens.items()
               if (r["state"] == "staged" and now - r["created"] > STALE_SECONDS)
               or (r["state"] in _TERMINAL and now - r.get("finished", r["created"]) > RESULT_SECONDS)]
        dirs = [_tokens.pop(t)["dir"] for t in old]
    for d in dirs:
        _rm_token_dir(d)


def read_comicinfo_xml(path: str) -> dict:
    """Series/Number/Year/Publisher from a cbz's ComicInfo.xml — bounded and
    failure-proof (any problem → {} so detection falls back to the filename)."""
    try:
        with zipfile.ZipFile(path) as z:
            info = next((i for i in z.infolist() if i.filename.lower() == "comicinfo.xml"), None)
            if not info or info.file_size > MAX_COMICINFO:
                return {}
            root = ET.fromstring(z.read(info))
        return {k: (root.findtext(k) or "").strip() for k in ("Series", "Number", "Year", "Publisher")}
    except Exception:
        return {}


def valid_number(n) -> str | None:
    """Normalised issue number, or None if it isn't a non-negative finite decimal."""
    try:
        d = Decimal(str(n).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0 or len(str(n).strip()) > 10:
        return None
    return norm_issue_number(str(n).strip())


def _existing_files(s: Series, num: str) -> list[str]:
    from web.app import _series_dir
    folder = _series_dir(s)
    if not os.path.isdir(folder):
        return []
    out = []
    for f in os.listdir(folder):
        m = re.search(r"#(\d+(?:\.\d+)?)", f)
        if f.lower().endswith((".cbz", ".cbr")) and m and norm_issue_number(m.group(1)) == num:
            out.append(os.path.join(folder, f))
    return out


def _local_candidates(db, name: str, year: int | None) -> tuple[list[Series], Series | None]:
    """Same-name local series; the pick is exact (name, year), else the sole one."""
    rows = db.query(Series).filter(Series.series_name.ilike(name.strip())).all() if name else []
    pick = next((s for s in rows if year is not None and s.year == year), None)
    if pick is None and len(rows) == 1:
        pick = rows[0]
    return rows, pick


def _issue_meta(metron_series_id: int | None, number: str) -> dict | None:
    """Title + store date from Metron (block=False — request thread). None on any failure."""
    if not metron_series_id:
        return None
    from config import METRON_BASE_URL
    from metadata.metron_client import get as metron_get
    try:
        res = metron_get(f"{METRON_BASE_URL}/issue/", series_id=metron_series_id, number=number, block=False).json().get("results", [])
        if not res:
            return None
        issue = metron_get(f"{METRON_BASE_URL}/issue/{res[0]['id']}/", block=False).json()
        name = issue.get("name")
        return {
            "title": ", ".join(name) if isinstance(name, list) else (name or ""),
            "store_date": issue.get("store_date") or issue.get("cover_date") or "",
        }
    except Exception:
        return None


def describe(db, series_id: int | None, metron_series_id: int | None, number: str | None) -> dict:
    """Resolved series (local by id or Metron id), the issue's Metron title/date
    and the library file that already holds that number."""
    s = db.get(Series, series_id) if series_id else None
    if s is None and metron_series_id:
        s = db.query(Series).filter(Series.metron_series_id == metron_series_id).first()
    num = valid_number(number) if number else None
    msid = (s.metron_series_id if s else None) or metron_series_id
    exists = None
    if s and num is not None:
        files = _existing_files(s, num)
        exists = os.path.basename(files[0]) if files else None
    return {
        "series_id": s.id if s else None,
        "metadata": _issue_meta(msid, num) if num is not None else None,
        "exists": exists,
    }


def analyze(db, rec: dict) -> dict:
    """Detection + series match + issue metadata for one staged upload."""
    from metadata.metron_client import RateLimitedError
    info = read_comicinfo_xml(rec["path"]) if rec["ext"] == ".cbz" else {}
    det = detect_comic(rec["filename"], info)
    num = valid_number(det["number"]) if det["number"] else None
    rows, pick = _local_candidates(db, det["series"], det["year"])
    local = [{"id": s.id, "publisher": s.publisher, "name": s.series_name, "year": s.year} for s in rows]
    metron, rate_limited, msid = [], False, None
    if pick is None and det["series"]:
        from web.app import _metron_search_json
        try:
            metron = _metron_search_json(det["series"], db)
        except RateLimitedError:
            rate_limited = True
        except Exception as exc:
            log.warning("Import: Metron search failed for %r: %s", det["series"], exc)
        exact = [m for m in metron
                 if (m.get("name") or "").casefold() == det["series"].casefold()
                 and det["year"] is not None and m.get("year_began") == det["year"]]
        if len(exact) == 1:
            msid = exact[0]["id"]
    d = describe(db, pick.id if pick else None, msid, num)
    return {
        "token": rec["token"], "filename": rec["filename"], "detected": {**det, "number": num or det["number"]},
        "match": {"series_id": d["series_id"], "metron_series_id": msid, "local": local,
                  "metron": metron, "rate_limited": rate_limited},
        "metadata": d["metadata"], "exists": d["exists"], "number_valid": num is not None,
    }


def _get_db():
    with SessionLocal() as db:
        yield db


from fastapi import Depends  # noqa: E402


@router.put("/upload")
async def upload(request: Request, filename: str = "", db=Depends(_get_db)):
    base = os.path.basename(filename or "")
    if os.path.splitext(base)[1].lower() not in (".cbz", ".cbr"):
        raise HTTPException(status_code=400, detail="Only .cbz / .cbr files are accepted.")
    cl = request.headers.get("content-length")
    declared = int(cl) if cl and cl.isdigit() else 0
    if declared > MAX_FILE:
        raise HTTPException(status_code=413, detail="File too large (max 1 GiB).")
    await run_in_threadpool(purge_stale)
    root = await run_in_threadpool(import_root)
    with _lock:
        if sum(r["state"] not in _TERMINAL for r in _tokens.values()) >= MAX_TOKENS:
            raise HTTPException(status_code=429, detail="Too many pending imports — commit or remove some first.")
    if shutil.disk_usage(root).free < declared + DISK_MARGIN:
        raise HTTPException(status_code=507, detail="Not enough free disk space.")

    token = uuid.uuid4().hex
    tokdir = os.path.join(root, token)
    os.makedirs(tokdir)
    path = os.path.join(tokdir, "source.part")
    ok = False
    try:
        size, head, buf = 0, b"", bytearray()
        with open(path, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_FILE:
                    raise HTTPException(status_code=413, detail="File too large (max 1 GiB).")
                if len(head) < 4:
                    head += chunk[: 4 - len(head)]
                buf += chunk
                if len(buf) >= 1 << 20:
                    await run_in_threadpool(fh.write, bytes(buf))
                    buf.clear()
            if buf:
                await run_in_threadpool(fh.write, bytes(buf))
        if head == b"PK\x03\x04":
            ext = ".cbz"
        elif head == b"Rar!":
            ext = ".cbr"
        else:
            raise HTTPException(status_code=400, detail="Not a zip/rar comic archive.")
        final = os.path.join(tokdir, "source" + ext)  # client name never touches the disk
        os.replace(path, final)
        rec = {"token": token, "filename": base, "dir": tokdir, "path": final, "ext": ext,
               "state": "staged", "final": None, "detail": None, "created": time.time()}
        out = await run_in_threadpool(analyze, db, rec)
        with _lock:
            _tokens[token] = rec
        ok = True
        return out
    except HTTPException:
        raise
    except Exception as exc:  # incl. client disconnect mid-stream
        log.warning("Import upload failed: %s", exc)
        raise HTTPException(status_code=400, detail="Upload failed.")
    finally:
        if not ok:
            _rm_token_dir(tokdir)


def _staged(token: str) -> dict:
    if not _TOKEN_RE.match(token):
        raise HTTPException(status_code=404)
    with _lock:
        rec = _tokens.get(token)
        if not rec:
            raise HTTPException(status_code=404)
        if rec["state"] != "staged":
            raise HTTPException(status_code=409, detail="This file is already being imported.")
        return rec


class ResolveBody(BaseModel):
    series_id: int | None = None
    metron_series_id: int | None = None
    number: str | None = None


@router.post("/{token}/resolve")
def resolve(token: str, body: ResolveBody, db=Depends(_get_db)):
    _staged(token)
    return describe(db, body.series_id, body.metron_series_id, body.number)


@router.delete("/{token}")
def discard(token: str):
    rec = _staged(token)
    with _lock:
        _tokens.pop(token, None)
    _rm_token_dir(rec["dir"])
    return {"ok": True}


class NewSeries(BaseModel):
    publisher: str
    series_name: str
    year: int


class CommitItem(BaseModel):
    token: str
    number: str
    series_id: int | None = None
    metron_series_id: int | None = None
    new_series: NewSeries | None = None
    overwrite: bool = False


class CommitBody(BaseModel):
    items: list[CommitItem]


@router.post("/commit")
def commit(body: CommitBody):
    global _running
    if not body.items:
        raise HTTPException(status_code=400, detail="Nothing to import.")
    with _lock:
        if _running:
            raise HTTPException(status_code=409, detail="An import is already running.")
    for it in body.items:
        if valid_number(it.number) is None:
            raise HTTPException(status_code=400, detail=f"Invalid issue number {it.number!r}.")
        if sum(x is not None for x in (it.series_id, it.metron_series_id, it.new_series)) != 1:
            raise HTTPException(status_code=400, detail="Give exactly one of series_id, metron_series_id, new_series.")
        if it.new_series:
            from util import sanitize_filename
            for part in (it.new_series.publisher, it.new_series.series_name):
                clean = sanitize_filename(part.strip())
                if not clean or set(clean) <= {"."}:  # blank, ".", ".." would map onto/above the library root
                    raise HTTPException(status_code=400, detail="New series needs a valid publisher and name.")
    tokens = [it.token for it in body.items]
    if len(set(tokens)) != len(tokens):
        raise HTTPException(status_code=400, detail="Each file can only be listed once.")
    with _lock:
        # verified and flipped under ONE lock hold: a concurrent delete/purge can't slip in between
        if _running:
            raise HTTPException(status_code=409, detail="An import is already running.")
        for t in tokens:
            if not _TOKEN_RE.match(t) or t not in _tokens:
                raise HTTPException(status_code=404, detail="Unknown file — upload it again.")
            if _tokens[t]["state"] != "staged":
                raise HTTPException(status_code=409, detail="This file is already being imported.")
        for t in [t for t, r in _tokens.items() if r["state"] in _TERMINAL]:
            del _tokens[t]  # results of the previous batch were already shown
        for t in tokens:
            _tokens[t]["state"] = "queued"
        _running = True
    try:
        threading.Thread(target=_run_batch, args=(body.items,), daemon=True, name="comic-import").start()
    except Exception:
        with _lock:
            _running = False
        raise
    return {"started": True}


@router.get("/status")
def status():
    with _lock:
        items = [
            {"token": t, "filename": r["filename"], "status": r["state"], "final": r["final"], "detail": r["detail"]}
            for t, r in _tokens.items() if r["state"] != "staged"
        ]
        return {"running": _running, "items": items}


def _set(token: str, **kw) -> None:
    with _lock:
        if token in _tokens:
            if kw.get("state") in _TERMINAL:
                kw["finished"] = time.time()
            _tokens[token].update(kw)


def _run_batch(items: list[CommitItem]) -> None:
    global _running
    try:
        for it in items:
            _set(it.token, state="processing")
            try:
                final, detail = _install_one(it)
                _set(it.token, state="done" if final else "skipped", final=final, detail=detail)
            except Exception as exc:
                log.exception("Import of %s failed", it.token)
                _set(it.token, state="error", detail=str(exc) or exc.__class__.__name__)
            with _lock:
                rec = _tokens.get(it.token)
            if rec:
                _rm_token_dir(rec["dir"])
    finally:
        with _lock:
            _running = False


def _check_rar(path: str) -> None:
    """Reject a rar that would unpack to an absurd size/entry count (bomb guard)."""
    import rarfile
    with rarfile.RarFile(path) as rar:
        infos = rar.infolist()
        if len(infos) > MAX_RAR_ENTRIES or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise IOError("Archive unpacks to too much data — refusing to convert.")


def _resolve_series(db, it: CommitItem) -> Series:
    from web.app import _create_or_get_series_from_metron
    if it.series_id is not None:
        s = db.get(Series, it.series_id)
        if not s:
            raise IOError("Series no longer exists.")
        return s
    if it.metron_series_id is not None:
        s = db.query(Series).filter(Series.metron_series_id == it.metron_series_id).first()
        if s:
            return s
        before = {sid for (sid,) in db.query(Series.id)}
        s = _create_or_get_series_from_metron(it.metron_series_id, db, block=True)
        if not s:
            raise IOError("Could not create the series from Metron.")
        if s.id not in before:
            s.enabled = False  # created by an import → paused, nothing monitored
        db.commit()
        return s
    ns = it.new_series
    pub, name = ns.publisher.strip(), ns.series_name.strip()
    try:
        s = Series(publisher=pub, series_name=name, year=ns.year, enabled=False)
        db.add(s)
        db.commit()
    except IntegrityError:
        db.rollback()
        s = db.query(Series).filter(Series.publisher == pub, Series.series_name == name, Series.year == ns.year).one()
    return s


def _link_items_for_series(db, s: Series) -> None:
    """Point unlinked reading-list items for this series at it (local match, no Metron)."""
    q = db.query(ReadingListItem).filter(
        ReadingListItem.series_id.is_(None), ReadingListItem.series_name.ilike(s.series_name)
    )
    for ri in q.all():
        if ri.series_year is None or ri.series_year == s.year:
            ri.series_id = s.id
            ri.metron_series_id = s.metron_series_id
            ri.cv_series_id = s.comicvine_volume_id
    db.commit()


def _install_one(it: CommitItem) -> tuple[str | None, str | None]:
    """Stage → rename → convert/tag → install one file. (final name, note)."""
    from downloader.process_downloaded_comic import process_downloaded_comic
    from retag_comics import expected_filename, has_metadata
    from util import create_series_directory, install_to_library
    with _lock:
        rec = dict(_tokens[it.token])
    num = valid_number(it.number)
    with SessionLocal() as db:
        s = _resolve_series(db, it)
        old = _existing_files(s, num)  # re-checked now: a download may have landed since the preview
        if old and not it.overwrite:
            return None, f"already in library ({os.path.basename(old[0])})"
        entry = s.to_scraper_tuple()
        if rec["ext"] == ".cbr":
            _check_rar(rec["path"])
        staged = os.path.join(rec["dir"], expected_filename(entry, num, rec["ext"]))
        os.replace(rec["path"], staged)
        staged = process_downloaded_comic(entry, staged, num)
        note = None if has_metadata(staged) else "installed untagged (no metadata found)"
        for f in old:  # overwrite: drop the old copy even if it was named differently
            try:
                os.remove(f)
            except OSError:
                pass
        final = install_to_library(staged, create_series_directory(entry))
        _link_items_for_series(db, s)
        return os.path.basename(final), note
