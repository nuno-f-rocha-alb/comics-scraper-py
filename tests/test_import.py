"""Manual import: detection, upload guards (ext/magic/size/traversal), and the
upload → commit pipeline (creates a PAUSED series, installs a renamed file, leaves
existing monitoring alone). Metron + tagging mocked; all dirs are temp."""
import io
import os
import time
import zipfile

import pytest

import web.app as appmod
import web.importer as imp
from web.importer import detect_comic
from web.models import MonitoredIssue, ReadingListItem, ReadingList, Series


def _cbz(extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("001.jpg", b"img")
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    import shutil
    import util
    # util reads config.COMICS_BASE_DIR ("comics", cwd-relative) — point it at the
    # temp library the app under test uses, or installs land in the repo.
    monkeypatch.setattr(util, "COMICS_BASE_DIR", appmod.COMICS_BASE_DIR)
    imp._tokens.clear()
    imp._running = False
    for entry in os.listdir(appmod.COMICS_BASE_DIR):  # fresh library per test
        shutil.rmtree(os.path.join(appmod.COMICS_BASE_DIR, entry), ignore_errors=True)
    # No real tagging / Metron: pipeline internals are mocked at their boundaries.
    import downloader.process_downloaded_comic as proc
    import retag_comics
    monkeypatch.setattr(proc, "get_comic_metadata", lambda e, n: {"series_name": e[1]})
    monkeypatch.setattr(proc, "tag_cbz_file", lambda p, m: None)
    monkeypatch.setattr(retag_comics, "has_metadata", lambda p: True)
    monkeypatch.setattr(appmod, "_metron_search_json", lambda name, db: [])
    monkeypatch.setattr(imp, "_issue_meta", lambda msid, num: {"title": "T", "store_date": "2024-01-01"})
    yield
    imp._tokens.clear()


def _put(client, name, data):
    return client.put("/api/import/upload", params={"filename": name}, content=data)


def _wait(client):
    for _ in range(100):
        st = client.get("/api/import/status").json()
        if not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("import did not finish")


# ── detection ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,series,number,year", [
    ("Absolute Batman #003 (2024) (Digital).cbz", "Absolute Batman", "003", 2024),
    ("Secret Wars 004 (of 009) (2015).cbr", "Secret Wars", "004", 2015),
    ("Batman #1.5.cbz", "Batman", "1.5", None),
    ("Spider-Man 2099 012 (2024).cbz", "Spider-Man 2099", "012", 2024),
    ("Some_Series_007_[group].cbz", "Some Series", "007", None),
])
def test_detect_from_filename(name, series, number, year):
    d = detect_comic(name)
    assert (d["series"], d["number"], d["year"], d["source"]) == (series, number, year, "filename")


def test_detect_comicinfo_wins_and_filename_fills_year():
    d = detect_comic("whatever 9 (2015).cbz", {"Series": "Real Name", "Number": "4", "Publisher": "Marvel"})
    assert (d["series"], d["number"], d["year"], d["publisher"], d["source"]) == ("Real Name", "4", 2015, "Marvel", "comicinfo")


def test_detect_incomplete_comicinfo_falls_back():
    assert detect_comic("Saga #12 (2012).cbz", {"Series": "Saga"})["source"] == "filename"


# ── upload guards ────────────────────────────────────────────────────────────
def test_upload_rejects_bad_extension_and_magic(client):
    assert _put(client, "x.txt", _cbz()).status_code == 400
    assert _put(client, "x.cbz", b"not an archive").status_code == 400
    assert os.listdir(imp.import_root()) == []  # nothing left behind


def test_upload_rejects_oversize_and_cleans_up(client, monkeypatch):
    monkeypatch.setattr(imp, "MAX_FILE", 10)
    assert _put(client, "x.cbz", _cbz()).status_code == 413
    assert os.listdir(imp.import_root()) == []


def test_upload_filename_never_touches_disk_paths(client):
    r = _put(client, "../../evil.cbz", _cbz())
    assert r.status_code == 200
    tok = r.json()["token"]
    files = os.listdir(os.path.join(imp.import_root(), tok))
    assert files == ["source.cbz"]


def test_zip_named_cbr_is_treated_as_cbz(client):
    r = _put(client, "Saga #1 (2012).cbr", _cbz())
    assert r.status_code == 200
    assert imp._tokens[r.json()["token"]]["ext"] == ".cbz"


def test_discard_removes_staged_file(client):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    assert client.delete(f"/api/import/{tok}").status_code == 200
    assert not os.path.exists(os.path.join(imp.import_root(), tok))
    assert client.delete("/api/import/../etc").status_code in (404, 405)


def test_stale_tokens_purged(client):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    imp.purge_stale(now=time.time() + imp.STALE_SECONDS + 5)
    assert tok not in imp._tokens and not os.path.exists(os.path.join(imp.import_root(), tok))


