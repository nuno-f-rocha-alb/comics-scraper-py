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
import util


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


def _wrap(path, inner_name, inner_bytes, xml=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(inner_name, inner_bytes)
        if xml:
            z.writestr("ComicInfo.xml", xml)


def _inner_zip_bytes(tmp_path):
    p = tmp_path / "_inner.zip"
    _zip(p)
    return p.read_bytes()


def test_zip_wrapping_a_cbr_is_unwrapped(tmp_path):
    src = tmp_path / "A-Force #005 (2015).zip"
    _wrap(src, "A-Force 005 (2016) GetComics.INFO.cbr", b"Rar!\x1a\x07\x01\x00fake")
    out = util.unwrap_download(str(src))
    assert out.endswith("A-Force #005 (2015).cbr")
    assert open(out, "rb").read().startswith(b"Rar!") and not src.exists()


def test_zip_wrapping_a_zip_named_cbr_becomes_cbz(tmp_path):
    src = tmp_path / "X #001 (2015).zip"
    _wrap(src, "X 001.cbr", _inner_zip_bytes(tmp_path))
    out = util.unwrap_download(str(src))
    assert out.endswith("X #001 (2015).cbz")
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["001.jpg"]


def test_library_cbz_wrapping_a_cbz_is_repaired_keeping_comicinfo(tmp_path):
    p = tmp_path / "Y #002 (2015).cbz"
    _wrap(p, "Y 002.cbz", _inner_zip_bytes(tmp_path), xml=b"<ComicInfo/>")
    assert util.repair_nested_cbz(str(p)) is True
    with zipfile.ZipFile(p) as z:
        assert sorted(z.namelist()) == ["001.jpg", "ComicInfo.xml"]
    assert util.repair_nested_cbz(str(p)) is False      # already fine
    assert sorted(os.listdir(tmp_path)) == ["Y #002 (2015).cbz", "_inner.zip"]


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
