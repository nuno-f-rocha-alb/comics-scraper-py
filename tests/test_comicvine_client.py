"""metadata.comicvine_client on top of the real Simyan: only its HTTP session is faked,
so Simyan's own pydantic validation runs on realistic ComicVine payloads."""
import json
from datetime import timedelta

import pytest
import requests

import metadata.comicvine_client as cvc
from metadata.get_comic_metadata import _get_metadata_comicvine
from simyan.comicvine import Comicvine

_IMG = {k: f"https://comicvine.gamespot.com/a/{k}.jpg" for k in (
    "icon_url", "screen_large_url", "medium_url", "original_url", "screen_url",
    "small_url", "super_url", "thumb_url", "tiny_url")} | {"image_tags": "All Images"}
_DATES = {"date_added": "2010-01-01 00:00:00", "date_last_updated": "2020-01-01 00:00:00"}


def _vol(i, name, year="2012", publisher="Image", count=66):
    return {"id": i, "name": name, "start_year": year, "count_of_issues": count, "image": _IMG, **_DATES,
            "api_detail_url": f"https://comicvine.gamespot.com/api/volume/4050-{i}/",
            "site_detail_url": f"https://comicvine.gamespot.com/v/4050-{i}/",
            "publisher": {"api_detail_url": "https://comicvine.gamespot.com/api/publisher/4010-1/",
                          "id": 1, "name": publisher}}


def _issue(i, number, name="Chapter One"):
    return {"id": i, "issue_number": number, "name": name, "description": "<p>d</p>", "store_date": "2012-03-14",
            "cover_date": "2012-03-01", "image": _IMG, **_DATES,
            "api_detail_url": f"https://comicvine.gamespot.com/api/issue/4000-{i}/",
            "site_detail_url": f"https://comicvine.gamespot.com/i/4000-{i}/",
            "volume": {"api_detail_url": "https://comicvine.gamespot.com/api/volume/4050-7/", "id": 7, "name": "Saga"}}


class _Resp(requests.Response):
    def __init__(self, results, total=None, status=200, code=1):
        super().__init__()
        self.status_code = status
        body = {"status_code": code, "error": "OK", "number_of_total_results": total if total is not None else len(results),
                "results": results}
        self._content = json.dumps(body).encode()


class _Session:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def request(self, method, url, **kw):
        self.calls.append((url, kw.get("params")))
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def cv(monkeypatch, tmp_path):
    monkeypatch.setattr(cvc, "API_KEY", "key")
    monkeypatch.setattr(cvc, "COMICVINE_CACHE_DIR", str(tmp_path / "simyan"))
    monkeypatch.setattr(cvc, "_cv", None)
    monkeypatch.setattr(cvc, "_warned_no_key", False)

    def _use(*replies):
        client = cvc._client()
        client._session = _Session(*replies)
        return client._session
    return _use


def test_client_keeps_its_caches_in_the_configured_dir(cv, tmp_path):
    cv(_Resp([]))
    assert (tmp_path / "simyan" / "cache.sqlite").exists()


def test_find_volume_exact_name_and_year(cv):
    s = cv(_Resp([_vol(1, "Saga of the Swamp Thing", "1982"), _vol(7, "Saga", "2012"), _vol(8, "Saga", "1999")]))
    assert cvc.find_volume("saga", "2012") == (7, "Image", 66)
    assert s.calls[0][1]["query"] == "saga" and s.calls[0][1]["resources"] == "volume"


def test_find_volume_year_as_int_or_string_both_match(cv):
    cv(_Resp([_vol(7, "Saga", "2012")]))
    assert cvc.find_volume("Saga", 2012)[0] == 7
    assert cvc.find_volume("Saga", "2012")[0] == 7


def test_find_volume_empty_year_does_not_match_a_dated_volume(cv):
    cv(_Resp([_vol(7, "Saga", "2012")]))
    assert cvc.find_volume("Saga", "") is None            # same strictness as before the migration


def test_find_volume_without_year_takes_first_exact_match(cv):
    cv(_Resp([_vol(8, "Saga", "1999"), _vol(7, "Saga", "2012")]))
    assert cvc.find_volume("Saga")[0] == 8


def test_find_volume_no_match_is_none(cv):
    cv(_Resp([_vol(8, "Saga", "1999")]))
    assert cvc.find_volume("Saga", "2012") is None


def test_volume_details(cv):
    cv(_Resp(_vol(7, "Saga", count=12)))
    assert cvc.volume_details(7) == ("Image", 12)


