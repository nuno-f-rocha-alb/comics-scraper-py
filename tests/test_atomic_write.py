"""A failed rewrite leaves the library comic byte-identical and nothing beside it; a successful one
writes the same ComicInfo.xml comicapi writes in place, keeping the file's mode and owner."""
import io
import os
import shutil
import stat
import zipfile

import pytest
from comicapi.comicarchive import ComicArchive
from comicapi.genericmetadata import GenericMetadata

import util
from metadata import metroninfo_io as mi
from metadata.comicinfo_io import write_cix, write_comicinfo
from metadata.tag_cbz_file import tag_cbz_file

NAME = "Saga #003 (2012).cbz"
OLD_XML = b'<?xml version="1.0"?><ComicInfo><Series>Old</Series><Notes>keep me</Notes></ComicInfo>'
MD = {"series_name": "Saga", "issue_number": "3", "title": "Three", "store_date": "2012-04-18"}


def _cbz(folder, xml=None, extra=None):
    path = os.path.join(folder, NAME)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("001.jpg", b"\xff\xd8page1" * 100)
        z.writestr("002.jpg", b"\xff\xd8page2" * 100)
        for name, data in (("ComicInfo.xml", xml), (mi.NAME, extra)):
            if data:
                z.writestr(name, data)
    return path


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _entries(path):
    with zipfile.ZipFile(path) as z:
        return [(i.filename, i.compress_type, z.read(i)) for i in z.infolist()]


def _fail_move(monkeypatch):
    """comicapi's rebuild has unlinked its file by the time it moves the temp into place."""
    def boom(*a, **k):
        raise OSError("stale file handle")
    monkeypatch.setattr(shutil, "move", boom)


def _fail_writestr(monkeypatch, entry):
    real = zipfile.ZipFile.writestr

    def boom(self, info, *a, **k):
        if getattr(info, "filename", info) == entry:
            raise OSError("no space left")
        return real(self, info, *a, **k)
    monkeypatch.setattr(zipfile.ZipFile, "writestr", boom)


@pytest.mark.parametrize("xml, fail", [
    (OLD_XML, _fail_move),                                     # rebuild: original already unlinked
    (OLD_XML, lambda m: _fail_writestr(m, "002.jpg")),         # rebuild: halfway through the pages
    (OLD_XML, lambda m: _fail_writestr(m, "ComicInfo.xml")),   # append after a good rebuild
    (None, lambda m: _fail_writestr(m, "ComicInfo.xml")),      # append only
])
@pytest.mark.parametrize("writer", [
    lambda p: tag_cbz_file(p, MD),
    lambda p: write_comicinfo(p, {"Series": "Saga", "Number": "3"}),
])
def test_failed_comicinfo_write_keeps_original(tmp_path, monkeypatch, xml, fail, writer):
    path = _cbz(tmp_path, xml)
    before = _bytes(path)
    fail(monkeypatch)
    assert not writer(path)
    assert _bytes(path) == before
    assert os.listdir(tmp_path) == [NAME]


@pytest.mark.parametrize("extra", [None, b"<MetronInfo/>"])  # append, then replace
def test_failed_metroninfo_write_keeps_original(tmp_path, monkeypatch, extra):
    path = _cbz(tmp_path, OLD_XML, extra)
    before = _bytes(path)
    _fail_writestr(monkeypatch, mi.NAME)
    assert mi.write_metroninfo(path, MD) is False
    assert _bytes(path) == before
    assert os.listdir(tmp_path) == [NAME]


def test_interrupt_leaves_nothing_behind(tmp_path, monkeypatch):
    path = _cbz(tmp_path, OLD_XML)
    before = _bytes(path)

    def interrupt(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(shutil, "move", interrupt)
    with pytest.raises(KeyboardInterrupt):
        tag_cbz_file(path, MD)
    assert _bytes(path) == before and os.listdir(tmp_path) == [NAME]


@pytest.mark.parametrize("xml", [None, OLD_XML])
def test_same_content_as_in_place_comicapi_write(tmp_path, xml):
    paths = []
    for sub in ("direct", "atomic"):
        (tmp_path / sub).mkdir()
        paths.append(_cbz(tmp_path / sub, xml))

    def meta():
        m = GenericMetadata()
        m.series, m.issue, m.title, m.year = "Saga", "3", "Três & <3>", 2012
        m.add_credit("Fiona Staples", "Cover", primary=False)
        return m

    assert ComicArchive(paths[0]).write_metadata(meta(), 1)
    assert write_cix(paths[1], meta())
    assert _entries(paths[1]) == _entries(paths[0])
    assert os.listdir(tmp_path / "atomic") == [NAME]


@pytest.mark.parametrize("xml", [None, OLD_XML])
def test_mode_and_owner_survive(tmp_path, xml):
    path = _cbz(tmp_path, xml)
    os.chmod(path, 0o664)
    if os.getuid() == 0:
        os.chown(path, 1234, 1235)
    before = os.stat(path)
    tag_cbz_file(path, MD)
    after = os.stat(path)
    assert stat.S_IMODE(after.st_mode) == 0o664
    assert (after.st_uid, after.st_gid) == (before.st_uid, before.st_gid)
    assert os.listdir(tmp_path) == [NAME]


class _Rar:
    """One readable page, then a corrupt one."""
    def __init__(self, path): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def infolist(self):
        return [zipfile.ZipInfo("01.jpg"), zipfile.ZipInfo("02.jpg")]

    def open(self, entry):
        if entry.filename == "02.jpg":
            raise OSError("corrupt entry")
        return io.BytesIO(b"page")


def test_partial_conversion_keeps_existing_sibling_cbz(tmp_path, monkeypatch):
    sibling = _cbz(tmp_path, OLD_XML)
    before = _bytes(sibling)
    cbr = sibling[:-1] + "r"
    with open(cbr, "wb") as fh:
        fh.write(b"rar")
    monkeypatch.setattr(util.rarfile, "RarFile", _Rar)
    util.convert_cbr_to_cbz(cbr)
    assert _bytes(sibling) == before
    assert sorted(os.listdir(tmp_path)) == sorted([NAME, os.path.basename(cbr)])
