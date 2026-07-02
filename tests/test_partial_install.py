"""Part A: a per-issue download failure inside check_and_download_comics must not
orphan the issues already staged. A Cloudflare 403 stops the series (break) but
still installs what downloaded; a one-off failure skips just that issue (continue).
Network + metadata + install are mocked; nothing touches disk beyond a temp dir."""
import os

import pytest

import downloader.check_and_download_comics as cad


class _Resp:
    status_code = 403


class _CF403(Exception):
    def __init__(self):
        self.response = _Resp()


ENTRY = ("Image", "House of Slaughter", "2021", None, None, None, None)


def _drive(monkeypatch, tmp_path, count, fail_on, exc):
    """Run the scraper over `count` issues; download_file raises `exc` on issue
    `fail_on`. Returns (installed_nums, attempted_nums)."""
    installed, attempted = [], []

    def fake_url(comic_url):
        attempted.append(comic_url.rsplit("/", 1)[-1])
        return comic_url

    def fake_download(url, staging, name, num, year):
        if int(num) == fail_on:
            raise exc()
        return os.path.join(staging, f"{name} #{num} ({year}).cbz")

    monkeypatch.setattr(cad, "get_comic_download_url", fake_url)
    monkeypatch.setattr(cad, "download_file", fake_download)
    monkeypatch.setattr(cad, "staging_dir", lambda: str(tmp_path))
    monkeypatch.setattr(cad, "process_downloaded_comic", lambda entry, path, num: path)
    monkeypatch.setattr(cad, "install_to_library",
                        lambda staged, dest: installed.append(os.path.basename(staged)) or staged)
    monkeypatch.setattr(cad.time, "sleep", lambda *a: None)

    local = tmp_path / "lib"
    local.mkdir()
    available = [(f"House of Slaughter #{i} (2021)", f"http://gc/{i}") for i in range(1, count + 1)]
    cad.check_and_download_comics(ENTRY, available, str(local))
    return installed, attempted


def test_cf_403_installs_downloaded_and_stops_series(monkeypatch, tmp_path, caplog):
    caplog.set_level("WARNING")
    installed, attempted = _drive(monkeypatch, tmp_path, count=5, fail_on=3, exc=_CF403)

    assert len(installed) == 2                 # #1, #2 installed despite #3 failing
    assert attempted == ["1", "2", "3"]        # stopped at the 403 — #4/#5 never tried
    assert "Cloudflare" in caplog.text


def test_non_403_failure_skips_one_and_continues(monkeypatch, tmp_path):
    installed, attempted = _drive(monkeypatch, tmp_path, count=5, fail_on=3, exc=RuntimeError)

    assert len(installed) == 4                  # all but the bad #3
    assert attempted == ["1", "2", "3", "4", "5"]   # kept going after the failure
