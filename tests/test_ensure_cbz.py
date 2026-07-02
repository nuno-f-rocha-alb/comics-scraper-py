"""Part B: library-facing tag/metadata paths must convert a .cbr to .cbz before
writing ComicInfo (CIX can't be written into RAR without the `rar` binary). rarfile
is mocked for the real-conversion case; downstream route tests fake the conversion
as a rename so no unrar binary is needed."""
import os

import pytest

import util
import retag_comics
import web.app as appmod
from web.models import Series


# ── B1: util.ensure_cbz ─────────────────────────────────────────────────────────

class _Entry:
    def __init__(self, name, fail=False):
        self.filename, self.fail = name, fail


class _FakeFile:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return b"page-bytes"


class _FakeRar:
    def __init__(self, entries): self._entries = entries
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def infolist(self): return self._entries
    def open(self, entry):
        if entry.fail:
            raise OSError("corrupt entry")
        return _FakeFile()


def test_ensure_cbz_converts_cbr(monkeypatch, tmp_path):
    cbr = tmp_path / "Book of Cutter #001 (2025).cbr"
    cbr.write_bytes(b"rar")
    monkeypatch.setattr(util.rarfile, "RarFile", lambda p: _FakeRar([_Entry("01.jpg")]))
    out = util.ensure_cbz(str(cbr))
    assert out.endswith(".cbz") and os.path.isfile(out)
    assert not cbr.exists()                          # clean → source removed


def test_ensure_cbz_noop_on_cbz(tmp_path):
    cbz = tmp_path / "Book #001 (2025).cbz"
    cbz.write_bytes(b"zip")
    assert util.ensure_cbz(str(cbz)) == str(cbz)


def test_ensure_cbz_partial_keeps_cbr(monkeypatch, tmp_path):
    cbr = tmp_path / "Book #001 (2025).cbr"
    cbr.write_bytes(b"rar")
    monkeypatch.setattr(util.rarfile, "RarFile",
                        lambda p: _FakeRar([_Entry("01.jpg"), _Entry("02.jpg", fail=True)]))
    out = util.ensure_cbz(str(cbr))
    assert out == str(cbr) and cbr.exists()          # partial → original path returned


# ── shared fake conversion (rename .cbr → .cbz, no unrar) ───────────────────────

def _fake_convert(path):
    cbz = os.path.splitext(path)[0] + ".cbz"
    os.rename(path, cbz)
    return cbz


def _series(db, name, year):
    s = Series(publisher="Image", series_name=name, year=year, enabled=True)
    db.add(s)
    db.commit()
    return s


# ── B3: retag_directory tags the .cbz, not the .cbr ─────────────────────────────

def test_retag_directory_converts_cbr_before_tag(monkeypatch, tmp_path):
    monkeypatch.setattr(util, "convert_cbr_to_cbz", _fake_convert)
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)
    monkeypatch.setattr(retag_comics, "get_comic_metadata", lambda *a, **k: {"series": "x"})
    tagged = []
    monkeypatch.setattr(retag_comics, "tag_cbz_file", lambda p, m: tagged.append(p))

    d = tmp_path / "series"
    d.mkdir()
    cbr = d / "Book of Cutter #001 (2025).cbr"
    cbr.write_bytes(b"rar")

    entry = ("Image", "Book of Cutter", "2025", None, None, None, None)
    retag_comics.retag_directory(entry, str(d), force=True)

    assert tagged and tagged[0].endswith(".cbz")     # tagged the converted file
    assert not cbr.exists()


# ── B4: metadata-save writes to a .cbz when handed a .cbr ───────────────────────

def test_metadata_save_converts_cbr(monkeypatch, db, client, comic_file):
    monkeypatch.setattr(util, "convert_cbr_to_cbz", _fake_convert)
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)
    written = []
    import metadata.comicinfo_io as cio
    monkeypatch.setattr(cio, "write_comicinfo", lambda path, fields: written.append(path) or True)

    s = _series(db, "Cutter Meta", 2023)
    comic_file(s, "Cutter Meta #001 (2023).cbr")

    r = client.post(f"/api/series/{s.id}/issues/1/metadata", json={})
    assert r.status_code == 200
    assert r.json()["filename"].endswith(".cbz")
    assert written and written[0].endswith(".cbz")   # CIX written into the .cbz


# ── B2: rename-apply lands a .cbz when the source is a .cbr ──────────────────────

def test_rename_apply_lands_cbz_for_cbr(monkeypatch, db, client, comic_file):
    monkeypatch.setattr(util, "convert_cbr_to_cbz", _fake_convert)
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)

    s = _series(db, "Cutter Rename", 2024)
    path = comic_file(s, "Cutter Rename #01 (2024).cbr")
    folder = os.path.dirname(path)

    r = client.post(f"/api/series/{s.id}/rename-apply", json={"renames": [{
        "folder": folder,
        "current": "Cutter Rename #01 (2024).cbr",
        "expected": "Cutter Rename #001 (2024).cbr",   # preview keeps the source ext
    }]})
    assert r.status_code == 200
    assert r.json() == {"renamed": 1, "errors": 0}
    assert os.path.isfile(os.path.join(folder, "Cutter Rename #001 (2024).cbz"))
    assert not os.path.exists(os.path.join(folder, "Cutter Rename #01 (2024).cbr"))


def test_rename_apply_failed_conversion_is_error_not_relabel(monkeypatch, db, client, comic_file):
    # ensure_cbz returns the original .cbr when conversion fails/partial. The rename
    # must NOT relabel the RAR as .cbz and must NOT report success.
    def _fake_fail(path):
        return os.path.splitext(path)[0] + ".cbz"  # claims a .cbz but never creates it, keeps .cbr

    monkeypatch.setattr(util, "convert_cbr_to_cbz", _fake_fail)
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)

    s = _series(db, "Cutter Broken", 2021)
    path = comic_file(s, "Cutter Broken #01 (2021).cbr")
    folder = os.path.dirname(path)

    r = client.post(f"/api/series/{s.id}/rename-apply", json={"renames": [{
        "folder": folder,
        "current": "Cutter Broken #01 (2021).cbr",
        "expected": "Cutter Broken #001 (2021).cbr",
    }]})
    assert r.status_code == 200
    assert r.json() == {"renamed": 0, "errors": 1}
    assert os.path.exists(os.path.join(folder, "Cutter Broken #01 (2021).cbr"))       # RAR untouched
    assert not os.path.exists(os.path.join(folder, "Cutter Broken #001 (2021).cbz"))  # not relabelled
