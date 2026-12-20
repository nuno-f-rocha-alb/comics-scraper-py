"""Minimal Komga client for pushing a reading list (read-list) via its API.

Config is env-only (config.KOMGA_URL / KOMGA_API_KEY). Matching is best-effort:
Komga is searched by series title + year (several volumes share a name), then a book whose metadata.number matches.
Unmatched items are reported rather than failing the whole push.
"""
import logging
import re

import requests

from config import KOMGA_URL, KOMGA_API_KEY
from util import norm_issue_number as _norm_num, strip_year_suffix  # '1' == '001', '1.5' stays distinct

log = logging.getLogger(__name__)
_TIMEOUT = 20


def is_configured() -> bool:
    return bool(KOMGA_URL and KOMGA_API_KEY)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"X-API-Key": KOMGA_API_KEY, "Accept": "application/json"})
    return s



def _title(m: dict) -> str:
    return (m.get("metadata", {}).get("title") or m.get("name", "")).strip()


def _year_of(value) -> int | None:
    """'2015-03-01' -> 2015; anything unparsable -> None."""
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def _pick_series(matches: list[dict], series_name: str, year) -> dict | None:
    """Choose the Komga series for a (name, year). Several volumes share one name ('Spider-Verse' 2015 vs 2019),
    so with a known year the name alone must never decide: a title '(YYYY)' suffix, else the series' first
    release year (+-1), has to agree. No year known -> old behaviour (exact title, else first result)."""
    target = strip_year_suffix(series_name).lower()
    same = [m for m in matches if strip_year_suffix(_title(m)).lower() == target]
    want = _year_of(year)
    if want is None:
        return same[0] if same else (matches[0] if matches else None)
    for m in same:  # title carries the year ("Spider-Verse (2015)")
        suffix = re.search(r"\((\d{4})\)\s*$", _title(m))
        if suffix and int(suffix.group(1)) == want:
            return m
    bare = [m for m in same if not re.search(r"\(\d{4}\)\s*$", _title(m))]  # year-less titles
    for m in bare:
        got = _year_of((m.get("booksMetadata") or {}).get("releaseDate"))
        if got is not None and abs(got - want) <= 1:
            return m
    # A lone year-less series with no release date to contradict it is the best (only) guess.
    if len(same) == 1 and same[0] in bare and _year_of((same[0].get("booksMetadata") or {}).get("releaseDate")) is None:
        return same[0]
    return None


def _book_ids_for_series(s: requests.Session, series_name: str, year=None) -> dict[str, str]:
    """Return {normalised number: book_id} for the Komga series matching name + year."""
    r = s.get(f"{KOMGA_URL}/api/v1/series", params={"search": strip_year_suffix(series_name), "size": 50}, timeout=_TIMEOUT)
    r.raise_for_status()
    chosen = _pick_series(r.json().get("content", []), series_name, year)
    if not chosen:
        return {}
    sid = chosen["id"]
    rb = s.get(f"{KOMGA_URL}/api/v1/series/{sid}/books", params={"size": 2000}, timeout=_TIMEOUT)
    rb.raise_for_status()
    out: dict[str, str] = {}
    for b in rb.json().get("content", []):
        num = b.get("metadata", {}).get("number")
        if num is not None:
            out[_norm_num(num)] = b["id"]
    return out


def push_reading_list(name: str, summary: str, entries: list[tuple]) -> dict:
    """entries: ordered (series_name, number[, year]) tuples. Creates or updates the
    Komga read list by name. Returns {created, matched, unmatched, readlist_id}."""
    if not is_configured():
        raise RuntimeError("Komga not configured")

    s = _session()
    series_cache: dict[tuple, dict[str, str]] = {}
    book_ids: list[str] = []
    unmatched: list[str] = []

    for entry in entries:
        series_name, number = entry[0], entry[1]
        year = entry[2] if len(entry) > 2 else None
        key = (series_name, year)
        if key not in series_cache:
            try:
                series_cache[key] = _book_ids_for_series(s, series_name, year)
            except requests.RequestException as exc:
                log.warning("Komga series lookup failed for %s: %s", series_name, exc)
                series_cache[key] = {}
        bid = series_cache[key].get(_norm_num(number))
        if bid:
            book_ids.append(bid)
        else:
            unmatched.append(f"{series_name} #{number}")

    # Find an existing read list with the same name to update instead of duplicating.
    existing_id = None
    rl = s.get(f"{KOMGA_URL}/api/v1/readlists", params={"search": name, "size": 20}, timeout=_TIMEOUT)
    rl.raise_for_status()
    for r in rl.json().get("content", []):
        if (r.get("name") or "").strip().lower() == name.strip().lower():
            existing_id = r["id"]
            break

    if existing_id:
        resp = s.patch(
            f"{KOMGA_URL}/api/v1/readlists/{existing_id}",
            json={"bookIds": book_ids}, timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        return {"created": False, "matched": len(book_ids), "unmatched": unmatched, "readlist_id": existing_id}

    resp = s.post(
        f"{KOMGA_URL}/api/v1/readlists",
        json={"name": name, "summary": summary, "ordered": True, "bookIds": book_ids},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    new_id = resp.json().get("id") if resp.content else None
    return {"created": True, "matched": len(book_ids), "unmatched": unmatched, "readlist_id": new_id}
