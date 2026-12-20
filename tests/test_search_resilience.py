"""getcomics search: a page without posts and without 'No Results Found' (429, challenge, outage) is retried and logged,
not silently read as 'this series has no comics'."""
import logging

import pytest

from comic_search import search_comics as sc

ENTRY = ("Marvel", "Midnight Fantastic Four (2026)", "2026")  # the scraper tuple carries the year as a string


class _Resp:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status


def _page(*titles):
    posts = "".join(f'<div class="post-info"><h1 class="post-title"><a href="https://g/{i}">{t}</a></h1></div>'
                    for i, t in enumerate(titles))
    return _Resp(f"<html>{posts}</html>")


@pytest.fixture(autouse=True)
def _fast(monkeypatch, tmp_path):
    pauses = []
    monkeypatch.setattr(sc, "_pause", pauses.append)
    monkeypatch.setattr(sc, "load_cache", lambda term: (set(), []))
    monkeypatch.setattr(sc, "save_cache", lambda *a: None)
    return pauses


def _serve(monkeypatch, responses):
    calls = []
    def fake_get(url, **kw):
        calls.append(url)
        return responses[min(len(calls) - 1, len(responses) - 1)]
    monkeypatch.setattr(sc.requests, "get", fake_get)
    return calls


def test_rate_limited_page_is_retried_then_found(monkeypatch, _fast):
    calls = _serve(monkeypatch, [_Resp("blocked", 429), _page("Midnight Fantastic Four #1 (2026)"), _Resp("", 404)])
    found = sc.search_comics(ENTRY)
    assert [t for t, _ in found] == ["Midnight Fantastic Four #1 (2026)"]
    assert 30 in _fast                       # 429 -> waited 30 s
    assert "Midnight+Fantastic+Four&" not in calls[0] and calls[0].endswith("Midnight+Fantastic+Four")


def test_persistently_blocked_page_is_logged_and_empty(monkeypatch, caplog):
    calls = _serve(monkeypatch, [_Resp("<html>challenge</html>", 403)])
    with caplog.at_level(logging.WARNING):
        assert sc.search_comics(ENTRY) == []
    assert len(calls) == sc._RETRIES + 1
    assert "HTTP 403" in caplog.text


def test_no_results_page_is_not_retried(monkeypatch):
    calls = _serve(monkeypatch, [_Resp("<h2>No Results Found</h2>")])
    assert sc.search_comics(ENTRY) == []
    assert len(calls) == 1