def test_startup_wipe_removes_import_dirs(tmp_path):
    import web.worker as worker
    stg = tmp_path / "stg"
    (stg / "import" / ("a" * 32)).mkdir(parents=True)
    (stg / "import" / ("a" * 32) / "source.cbz").write_bytes(b"x")
    (stg / "orphan.part").write_bytes(b"x")
    worker._wipe_staging(str(stg))
    assert os.listdir(stg) == []


# ── analysis ─────────────────────────────────────────────────────────────────
def test_upload_matches_local_series_and_flags_exists(client, db, comic_file, monkeypatch):
    s = Series(publisher="DC", series_name="Absolute Batman", year=2024, metron_series_id=77)
    db.add(s); db.commit()
    comic_file(s, "Absolute Batman #003 (2024).cbz")
    r = _put(client, "Absolute Batman #003 (2024).cbz", _cbz()).json()
    assert r["match"]["series_id"] == s.id
    assert r["exists"] == "Absolute Batman #003 (2024).cbz"
    assert r["metadata"] == {"title": "T", "store_date": "2024-01-01"}


def test_upload_uses_comicinfo(client, db):
    info = "<ComicInfo><Series>Real Name</Series><Number>4</Number></ComicInfo>"
    r = _put(client, "junk.cbz", _cbz({"ComicInfo.xml": info})).json()
    assert r["detected"]["series"] == "Real Name" and r["detected"]["source"] == "comicinfo"


def test_upload_metron_candidates_and_auto_pick(client, monkeypatch):
    monkeypatch.setattr(appmod, "_metron_search_json", lambda name, db: [
        {"id": 5, "name": "Brand New", "year_began": 2024, "publisher": "Image"},
        {"id": 6, "name": "Brand New", "year_began": 1999, "publisher": "Image"},
    ])
    r = _put(client, "Brand New #2 (2024).cbz", _cbz()).json()
    assert r["match"]["metron_series_id"] == 5 and len(r["match"]["metron"]) == 2


def test_upload_survives_metron_rate_limit(client, monkeypatch):
    from metadata.metron_client import RateLimitedError

    def boom(name, db):
        raise RateLimitedError(60)
    monkeypatch.setattr(appmod, "_metron_search_json", boom)
    r = _put(client, "Brand New #2 (2024).cbz", _cbz()).json()
    assert r["match"]["rate_limited"] is True and r["match"]["series_id"] is None


# ── commit ───────────────────────────────────────────────────────────────────
def test_commit_validates_payload(client):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    bad_num = {"items": [{"token": tok, "number": "1/2", "series_id": 1}]}
    assert client.post("/api/import/commit", json=bad_num).status_code == 400
    two = {"items": [{"token": tok, "number": "1", "series_id": 1, "metron_series_id": 2}]}
    assert client.post("/api/import/commit", json=two).status_code == 400
    no_year = {"items": [{"token": tok, "number": "1", "new_series": {"publisher": "P", "series_name": "N"}}]}
    assert client.post("/api/import/commit", json=no_year).status_code == 422
    unknown = {"items": [{"token": "0" * 32, "number": "1", "series_id": 1}]}
    assert client.post("/api/import/commit", json=unknown).status_code == 404


def test_commit_new_series_is_paused_unmonitored_and_links_reading_list(client, db):
    rl = ReadingList(metron_id=1, name="L"); db.add(rl); db.flush()
    db.add(ReadingListItem(reading_list_id=rl.id, order=1, metron_issue_id=9, series_name="Brand New",
                           series_year=2024, number="2")); db.commit()
    tok = _put(client, "Brand New #2 (2024).cbz", _cbz()).json()["token"]
    body = {"items": [{"token": tok, "number": "2",
                       "new_series": {"publisher": "Image", "series_name": "Brand New", "year": 2024}}]}
    assert client.post("/api/import/commit", json=body).json() == {"started": True}
    st = _wait(client)
    assert st["items"][0]["status"] == "done", st
    s = db.query(Series).filter_by(series_name="Brand New").one()
    assert s.enabled is False and db.query(MonitoredIssue).count() == 0
    assert st["items"][0]["final"] == "Brand New #002 (2024).cbz"
    assert os.path.isfile(os.path.join(appmod._series_dir(s), "Brand New #002 (2024).cbz"))
    db.expire_all()
    assert db.query(ReadingListItem).one().series_id == s.id
    assert not os.path.exists(os.path.join(imp.import_root(), tok))  # staging cleaned


def test_commit_existing_series_keeps_monitoring(client, db):
    s = Series(publisher="DC", series_name="Saga", year=2012, enabled=True)
    db.add(s); db.flush()
    db.add(MonitoredIssue(series_id=s.id, issue_number="5", issue_type="regular")); db.commit()
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    client.post("/api/import/commit", json={"items": [{"token": tok, "number": "1", "series_id": s.id}]})
    assert _wait(client)["items"][0]["status"] == "done"
    db.expire_all()
    assert db.get(Series, s.id).enabled is True
    assert [m.issue_number for m in db.query(MonitoredIssue).all()] == ["5"]


