"""code-revamp U1 — backend correctness fixes (specs/code-revamp.md)."""
import os

import pytest

import web.app as appmod
import web.worker as worker
from web.models import DownloadJob, MetronCache, MonitoredIssue, ReadingListItem, Series, monitored_sets


def _series(db, **kw):
    kw.setdefault("publisher", "Image")
    kw.setdefault("series_name", "Spawn")
    kw.setdefault("year", 1992)
    s = Series(**kw)
    db.add(s)
    db.commit()
    return s


def _mon(db, s, num, itype="regular"):
    db.add(MonitoredIssue(series_id=s.id, issue_number=str(num), issue_type=itype))
    db.commit()


# ── 1. series delete cascades ────────────────────────────────────────────────
@pytest.mark.parametrize("bulk", [False, True])
def test_series_delete_removes_dependents(client, db, bulk):
    s = _series(db)
    _mon(db, s, 1)
    db.add(DownloadJob(series_id=s.id, issue_number="1", search_term="x", status="failed"))
    db.add(ReadingListItem(reading_list_id=1, metron_issue_id=9, series_id=s.id))
    db.commit()

    if bulk:
        r = client.post("/api/series/bulk/delete", json={"ids": [s.id]})
    else:
        r = client.delete(f"/api/series/{s.id}")
    assert r.status_code == 200

    db.expire_all()
    assert db.query(MonitoredIssue).count() == 0
    assert db.query(DownloadJob).count() == 0
    assert db.query(ReadingListItem).one().series_id is None


# ── 2. pause recompute sees the row just added ───────────────────────────────
def test_monitor_toggle_recomputes_pause_with_pending_row(client, db, comic_file):
    # Ended, issues 1-2 local, regular monitoring = {1}. Monitoring #3 (no file)
    # must resume the series — computed from the row this request adds.
    # Unique name: comic_file folders persist across tests in the shared temp dir.
    s = _series(db, series_name="Pause Probe", status="Completed", total_issues=3, enabled=False)
    _mon(db, s, 1)
    comic_file(s, "Pause Probe #001 (1992).cbz")
    comic_file(s, "Pause Probe #002 (1992).cbz")

    r = client.post(f"/api/series/{s.id}/issues/3/monitor")
    assert r.json() == {"monitored": True}
    db.expire_all()
    assert db.get(Series, s.id).enabled is True


# ── 3. per-type monitoring ───────────────────────────────────────────────────
def test_monitored_sets_are_per_type_and_normalised(db):
    s = _series(db)
    assert monitored_sets(db, s.id) == (None, None)
    _mon(db, s, "001", "annual")
    assert monitored_sets(db, s.id) == (None, {"1"})   # annual rows don't narrow regular
    _mon(db, s, "1.50")
    assert monitored_sets(db, s.id) == ({"1.5"}, {"1"})


def test_scraper_load_series_annual_rows_keep_regular_monitor_all(db):
    import main
    s = _series(db)
    _mon(db, s, 1, "annual")
    (_, _, regular, annual), = main._load_series()
    assert regular is None
    assert annual == frozenset({"1"})


def test_rss_gate_ignores_annual_rows(db):
    from comic_search.rss_monitor import _issue_is_monitored
    s = _series(db)
    _mon(db, s, 1, "annual")
    assert _issue_is_monitored(db, s, "7")


# ── 4. reading list doesn't narrow a monitor-all series ──────────────────────
def test_reading_list_add_leaves_monitor_all_series_alone(client, db, metron_get):
    s = _series(db, series_name="Absolute Batman", year=2024, metron_series_id=50)
    metron_get([
        {"name": "List"},
        {"next": None, "results": [{"order": 1, "issue_type": "Core Issue", "issue": {
            "id": 11, "number": "3", "series": {"name": "Absolute Batman", "year_began": 2024}}}]},
    ])
    assert client.post("/api/reading-lists", json={"metron_id": 7}).status_code == 201
    db.expire_all()
    assert db.query(MonitoredIssue).filter(MonitoredIssue.series_id == s.id).count() == 0
    detail = client.get("/api/reading-lists").json()["reading_lists"][0]
    assert detail["total"] == 1


