"""METRON_PROXY_URL: Metron calls (and only those) go through the proxy, even when
the environment sets HTTPS_PROXY; an unreachable proxy trips the fail-fast cooldown."""
import socket
import threading

import pytest
import requests

import metadata.metron_client as mc


def _fake_proxy():
    """One-shot proxy: records the request line, answers 502 (so no TLS needed)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    seen = {}

    def run():
        conn, _ = srv.accept()
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        seen["line"] = data.split(b"\r\n", 1)[0].decode()
        conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        conn.close()
        srv.close()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return srv.getsockname()[1], seen, t


def test_metron_request_goes_through_the_proxy(monkeypatch):
    port, seen, t = _fake_proxy()
    proxy = f"http://127.0.0.1:{port}"
    monkeypatch.setattr(mc, "_PROXIES", {"http": proxy, "https": proxy})
    monkeypatch.setattr(mc, "_available_after", 0)
    monkeypatch.setattr(mc, "_down_until", 0)
    # An environment proxy must not win over the Metron one.
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    with pytest.raises(requests.ConnectionError):
        mc.get("https://metron.cloud/api/series/1/", block=False)
    t.join(5)
    assert seen["line"] == "CONNECT metron.cloud:443 HTTP/1.1"
    # proxy unreachable/refusing → same fail-fast as a direct connect failure
    with pytest.raises(requests.ConnectionError, match="cooling down"):
        mc.get("https://metron.cloud/api/series/1/", block=False)


def test_empty_proxy_url_means_direct():
    assert mc._proxies_for("") is None
    assert mc._proxies_for("http://u:p@h:3128") == {"http": "http://u:p@h:3128", "https": "http://u:p@h:3128"}
