"""Regressions from a production log:
1. getcomics often serves .zip; the pipeline installed it as .zip, which the
   library scan / scraper existence check (only .cbz/.cbr) never sees → the issue
   showed as Missing and was re-downloaded every run.
2. Metron unreachable (connect timeout) cost 15s per issue; after one connect
   failure the client must fail fast for a while so callers fall back at once."""
import os
import time
import zipfile

import pytest
import requests

import downloader.process_downloaded_comic as proc
import metadata.metron_client as mc


def _zip(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("001.jpg", b"img")


def test_zip_download_is_installed_as_cbz(tmp_path, monkeypatch):
    monkeypatch.setattr(proc, "get_comic_metadata", lambda e, n: None)
    src = tmp_path / "Mrs. Deadpool #002 (2015).zip"
    _zip(src)
    out = proc.process_downloaded_comic(("Marvel", "Mrs. Deadpool", "2015"), str(src), "2")
    assert out == str(tmp_path / "Mrs. Deadpool #002 (2015).cbz")
    assert os.path.isfile(out) and not src.exists()


def test_cbz_passes_through_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr(proc, "get_comic_metadata", lambda e, n: None)
    src = tmp_path / "Saga #001 (2012).cbz"
    _zip(src)
    assert proc.process_downloaded_comic(("Image", "Saga", "2012"), str(src), "1") == str(src)


def test_metron_connect_failure_fails_fast_afterwards(monkeypatch):
    calls = []

    class _Sess:
        def get(self, *a, **k):
            calls.append(1)
            raise requests.ConnectTimeout("timed out")

    monkeypatch.setattr(mc, "_session", _Sess())
    monkeypatch.setattr(mc, "_available_after", 0)
    monkeypatch.setattr(mc, "_down_until", 0)
    with pytest.raises(requests.ConnectionError):
        mc.get("https://metron.cloud/api/issue/", block=True)
    t0 = time.monotonic()
    with pytest.raises(requests.ConnectionError):
        mc.get("https://metron.cloud/api/issue/", block=True)   # no second network attempt
    assert len(calls) == 1 and time.monotonic() - t0 < 1