def test_find_issue_returns_normalised_fields(cv):
    s = cv(_Resp([_issue(5, "3", "Chapter Three")]))
    out = cvc.find_issue(7, "3")
    assert out == {"volume_name": "Saga", "issue_number": "3", "name": "Chapter Three",
                   "description": "<p>d</p>", "store_date": "2012-03-14",
                   "cover_date": "2012-03-01", "comicvine_issue_id": 5}
    assert s.calls[0][1]["filter"] == "volume:7,issue_number:3" and len(s.calls) == 1


def test_find_issue_not_found_is_none(cv):
    cv(_Resp([]))
    assert cvc.find_issue(7, "99") is None


@pytest.mark.parametrize("reply", [
    _Resp({}, status=401, code=100),                         # bad key
    _Resp([], code=107),                                     # rate limited
    requests.ConnectTimeout("timed out"),                    # network
    _Resp([{"id": 1}]),                                      # schema mismatch
])
def test_every_failure_is_none_never_an_exception(cv, reply):
    cv(reply)
    assert cvc.find_volume("Saga", 2012) is None
    assert cvc.volume_details(7) is None
    assert cvc.find_issue(7, "1") is None


@pytest.mark.parametrize("exc", [RuntimeError("limiter: bucket full"), __import__("sqlite3").OperationalError("database is locked")])
def test_unexpected_errors_are_also_swallowed(cv, exc):
    cv(exc)
    assert cvc.find_issue(7, "1") is None


def test_no_api_key_means_disabled_and_logged_once(monkeypatch, caplog):
    monkeypatch.setattr(cvc, "API_KEY", "")
    monkeypatch.setattr(cvc, "_cv", None)
    monkeypatch.setattr(cvc, "_warned_no_key", False)
    with caplog.at_level("WARNING"):
        assert cvc.find_volume("Saga") is None and cvc.find_issue(7, "1") is None
    assert len([r for r in caplog.records if "COMICVINE_API_KEY" in r.getMessage()]) == 1


def test_metadata_fallback_end_to_end_by_volume_id(cv):
    cv(_Resp(_vol(7, "Saga", count=66)), _Resp([_issue(5, "3", "Chapter Three")]))
    md = _get_metadata_comicvine(("Image", "Saga", "2012", "7"), "3")
    assert md == {"series_name": "Saga", "issue_number": "3", "title": "Chapter Three", "publisher": "Image",
                  "description": "<p>d</p>", "issue_count": 66, "store_date": "2012-03-14",
                  "cover_date": "2012-03-01", "comicvine_issue_id": 5}


def test_metadata_fallback_by_name_when_no_volume_id(cv):
    cv(_Resp([_vol(7, "Saga", "2012")]), _Resp([_issue(5, "1")]))
    md = _get_metadata_comicvine(("Image", "Saga", "2012", None), "1")
    assert md["series_name"] == "Saga" and md["publisher"] == "Image"


def test_real_sockets_key_user_agent_and_http_cache(monkeypatch, tmp_path):
    """Against a stdlib ComicVine: api_key + User-Agent are sent, and a repeated
    lookup is served from Simyan's SQLite cache (no second request)."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urlparse(self.path)
            seen.append((u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, self.headers.get("User-Agent")))
            raw = json.dumps({"status_code": 1, "error": "OK", "number_of_total_results": 1,
                              "results": [_vol(7, "Saga", "2012")]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(cvc, "BASE_URL", f"http://127.0.0.1:{srv.server_port}/api")
    monkeypatch.setattr(cvc, "API_KEY", "secret-key")
    monkeypatch.setattr(cvc, "COMICVINE_CACHE_DIR", str(tmp_path / "simyan"))
    monkeypatch.setattr(cvc, "_cv", None)
    try:
        assert cvc.find_volume("Saga", "2012") == (7, "Image", 66)
        assert cvc.find_volume("Saga", "2012") == (7, "Image", 66)
    finally:
        srv.shutdown()
    assert len(seen) == 1                                   # second call came from the cache
    assert (tmp_path / "simyan" / "cache.sqlite").exists()
    assert (tmp_path / "simyan" / "ratelimits.sqlite").exists()   # limiter state is persistent too
    path, q, ua = seen[0]
    assert path == "/api/search/" and q["api_key"] == "secret-key" and q["query"] == "Saga"
    assert ua.startswith("ComicApp/1.0")
