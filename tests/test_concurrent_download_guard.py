"""The scraper must skip an issue the web worker (manual / RSS) is already
queued/downloading, so the two engines don't race the same file into staging
(shared .part path) — the loser previously failed with `Errno 2` on the
vanished .part."""
import downloader.check_and_download_comics as cad
from web.models import DownloadJob, Series


def _series(db):
    s = Series(publisher="DC", series_name="Absolute Cassandra Cain: The Shadow's Hand", year=2026)
    db.add(s)
    db.commit()
    return s


def test_active_worker_job_blocks_scraper(db):
    s = _series(db)
    db.add(DownloadJob(series_id=s.id, issue_number="1", search_term="x", status="downloading"))
    db.commit()
    assert cad._active_job_exists(s.id, "1") is True
    assert cad._active_job_exists(s.id, "001") is True   # decimal-safe: '001' == '1'
    assert cad._active_job_exists(s.id, "2") is False


def test_terminal_job_does_not_block(db):
    s = _series(db)
    db.add(DownloadJob(series_id=s.id, issue_number="1", search_term="x", status="done"))
    db.add(DownloadJob(series_id=s.id, issue_number="1", search_term="x", status="failed"))
    db.commit()
    assert cad._active_job_exists(s.id, "1") is False    # done/failed must allow a re-download


def test_decimal_issue_is_distinct(db):
    s = _series(db)
    db.add(DownloadJob(series_id=s.id, issue_number="1.5", search_term="x", status="downloading"))
    db.commit()
    assert cad._active_job_exists(s.id, "1.5") is True
    assert cad._active_job_exists(s.id, "1") is False     # '1.5' must not block '1'


def test_none_series_id_returns_false(db):
    assert cad._active_job_exists(None, "1") is False
