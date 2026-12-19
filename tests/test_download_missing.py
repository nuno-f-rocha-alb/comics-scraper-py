"""POST /api/series/{id}/download-missing: queues every released issue not on disk (the detail page's
'Missing'), skipping downloaded / upcoming / undated / already-queued ones. Cache only — never blocks Metron."""
from datetime import datetime, timedelta

import pytest

import metadata.metron_client as mc
from web import worker
from web.models import DownloadJob, MetronIssueCache, Series


def _issue(db, number, store_date, mid=101):
    db.add(MetronIssueCache(metron_id=int(number) + mid * 1000, series_id=mid, number=number, name=f"Ch {number}",
                            cover_date=store_date, store_date=store_date, cached_at=datetime.utcnow()))


@pytest.fixture
def setup(client, db, monkeypatch, comic_file):
    monkeypatch.setattr(worker, "enqueue", lambda j: None)
    s = Series(publisher="Image", series_name="Saga", year=2012, metron_series_id=101)
    db.add(s); db.commit()
    past = "2012-03-14"
    future = (datetime.utcnow() + timedelta(days=400)).strftime("%Y-%m-%d")
    for n, d in [("1", past), ("2", past), ("3", past), ("4", future), ("5", None)]:
        _issue(db, n, d)
    db.commit()
    comic_file(s, "Saga #001 (2012).cbz")      # #1 downloaded
    db.add(DownloadJob(series_id=s.id, issue_number="03", search_term="x", status="queued")); db.commit()  # #3 already queued
    return s


def test_queues_only_missing_released_issues(client, db, setup):
    r = client.post(f"/api/series/{setup.id}/download-missing")
    assert r.status_code == 200, r.text
    assert r.json() == {"missing": 2, "queued": 1}            # #2 and #3 missing; #3 already queued
    jobs = sorted(j.issue_number for j in db.query(DownloadJob).all())
    assert jobs == ["03", "2"]                                # no job for #1 (on disk), #4 (future), #5 (no date)
    assert client.post(f"/api/series/{setup.id}/download-missing").json() == {"missing": 2, "queued": 0}  # idempotent


def test_unknown_series_404_and_no_metron_id_400(client, db):
    assert client.post("/api/series/999/download-missing").status_code == 404
    s = Series(publisher="X", series_name="No Metron", year=2020); db.add(s); db.commit()
    assert client.post(f"/api/series/{s.id}/download-missing").status_code == 400


def test_rate_limited_is_429_not_a_block(client, db, patch_metron):
    s = Series(publisher="X", series_name="Cold", year=2020, metron_series_id=555); db.add(s); db.commit()  # empty cache
    def boom(_fn, *a, **k):
        assert k.get("block") is False
        raise mc.RateLimitedError(30)
    patch_metron(boom)
    assert client.post(f"/api/series/{s.id}/download-missing").status_code == 429
