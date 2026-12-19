"""metadata.metron_client on top of the real mokkari: parsing, pagination, pacing
(burst / daily / reserve / 429), fail-fast, auth. Only the HTTP layer is faked, so
mokkari's own pydantic validation runs on realistic Metron payloads."""
import json
import time

import pytest
import requests

import metadata.metron_client as mc

NOW = lambda: time.time()  # noqa: E731


class _Resp(requests.Response):
    def __init__(self, data=None, status=200, headers=None):
        super().__init__()
        self.status_code = status
        self._content = json.dumps(data if data is not None else {}).encode()
        self.headers.update(headers or {})
        self.url = "https://fake.metron/api/"


class _Http:
    """Stands in for mokkari's requests.Session: replies from a queue, records calls."""
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((url, kw.get("params")))
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r

    def close(self):
        pass


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(mc, "_available_after", 0)
    monkeypatch.setattr(mc, "_down_until", 0)
    monkeypatch.setattr(mc, "_session", None)
    monkeypatch.setattr(mc, "_warned_no_token", False)
    monkeypatch.setattr(mc, "METRON_API_TOKEN", "test-token")
    slept = []
    monkeypatch.setattr(mc.time, "sleep", lambda s: slept.append(s))
    return slept


def _use(monkeypatch, *replies):
    http = _Http(*replies)
    sess = mc._Session("test-token")
    sess._http = http
    monkeypatch.setattr(mc, "_session", sess)
    return http


def _series_json(i=7, **kw):
    d = {
        "id": i, "name": "Saga", "sort_name": "Saga", "volume": 1, "year_began": 2012, "year_end": None,
        "issue_count": 66, "series_type": {"id": 1, "name": "Ongoing Series"}, "status": "Ongoing",
        "publisher": {"id": 3, "name": "Image Comics"}, "desc": "", "cv_id": 18511,
        "resource_url": "https://metron.cloud/series/7/", "modified": "2026-01-01T00:00:00Z",
    }
    d.update(kw)
    return d


def _base_series(i, name="Saga"):
    return {"id": i, "series": name, "year_began": 2012, "issue_count": 3, "volume": 1,
            "modified": "2026-01-01T00:00:00Z", "publisher": {"id": 3, "name": "Image"},
            "series_type": {"id": 1, "name": "Ongoing Series"}, "cv_id": i + 100}


def _base_issue(i, n):
    return {"id": i, "issue": f"Saga #{n}", "number": str(n), "cover_date": "2012-03-01",
            "store_date": "2012-03-14", "image": "https://static.metron.cloud/i.jpg", "cover_hash": "",
            "modified": "2026-01-01T00:00:00Z", "series": {"id": 7, "name": "Saga", "volume": 1, "year_began": 2012}}


def _page(results, nxt=None):
    return {"count": len(results), "next": nxt, "previous": None, "results": results}


# ── parsing / shape ──────────────────────────────────────────────────────────
def test_series_detail_dumps_the_raw_metron_shape(monkeypatch):
    _use(monkeypatch, _Resp(_series_json()))
    d = mc.series(7)
    assert d["name"] == "Saga" and d["cv_id"] == 18511 and d["issue_count"] == 66
    assert d["publisher"] == {"id": 3, "name": "Image Comics"}
    assert d["series_type"]["name"] == "Ongoing Series" and d["status"] == "Ongoing"


def test_series_search_returns_the_aliased_list_shape_from_page_one_only(monkeypatch):
    http = _use(monkeypatch, _Resp(_page([_base_series(1), _base_series(2, "Saga II")],
                                         nxt="https://fake.metron/api/series/?page=2")))
    out = mc.series_search(name="saga")
    assert [r["series"] for r in out] == ["Saga", "Saga II"]   # alias key, as Metron sends it
    assert len(http.calls) == 1                                  # never walks page 2


def test_series_issues_follows_every_page(monkeypatch):
    http = _use(monkeypatch,
                _Resp(_page([_base_issue(1, 1)], nxt="https://fake.metron/api/issue/?page=2")),
                _Resp(_page([_base_issue(2, 2)])))
    out = mc.series_issues(7)
    assert [i["number"] for i in out] == ["1", "2"]
    assert out[0]["issue"] == "Saga #1" and out[0]["image"].startswith("https://")
    assert len(http.calls) == 2


def test_issue_detail_keeps_title_list_under_name(monkeypatch):
    detail = _base_issue(5, 5) | {
        "publisher": {"id": 3, "name": "Image"}, "series": {
            "id": 7, "name": "Saga", "sort_name": "Saga", "volume": 1, "year_began": 2012,
            "series_type": {"id": 1, "name": "Ongoing Series"}},
        "alt_number": "", "title": "", "name": ["Chapter Five"], "price_currency": "USD",
        "rating": {"id": 1, "name": "Mature"}, "sku": "", "isbn": "", "upc": "", "desc": "d",
        "rating_count": 0, "resource_url": "https://metron.cloud/issue/5/"}
    _use(monkeypatch, _Resp(detail))
    d = mc.issue(5)
    assert d["name"] == ["Chapter Five"] and d["series"]["name"] == "Saga" and d["number"] == "5"


