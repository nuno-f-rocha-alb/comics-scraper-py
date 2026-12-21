"""A getcomics collection post ('#1 – 8 (2015)', TPB, omnibus) must never be installed as a single issue."""
import os
import zipfile

import pytest

import util
import web.worker as worker

RANGE = "X-Men \u201992 #1 \u2013 8 (2015)"
GOOD = "X-Men \u201992 #1 (2015)"


class _Resp:
    status_code = 200
    def __init__(self, *titles):
        self.text = "".join(
            f'<div class="post-info"><h1 class="post-title"><a href="https://getcomics.org/marvel/p{i}/">{t}</a></h1></div>'
            for i, t in enumerate(titles))


def _search(monkeypatch, *titles):
    monkeypatch.setattr("requests.get", lambda *a, **k: _Resp(*titles))
    return worker._search_for_issue("X-Men '92", "x-men '92", "1", "1", None, series_year=2015)


def test_range_post_is_not_issue_one(monkeypatch):
    with pytest.raises(Exception, match="not found"):
        _search(monkeypatch, RANGE)


def test_single_issue_post_still_wins_over_a_range_post(monkeypatch):
    url, title = _search(monkeypatch, RANGE, GOOD)
    assert title == GOOD


@pytest.mark.parametrize("title,expected", [
    ("X-Men \u201992 #1 \u2013 8 (2015)", True),
    ("Spawn #1-10 (1992)", True),
    ("X-Men \u201992 #1 \u2013 10 + TPBs (2016-2017)", True),
    ("Warzones! #1 (TPB) (2016)", True),
    ("Saga Omnibus #1 (2020)", True),
    ("X-Men \u201992 #1 (2015)", False),
    ("Marvel Zombies #1 (of 5) (2026)", False),
    ("Batman #1.5 (2026)", False),
])
def test_is_collection_post(title, expected):
    assert util.is_collection_post(title) is expected


def _zip_of(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for n in names:
            z.writestr(n, b"x")


def test_zip_with_several_comics_is_refused(tmp_path):
    src = tmp_path / "X-Men '92 #001 (2015).zip"
    _zip_of(src, ["pack/X-Men 001.cbr", "pack/X-Men 002.cbr", "pack/Variants/001.cbz"])
    with pytest.raises(util.NotASingleIssue):
        util.unwrap_download(str(src))
    assert not (tmp_path / "X-Men '92 #001 (2015).cbz").exists()


def test_single_comic_zips_still_unwrap(tmp_path):
    pages = tmp_path / "a.zip"
    _zip_of(pages, ["001.jpg", "002.jpg"])
    assert util.unwrap_download(str(pages)).endswith("a.cbz")