def test_reading_list_add_extends_selective_series(client, db, metron_get):
    s = _series(db, series_name="Absolute Batman", year=2024, metron_series_id=50)
    _mon(db, s, 1)
    metron_get([
        {"name": "List"},
        {"next": None, "results": [{"order": 1, "issue_type": "Core Issue", "issue": {
            "id": 11, "number": "3", "series": {"name": "Absolute Batman", "year_began": 2024}}}]},
    ])
    client.post("/api/reading-lists", json={"metron_id": 7})
    db.expire_all()
    assert monitored_sets(db, s.id)[0] == {"1", "3"}


# ── 5. decimal-safe matching ─────────────────────────────────────────────────
class _Resp:
    status_code = 200

    def __init__(self, titles):
        self.text = "".join(
            f'<div class="post-info"><h1 class="post-title"><a href="https://getcomics.org/{i}">{t}</a></h1></div>'
            for i, t in enumerate(titles)
        )


def test_search_does_not_match_decimal_post_for_integer_issue(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: _Resp(["Spawn #1.5 (1992)", "Spawn #1 (1992)"]))
    url, title = worker._search_for_issue("Spawn", "spawn", "1", "1", None)
    assert title == "Spawn #1 (1992)"


def test_search_finds_decimal_issue(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: _Resp(["Spawn #1 (1992)", "Spawn #1.5 (1992)"]))
    url, title = worker._search_for_issue("Spawn", "spawn", "1.5", "1.5", None)
    assert title == "Spawn #1.5 (1992)"


def test_scraper_monitored_decimal_issue_downloads(tmp_path, monkeypatch):
    import downloader.check_and_download_comics as cdc
    got = []
    monkeypatch.setattr(cdc, "get_comic_download_url", lambda u: got.append(u) or None)
    monkeypatch.setattr(cdc.time, "sleep", lambda s: None)
    entry = ("Image", "Spawn", "1992", None, None, None, None, 1, None)
    cdc.check_and_download_comics(
        entry, [("Spawn #1.5 (1992)", "u15"), ("Spawn #1 (1992)", "u1")], str(tmp_path),
        monitored_regular=frozenset({"1.5"}),
    )
    assert got == ["u15"]


def test_issue_download_dedups_normalised_number(client, db, monkeypatch):
    monkeypatch.setattr(worker, "enqueue", lambda j: None)
    s = _series(db)
    db.add(DownloadJob(series_id=s.id, issue_number="1", search_term="x", status="queued"))
    db.commit()
    client.post(f"/api/series/{s.id}/issues/001/download")
    assert db.query(DownloadJob).count() == 1


# ── 6. partial cbr→cbz never installs ────────────────────────────────────────
def test_partial_conversion_raises_and_drops_partial_cbz(tmp_path, monkeypatch):
    import downloader.process_downloaded_comic as pdc
    cbr = tmp_path / "Spawn #001 (1992).cbr"
    cbr.write_bytes(b"Rar!")

    def _partial(path):
        cbz = os.path.splitext(path)[0] + ".cbz"
        open(cbz, "wb").write(b"PK")
        return cbz  # source kept → partial

    monkeypatch.setattr(pdc, "convert_cbr_to_cbz", _partial)
    monkeypatch.setattr(pdc, "get_comic_metadata", lambda *a: pytest.fail("must not tag a partial"))
    with pytest.raises(IOError):
        pdc.process_downloaded_comic(("Image", "Spawn", "1992"), str(cbr), "1")
    assert not (tmp_path / "Spawn #001 (1992).cbz").exists()


# ── 7. scraper tolerates a series without a year ─────────────────────────────
def test_scraper_series_without_year_does_not_crash(tmp_path, monkeypatch):
    import downloader.check_and_download_comics as cdc
    got = []
    monkeypatch.setattr(cdc, "get_comic_download_url", lambda u: got.append(u) or None)
    monkeypatch.setattr(cdc.time, "sleep", lambda s: None)
    entry = ("Image", "Spawn", "", None, None, None, None, 1, None)
    cdc.check_and_download_comics(entry, [("Spawn #1 (1992)", "u1")], str(tmp_path))
    assert got == ["u1"]