def test_commit_metron_series_new_is_paused_existing_untouched(client, db, monkeypatch):
    def fake_create(msid, db_, block=False):
        s = Series(publisher="Image", series_name="Fresh", year=2024, metron_series_id=msid, enabled=True)
        db_.add(s); db_.flush()
        return s
    monkeypatch.setattr(appmod, "_create_or_get_series_from_metron", fake_create)
    tok = _put(client, "Fresh #1 (2024).cbz", _cbz()).json()["token"]
    client.post("/api/import/commit", json={"items": [{"token": tok, "number": "1", "metron_series_id": 321}]})
    assert _wait(client)["items"][0]["status"] == "done"
    db.expire_all()
    assert db.query(Series).filter_by(metron_series_id=321).one().enabled is False

    # an already-tracked monitored series reached via its metron id stays active
    old = Series(publisher="DC", series_name="Old", year=2020, metron_series_id=999, enabled=True)
    db.add(old); db.commit()
    tok2 = _put(client, "Old #1 (2020).cbz", _cbz()).json()["token"]
    client.post("/api/import/commit", json={"items": [{"token": tok2, "number": "1", "metron_series_id": 999}]})
    assert _wait(client)["items"][0]["status"] in ("done", "skipped")
    db.expire_all()
    assert db.get(Series, old.id).enabled is True


def test_commit_skips_existing_unless_overwrite_and_removes_old_copy(client, db, comic_file):
    s = Series(publisher="DC", series_name="Saga", year=2012)
    db.add(s); db.commit()
    old = comic_file(s, "Saga 001.cbz #1 odd.cbz")  # differently named, same issue #1
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    client.post("/api/import/commit", json={"items": [{"token": tok, "number": "1", "series_id": s.id}]})
    st = _wait(client)["items"][0]
    assert st["status"] == "skipped" and os.path.exists(old)

    tok2 = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    client.post("/api/import/commit", json={"items": [{"token": tok2, "number": "1", "series_id": s.id, "overwrite": True}]})
    assert _wait(client)["items"][0]["status"] == "done"
    assert not os.path.exists(old)
    assert os.listdir(appmod._series_dir(s)) == ["Saga #001 (2012).cbz"]


def test_commit_rejects_second_batch_while_running(client, db):
    imp._running = True
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    r = client.post("/api/import/commit", json={"items": [{"token": tok, "number": "1", "series_id": 1}]})
    assert r.status_code == 409


def test_cbr_bomb_guard(tmp_path, monkeypatch):
    import types, rarfile

    class _Info:
        file_size = imp.MAX_UNPACKED + 1

    class _Rar:
        def __init__(self, p): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def infolist(self): return [_Info()]
    monkeypatch.setattr(rarfile, "RarFile", _Rar)
    with pytest.raises(IOError):
        imp._check_rar("x.cbr")


def test_commit_rejects_duplicate_tokens(client):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    it = {"token": tok, "number": "1", "series_id": 1}
    assert client.post("/api/import/commit", json={"items": [it, it]}).status_code == 400


def test_commit_token_vanishing_does_not_wedge_importer(client):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    imp._tokens.pop(tok)  # deleted/purged between upload and commit
    r = client.post("/api/import/commit", json={"items": [{"token": tok, "number": "1", "series_id": 1}]})
    assert r.status_code == 404 and imp._running is False


def test_finished_tokens_do_not_block_new_uploads(client, monkeypatch):
    monkeypatch.setattr(imp, "MAX_TOKENS", 2)
    for i in range(2):
        imp._tokens[f"{i:032x}"] = {"state": "done", "created": time.time(), "dir": None, "finished": time.time()}
    assert _put(client, "Saga #1 (2012).cbz", _cbz()).status_code == 200
    # …and old results are purged after an hour
    imp.purge_stale(now=time.time() + imp.RESULT_SECONDS + 5)
    assert [r["state"] for r in imp._tokens.values()] == ["staged"]


@pytest.mark.parametrize("pub,name", [("..", "x"), ("DC", ".."), (".", "x"), ("  ", "x")])
def test_commit_rejects_traversal_in_new_series(client, pub, name):
    tok = _put(client, "Saga #1 (2012).cbz", _cbz()).json()["token"]
    body = {"items": [{"token": tok, "number": "1", "new_series": {"publisher": pub, "series_name": name, "year": 2024}}]}
    assert client.post("/api/import/commit", json=body).status_code == 400


def test_create_series_directory_refuses_to_leave_library(tmp_path, monkeypatch):
    import util
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path / "comics"))
    with pytest.raises(ValueError):
        util.create_series_directory(("..", "x", "2024"))
    assert not (tmp_path / "x (2024)").exists()
    # dots inside real names stay fine
    assert os.path.isdir(util.create_series_directory(("Marvel", "M.O.D.O.K.", "2024")))