def test_reading_list_items_accept_series_without_id_and_follow_pages(monkeypatch):
    item = lambda n: {"id": n, "order": n, "issue_type": "Core Issue", "issue": {  # noqa: E731
        "id": n, "number": "1", "cover_date": "2015-07-01",
        "series": {"name": "Secret Wars", "volume": 1, "year_began": 2015}}}
    http = _use(monkeypatch, _Resp(_page([item(1)], nxt="https://fake.metron/api/reading_list/9/items/?page=2")),
                _Resp(_page([item(2)])))
    out = mc.reading_list_items(9)
    assert [i["order"] for i in out] == [1, 2] and "id" not in out[0]["issue"]["series"]
    assert len(http.calls) == 2


# ── pacing ───────────────────────────────────────────────────────────────────
def _hdr(burst_rem=19, sus_rem=4000, reset_in=30, sus_reset_in=7200):
    t = NOW()
    return {"X-RateLimit-Burst-Limit": "20", "X-RateLimit-Burst-Remaining": str(burst_rem),
            "X-RateLimit-Burst-Reset": str(int(t + reset_in)),
            "X-RateLimit-Sustained-Limit": "5000", "X-RateLimit-Sustained-Remaining": str(sus_rem),
            "X-RateLimit-Sustained-Reset": str(int(t + sus_reset_in))}


def test_handler_call_never_sleeps_when_burst_is_exhausted(monkeypatch, _fresh):
    _use(monkeypatch, _Resp(_series_json(), headers=_hdr(burst_rem=0, reset_in=30)))
    mc.series(7, block=False)                      # that response empties the burst window
    with pytest.raises(mc.RateLimitedError) as e:
        mc.series(7, block=False)
    assert 0 < e.value.seconds <= 30 and _fresh == []


def test_background_call_sleeps_out_a_short_wait(monkeypatch, _fresh):
    http = _use(monkeypatch, _Resp(_series_json(), headers=_hdr(burst_rem=0, reset_in=30)))
    mc.series(7)
    mc.series(7)                                   # block=True → waits, then goes through
    assert len(http.calls) == 2 and len(_fresh) == 1 and 0 < _fresh[0] <= 30


def test_background_call_stops_instead_of_sleeping_hours_on_the_daily_window(monkeypatch, _fresh):
    http = _use(monkeypatch, _Resp(_series_json(), headers=_hdr(sus_rem=0, sus_reset_in=7200)))
    mc.series(7)
    with pytest.raises(mc.RateLimitedError) as e:
        mc.series(7)
    assert e.value.seconds > 3600 and _fresh == [] and len(http.calls) == 1


def test_daily_reserve_stops_background_but_not_user_actions(monkeypatch, _fresh):
    http = _use(monkeypatch, _Resp(_series_json(), headers=_hdr(sus_rem=50)))
    mc.series(7)
    with pytest.raises(mc.RateLimitedError):
        mc.series(7, block=True)                   # background: reserve kept for people
    assert mc.series(7, block=False)["name"] == "Saga"   # a user action may use it
    assert len(http.calls) == 2


def test_server_429_handler_raises_with_a_minimum_cooldown(monkeypatch):
    _use(monkeypatch, _Resp({}, status=429, headers={"Retry-After": "5"}))
    with pytest.raises(mc.RateLimitedError) as e:
        mc.series(7, block=False)
    assert e.value.seconds == 60 and mc.seconds_remaining() > 50


def test_server_429_background_waits_once_then_succeeds(monkeypatch, _fresh):
    http = _use(monkeypatch, _Resp({}, status=429, headers={"Retry-After": "40"}), _Resp(_series_json()))
    assert mc.series(7)["name"] == "Saga"
    assert _fresh and max(_fresh) >= 60 and len(http.calls) == 2


# ── failure handling ─────────────────────────────────────────────────────────
def test_connection_error_fails_fast_afterwards(monkeypatch):
    http = _use(monkeypatch, requests.ConnectTimeout("timed out"))
    with pytest.raises(requests.ConnectionError):
        mc.series(7)
    t0 = time.monotonic()
    with pytest.raises(requests.ConnectionError, match="cooling down"):
        mc.series(7)
    assert len(http.calls) == 1 and time.monotonic() - t0 < 1


def test_http_error_is_a_requests_httperror_and_does_not_trip_failfast(monkeypatch):
    http = _use(monkeypatch, _Resp({"detail": "Not found."}, status=404), _Resp(_series_json()))
    with pytest.raises(requests.HTTPError):
        mc.series(999)
    assert mc.series(7)["name"] == "Saga" and len(http.calls) == 2


def test_missing_token_makes_metron_unavailable_not_a_crash(monkeypatch, caplog):
    monkeypatch.setattr(mc, "METRON_API_TOKEN", "")
    monkeypatch.setattr(mc, "METRON_USER", "old-user")
    with caplog.at_level("ERROR"):
        for _ in range(2):
            with pytest.raises(requests.ConnectionError, match="METRON_API_TOKEN"):
                mc.series(7)
    errors = [r for r in caplog.records if "METRON_API_TOKEN" in r.getMessage()]
    assert len(errors) == 1 and "no longer used" in errors[0].getMessage()   # logged once, mentions legacy creds


def test_rejected_token_trips_failfast_instead_of_hammering(monkeypatch):
    http = _use(monkeypatch, _Resp({"detail": "Invalid token."}, status=401))
    with pytest.raises(mc.MetronUnavailable, match="API token"):
        mc.series(7)
    with pytest.raises(requests.ConnectionError, match="cooling down"):
        mc.series(7)
    assert len(http.calls) == 1


def test_schema_mismatch_is_reported_as_invalid_response(monkeypatch):
    _use(monkeypatch, _Resp({"id": 7}))   # missing every required field
    with pytest.raises(requests.HTTPError, match="response invalid"):
        mc.series(7)
