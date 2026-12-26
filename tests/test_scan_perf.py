"""The faster scan (zip fast path, parallel prechecks) must give the same results as the old code."""
import io
import threading
import time
import zipfile

import pytest
from comicapi.comicarchive import ComicArchive

import retag_comics


def _old_has_metadata(path):  # `main`'s implementation, the reference
    meta = ComicArchive(path).read_metadata(1)
    return bool(meta.series)


def _xml(body):
    return f"<?xml version='1.0'?><ComicInfo>{body}</ComicInfo>"


TAGGED = _xml("<Series>Spawn</Series>")
PAGE = {"001.jpg": b"page"}


def _zip(entries, compression=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _corrupt_comicinfo():  # stored entry with a byte flipped: listing works, reading fails the CRC
    return _zip({**PAGE, "ComicInfo.xml": TAGGED}).replace(b"Spawn", b"Spawm")


CASES = {
    "tagged": _zip({**PAGE, "ComicInfo.xml": TAGGED}),
    "tagged_deflated": _zip({**PAGE, "ComicInfo.xml": TAGGED}, zipfile.ZIP_DEFLATED),
    "tagged_uppercase_ext": _zip({"001.JPG": b"p", "ComicInfo.xml": TAGGED}),
    "tagged_nested_page": _zip({"Spawn 001/001.webp": b"p", "ComicInfo.xml": TAGGED}),
    "tagged_with_pages": _zip({**PAGE, "ComicInfo.xml": _xml(
        "<Series>Spawn</Series><Pages><Page Image='0'/><Page Image='1'/></Pages>")}),
    "no_comicinfo": _zip(PAGE),
    "no_series": _zip({**PAGE, "ComicInfo.xml": _xml("<Title>x</Title>")}),
    "empty_series": _zip({**PAGE, "ComicInfo.xml": _xml("<Series></Series>")}),
    "empty_comicinfo": _zip({**PAGE, "ComicInfo.xml": ""}),
    "no_images": _zip({"ComicInfo.xml": TAGGED, "notes.txt": b"x"}),
    "only_dot_pages": _zip({"._001.jpg": b"p", "d/._002.jpg": b"p", "ComicInfo.xml": TAGGED}),
    "only_image_named_dir": _zip({"001.jpg/": b"", "ComicInfo.xml": TAGGED}),
    "wrong_case": _zip({**PAGE, "comicinfo.xml": TAGGED}),
    "nested_comicinfo": _zip({**PAGE, "d/ComicInfo.xml": TAGGED}),
    "malformed_xml": _zip({**PAGE, "ComicInfo.xml": "<ComicInfo><Series>"}),
    "wrong_root": _zip({**PAGE, "ComicInfo.xml": "<Other><Series>x</Series></Other>"}),
    "bad_page_number": _zip({**PAGE, "ComicInfo.xml": _xml("<Pages><Page Image='a'/></Pages>")}),
    "nested_rar": _zip({**PAGE, "extra.cbr": b"Rar!\x1a\x07\x00junk", "ComicInfo.xml": TAGGED}),
    "unreadable_comicinfo": _corrupt_comicinfo(),
    "empty_zip": _zip({}),
    "prefixed_zip": b"#!sfx\n" + _zip({**PAGE, "ComicInfo.xml": TAGGED}),
    "truncated": _zip({**PAGE, "ComicInfo.xml": TAGGED})[:-30],
    "not_a_zip": b"this is not an archive",
    "empty_file": b"",
}


def _outcome(fn, path):
    try:
        return fn(path)
    except Exception as exc:
        return type(exc)


@pytest.mark.parametrize("case", CASES)
def test_has_metadata_matches_old(tmp_path, case):
    path = tmp_path / "Spawn #001 (1992).cbz"
    path.write_bytes(CASES[case])
    assert _outcome(retag_comics.has_metadata, str(path)) == _outcome(_old_has_metadata, str(path))


def test_has_metadata_matches_old_on_missing_file_and_directory(tmp_path):
    for path in (str(tmp_path / "gone.cbz"), str(tmp_path)):
        assert _outcome(retag_comics.has_metadata, path) == _outcome(_old_has_metadata, path)


def test_fast_path_answers_without_comicapi(tmp_path, monkeypatch):
    path = tmp_path / "a.cbz"
    path.write_bytes(CASES["tagged"])
    monkeypatch.setattr(retag_comics, "ComicArchive", None)
    assert retag_comics.has_metadata(str(path)) is True


# ── retag_directory ──────────────────────────────────────────────────────────

ENTRY = ("Image", "Spawn", "1992", None, None, None, None)


@pytest.fixture
def scan(monkeypatch, tmp_path):
    """retag_directory with faked checks/lookups that record the order of events."""
    events = []
    monkeypatch.setattr(retag_comics, "get_comic_metadata",
                        lambda e, n: events.append(f"lookup {n}") or {"series": "x"})
    monkeypatch.setattr(retag_comics, "tag_cbz_file", lambda p, m: events.append("tag"))
    monkeypatch.setattr(retag_comics.os, "chown", lambda *a: None, raising=False)

    def _run(files, check, **kwargs):
        for name in files:
            (tmp_path / name).write_bytes(b"x")
        monkeypatch.setattr(retag_comics, "has_metadata", check)
        return retag_comics.retag_directory(ENTRY, str(tmp_path), **kwargs)

    return _run, events


def test_checks_run_in_parallel_but_results_are_used_in_order(scan):
    run, events = scan
    last_checked = threading.Event()

    def check(path):
        if "#001" in path:  # finishes only after a later file's check did
            assert last_checked.wait(5)
        if "#004" in path:
            last_checked.set()
        return "#002" in path

    files = [f"Spawn #00{i}.cbz" for i in (3, 1, 4, 2)] + ["cover.cbz", "notes.txt"]
    assert run(files, check) == (3, 1)
    assert events == ["lookup 1", "tag", "lookup 3", "tag", "lookup 4", "tag"]


def test_check_error_stops_the_folder_after_earlier_files(scan):
    run, events = scan

    def check(path):
        if "#002" in path:
            raise ValueError("bad xml")
        if "#001" in path:
            time.sleep(0.1)  # the error happens first in time
        return False

    with pytest.raises(ValueError):
        run([f"Spawn #00{i}.cbz" for i in (1, 2, 3)], check)
    assert events == ["lookup 1", "tag"]


@pytest.mark.parametrize("kwargs,expected", [({"force": True}, (2, 0)), ({"dry_run": True}, (1, 1))])
def test_force_and_dry_run_counts(scan, kwargs, expected):
    run, _ = scan
    checked = []
    assert run(["Spawn #001.cbz", "Spawn #002.cbz"],
               lambda p: checked.append(p) or "#001" in p, **kwargs) == expected
    assert len(checked) == (0 if kwargs.get("force") else 2)


def test_folder_with_cbr_checks_lazily_in_the_calling_thread(scan, monkeypatch):
    run, events = scan
    monkeypatch.setattr(retag_comics, "ensure_cbz", lambda p: p)
    main = threading.current_thread()

    def check(path):
        assert threading.current_thread() is main
        events.append("check " + path[-8:])
        return False

    assert run(["Spawn #001.cbr", "Spawn #002.cbz"], check) == (2, 0)
    assert events == ["check #001.cbr", "lookup 1", "tag", "check #002.cbz", "lookup 2", "tag"]
