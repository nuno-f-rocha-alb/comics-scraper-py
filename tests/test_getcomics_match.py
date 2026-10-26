"""series_name carrying '(YYYY)' must still match getcomics '<name> #N (YYYY)' posts;
mid-body drops (BrokenPipe / short body) are transient."""
import requests

import web.worker as worker
from downloader.download_file import IncompleteDownload

_PAGE = (
    '<div class="post-info"><h1 class="post-title">'
    '<a href="https://getcomics.org/marvel/midnight-spider-man-1-2026/">'
    'Midnight Spider-Man #1 (2026)</a></h1></div>'
)


class _Resp:
    status_code = 200
    text = _PAGE


def test_year_suffixed_series_name_derives_clean_search_and_match(monkeypatch):
    class _S:
        def to_scraper_tuple(self):
            return ("Marvel", "Midnight Spider-Man (2026)", "2026", None, None, "1", None, 1, None)

    captured = {}

    def _stop(search_name, normalized_series, *a, **k):
        captured["v"] = (search_name, normalized_series)
        raise RuntimeError("stop")

    monkeypatch.setattr(worker, "_search_for_issue", _stop)
    try:
        worker._download_issue(_S(), "1")
    except RuntimeError:
        pass
    assert captured["v"] == ("Midnight Spider-Man", "midnight spider-man")


def test_search_matches_post_title(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: _Resp())
    url, title = worker._search_for_issue("Midnight Spider-Man", "midnight spider-man", "1", "1", None)
    assert url.endswith("midnight-spider-man-1-2026/")


def test_transient_mid_body_drops():
    assert worker._is_transient(requests.exceptions.ChunkedEncodingError())
    assert worker._is_transient(IncompleteDownload("short"))
    assert not worker._is_transient(IOError("doesn't look like a cbz"))
