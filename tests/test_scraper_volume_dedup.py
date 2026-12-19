"""getcomics posts of LATER volumes with the same series name ("Runaways #1 (2017)",
"(2025)") passed the name/year filters and were staged under the same file name as
the real issue ("Runaways #001 (2015)"), overwriting it — the library got the wrong
volume's file, and the second install failed with "No such file". For one issue
number only the earliest-year post (the series' own volume) may be downloaded."""
import os

import downloader.check_and_download_comics as cad

ENTRY = ("Marvel", "Runaways", "2015", None, None, None, None)


def _run(monkeypatch, tmp_path, titles):
    downloaded = []

    def fake_download(url, staging, name, num, year):
        downloaded.append(url)
        return os.path.join(staging, f"{name} #{num} ({year}).cbz")

    monkeypatch.setattr(cad, "get_comic_download_url", lambda u: u)
    monkeypatch.setattr(cad, "download_file", fake_download)
    monkeypatch.setattr(cad, "staging_dir", lambda: str(tmp_path))
    monkeypatch.setattr(cad, "process_downloaded_comic", lambda e, p, n: p)
    monkeypatch.setattr(cad, "install_to_library", lambda s, d: s)
    monkeypatch.setattr(cad.time, "sleep", lambda *a: None)
    local = tmp_path / "lib"
    local.mkdir()
    cad.check_and_download_comics(ENTRY, [(t, f"http://gc/{t}") for t in titles], str(local))
    return downloaded


def test_later_volume_post_is_not_downloaded(monkeypatch, tmp_path):
    # newest-first listing, as getcomics returns it
    got = _run(monkeypatch, tmp_path, [
        "Runaways #1 (2025)", "Runaways #1 (2017)", "Runaways #1 (2015)",
        "Runaways #2 (2017)", "Runaways #2 (2015)",
    ])
    assert sorted(got) == ["http://gc/Runaways #1 (2015)", "http://gc/Runaways #2 (2015)"]


def test_issue_only_in_later_volume_still_downloads(monkeypatch, tmp_path):
    got = _run(monkeypatch, tmp_path, ["Runaways #3 (2017)"])
    assert got == ["http://gc/Runaways #3 (2017)"]


def test_existing_file_with_dash_variant_name_counts_as_present(monkeypatch, tmp_path):
    entry = ("Marvel", "Amazing Spider-Man – Renew Your Vows", "2015", None, None, None, None)
    local = tmp_path / "lib"
    local.mkdir()
    (local / "Amazing Spider-Man - Renew Your Vows #001.cbz").write_bytes(b"x")   # legacy name, no year
    got = []
    monkeypatch.setattr(cad, "get_comic_download_url", lambda u: u)
    monkeypatch.setattr(cad, "download_file",
                        lambda url, st, name, num, year: got.append(url) or os.path.join(st, f"{name} #{num} ({year}).cbz"))
    monkeypatch.setattr(cad, "staging_dir", lambda: str(tmp_path))
    monkeypatch.setattr(cad, "process_downloaded_comic", lambda e, p, n: p)
    monkeypatch.setattr(cad, "install_to_library", lambda s, d: s)
    monkeypatch.setattr(cad.time, "sleep", lambda *a: None)
    cad.check_and_download_comics(entry, [
        ("Amazing Spider-Man – Renew Your Vows #1 (2015)", "http://gc/1"),
        ("Amazing Spider-Man – Renew Your Vows #2 (2015)", "http://gc/2"),
    ], str(local))
    assert got == ["http://gc/2"]          # #1 already there, only #2 is new
