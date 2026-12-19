"""End-to-end through real sockets: metron_client → mokkari → requests → a stdlib
HTTP server that speaks the Metron API shape (METRON_BASE_URL points at it).
Covers auth header, query params, pagination links, and the app-level shape."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

import metadata.metron_client as mc

_MOD = "2026-01-01T00:00:00Z"


def _series(i, name="Saga"):
    return {"id": i, "series": name, "year_began": 2012, "issue_count": 3, "volume": 1, "modified": _MOD,
            "publisher": {"id": 3, "name": "Image"}, "series_type": {"id": 1, "name": "Ongoing Series"},
            "cv_id": 18511}


def _issue(i, n):
    return {"id": i, "issue": f"Saga #{n}", "number": str(n), "cover_date": "2012-03-01", "store_date": "2012-03-14",
            "image": "https://static.metron.cloud/x.jpg", "cover_hash": "", "modified": _MOD,
            "series": {"id": 7, "name": "Saga", "volume": 1, "year_began": 2012}}


class _Metron(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        type(self).seen.append((u.path, q, self.headers.get("Authorization")))
        base = f"http://127.0.0.1:{self.server.server_port}/api"
        if u.path == "/api/series/":
            body = {"count": 2, "next": f"{base}/series/?page=2", "previous": None,
                    "results": [_series(1), _series(2, "Saga II")]}
        elif u.path == "/api/issue/" and q.get("page") == "2":
            body = {"count": 3, "next": None, "previous": None, "results": [_issue(3, 3)]}
        elif u.path == "/api/issue/":
            body = {"count": 3, "next": f"{base}/issue/?series_id={q['series_id']}&ordering=number&page=2",
                    "previous": None, "results": [_issue(1, 1), _issue(2, 2)]}
        elif u.path == "/api/reading_list/9/items/":
            body = {"count": 1, "next": None, "previous": None, "results": [
                {"id": 1, "order": 1, "issue_type": "Core Issue", "issue": {
                    "id": 5, "number": "1", "cover_date": "2015-07-01",
                    "series": {"name": "Secret Wars", "volume": 1, "year_began": 2015}}}]}
        else:
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"detail": "Not found."}')
            return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-RateLimit-Burst-Limit", "20")
        self.send_header("X-RateLimit-Burst-Remaining", "19")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def metron(monkeypatch):
    _Metron.seen = []
    srv = HTTPServer(("127.0.0.1", 0), _Metron)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(mc, "METRON_BASE_URL", f"http://127.0.0.1:{srv.server_port}/api")
    monkeypatch.setattr(mc, "METRON_API_TOKEN", "secret-token")
    monkeypatch.setattr(mc, "METRON_PROXY_URL", "")
    monkeypatch.setattr(mc, "_session", None)
    monkeypatch.setattr(mc, "_available_after", 0)
    monkeypatch.setattr(mc, "_down_until", 0)
    yield _Metron
    srv.shutdown()
    mc._session.close() if mc._session else None


def test_search_sends_bearer_token_and_query_and_reads_only_the_first_page(metron):
    out = mc.series_search(name="saga", year_began=2012)
    assert [r["series"] for r in out] == ["Saga", "Saga II"]
    assert len(metron.seen) == 1                     # `next` exists but a search never follows it
    path, q, auth = metron.seen[0]
    assert path == "/api/series/" and q == {"name": "saga", "year_began": "2012"}
    assert auth == "Bearer secret-token"


def test_all_issues_of_a_series_come_from_every_page_in_order(metron):
    out = mc.series_issues(7)
    assert [i["number"] for i in out] == ["1", "2", "3"]
    assert [s[1].get("page") for s in metron.seen] == [None, "2"]
    assert metron.seen[0][1]["ordering"] == "number" and metron.seen[0][1]["series_id"] == "7"


def test_reading_list_items_keep_the_real_payload(metron):
    items = mc.reading_list_items(9)
    assert items[0]["issue_type"] == "Core Issue" and items[0]["issue"]["series"]["name"] == "Secret Wars"


def test_unknown_resource_is_an_httperror(metron):
    import requests
    with pytest.raises(requests.HTTPError):
        mc.series(404)