# ── 8. scanner flag can't stick on an import failure ─────────────────────────
def test_scanner_clears_running_when_import_fails(monkeypatch):
    import builtins
    import time
    from web import scanner
    real_import = builtins.__import__

    def _boom(name, *a, **k):
        if name == "retag_comics":
            raise ImportError("boom")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", _boom)
    assert scanner.run_scan([("Image", "Spawn", "1992")]) is True
    for _ in range(50):
        if not scanner.get_status()["running"]:
            break
        time.sleep(0.05)
    assert scanner.get_status()["running"] is False


# ── 9. Metron search is API-first, cache is the fallback ─────────────────────
def test_metron_search_queries_api_even_with_cache_hit(db, metron_get):
    db.add(MetronCache(metron_id=1, name="Midnight Sons", image_url=""))
    db.commit()
    metron_get({"results": [{"id": 2, "series": "Midnight Spider-Man", "year_began": 2026}]})
    out = appmod._metron_search_json("Midnight", db)
    assert [r["id"] for r in out] == [2]


def test_metron_search_falls_back_to_cache_when_rate_limited(db, patch_metron):
    import metadata.metron_client as mc
    db.add(MetronCache(metron_id=1, name="Midnight Sons", image_url=""))
    db.commit()

    def _limited(*a, **k):
        raise mc.RateLimitedError(30)

    patch_metron(_limited)
    assert [r["id"] for r in appmod._metron_search_json("Midnight", db)] == [1]


# ── 10. bulk refresh never blocks on a rate limit ────────────────────────────
def test_bulk_refresh_is_non_blocking(client, db, patch_metron):
    import metadata.metron_client as mc
    s = _series(db, metron_series_id=5)
    seen = {}

    def _limited(_fn, *args, block=True, **params):
        seen["block"] = block
        raise mc.RateLimitedError(30)

    patch_metron(_limited)
    r = client.post("/api/series/bulk/refresh", json={"ids": [s.id]})
    assert r.status_code == 200
    assert seen["block"] is False
    assert r.json()["rate_limited"] == 30


# ── 11. worker thread survives an unexpected _process error ──────────────────
def test_worker_loop_survives_process_error(monkeypatch):
    calls = []

    def _boom(job_id):
        calls.append(job_id)
        if job_id == 1:
            raise RuntimeError("db exploded")
        raise SystemExit  # stop the loop after the 2nd job

    monkeypatch.setattr(worker, "_process", _boom)
    worker._q.put(1)
    worker._q.put(2)
    with pytest.raises(SystemExit):
        worker._run()
    assert calls == [1, 2]


def test_reading_list_created_series_with_no_picks_is_paused(client, db, metron_get):
    metron_get([
        {"name": "List"},
        {"next": None, "results": [{"order": 1, "issue_type": "Tie-In", "issue": {
            "id": 11, "number": "1", "series": {"name": "Side Story", "year_began": 2025}}}]},
        {"id": 11, "series": {"id": 77}},                      # the item's own issue -> its series
        {"id": 77, "name": "Side Story", "year_began": 2025, "publisher": {"name": "DC"}},
    ])
    client.post("/api/reading-lists", json={"metron_id": 7, "issue_types": ["Core Issue"]})
    db.expire_all()
    s = db.query(Series).filter(Series.metron_series_id == 77).one()
    assert s.enabled is False
    assert monitored_sets(db, s.id) == (None, None)


# ── U4: log cleanup never deletes the active log (abs vs relative path) ──────
def test_cleanup_old_logs_spares_active_log(tmp_path, monkeypatch):
    old = tmp_path / "old.log"
    active = tmp_path / "comic_downloader.log"
    for f in (old, active):
        f.write_text("x")
        os.utime(f, (0, 0))  # both ancient
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.setattr(appmod, "LOG_DIR", tmp_path.name)  # relative, like prod "logs"
    monkeypatch.setattr(appmod, "_current_log_path", lambda: str(active))  # absolute
    assert appmod._cleanup_old_logs(7) == 1
    assert active.exists() and not old.exists()
