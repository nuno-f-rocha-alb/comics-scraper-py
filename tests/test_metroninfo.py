"""MetronInfo.xml: built from the normalised dict, validated against the official v1.2 XSD,
written next to ComicInfo.xml, and never able to break tagging."""
import zipfile
import xml.etree.ElementTree as ET

import pytest

from metadata import metroninfo_io as mi
from metadata.tag_cbz_file import tag_cbz_file

METRON = {
    "series_name": "Saga", "issue_number": "3", "title": "Chapter Three, Part 2", "publisher": "Image Comics",
    "description": "A <b>space</b> opera & more.", "issue_count": 66, "store_date": "2012-04-18",
    "metron_issue_id": 1001, "metron_series_id": 9164, "metron_publisher_id": 3, "series_year": 2012, "volume": 1,
    "cover_date": "2012-06-01", "stories": ["Chapter Three", "Part 2"], "comicvine_issue_id": 366245,
}
CV_ONLY = {
    "series_name": "Saga", "issue_number": "3", "title": "Chapter Three", "publisher": "Image", "description": "d",
    "issue_count": 66, "store_date": "2012-04-18", "cover_date": "2012-06-01", "comicvine_issue_id": 366245,
}


def _cbz(tmp_path, name="Saga #003 (2012).cbz"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
        z.writestr("001.jpg", b"\xff\xd8page1")
        z.writestr("002.jpg", b"\xff\xd8page2")
    return str(p)


def _doc(xml: bytes) -> ET.Element:
    return ET.fromstring(xml)


def test_metron_source_maps_ids_series_dates_and_stories():
    xml = mi.build_xml(METRON)
    mi._get_schema().validate(xml.decode())
    r = _doc(xml)
    ids = {i.get("source"): (i.text, i.get("primary")) for i in r.find("IDS")}
    assert ids == {"Metron": ("1001", "true"), "Comic Vine": ("366245", None)}
    assert r.find("Publisher").get("id") == "3" and r.findtext("Publisher/Name") == "Image Comics"
    s = r.find("Series")
    assert s.get("id") == "9164" and s.findtext("Name") == "Saga" and s.findtext("StartYear") == "2012"
    assert s.findtext("IssueCount") == "66" and s.findtext("Volume") == "1"
    assert [x.text for x in r.find("Stories")] == ["Chapter Three", "Part 2"]
    assert r.findtext("Number") == "3" and r.findtext("StoreDate") == "2012-04-18" and r.findtext("CoverDate") == "2012-06-01"
    assert r.findtext("Summary") == "A <b>space</b> opera & more."          # escaped on the wire, intact when parsed


def test_comicvine_source_has_no_metron_ids_and_cv_is_primary():
    xml = mi.build_xml(CV_ONLY)
    mi._get_schema().validate(xml.decode())
    r = _doc(xml)
    assert [(i.get("source"), i.get("primary")) for i in r.find("IDS")] == [("Comic Vine", "true")]
    assert r.find("Series").get("id") is None and r.find("Publisher").get("id") is None
    assert [x.text for x in r.find("Stories")] == ["Chapter Three"]      # falls back to the title


def test_unusable_values_are_left_out_not_invalid():
    md = dict(METRON, store_date="soon", cover_date="2012", series_year="n/a", issue_count=0, volume="x")
    xml = mi.build_xml(md)
    mi._get_schema().validate(xml.decode())
    r = _doc(xml)
    assert r.find("StoreDate") is None and r.find("CoverDate") is None
    assert r.find("Series/StartYear") is None and r.find("Series/IssueCount") is None and r.find("Series/Volume") is None


def test_no_series_name_builds_nothing():
    assert mi.build_xml({"issue_number": "1"}) is None


def test_tagging_writes_both_xml_files_and_keeps_pages(tmp_path):
    cbz = _cbz(tmp_path)
    tag_cbz_file(cbz, METRON)
    with zipfile.ZipFile(cbz) as z:
        names = z.namelist()
        assert "ComicInfo.xml" in names and mi.NAME in names and {"001.jpg", "002.jpg"} <= set(names)
        assert z.read("002.jpg") == b"\xff\xd8page2"
        mi._get_schema().validate(z.read(mi.NAME).decode())
        assert b"<Series>Saga</Series>" in z.read("ComicInfo.xml")


def test_retag_replaces_instead_of_duplicating(tmp_path):
    cbz = _cbz(tmp_path)
    tag_cbz_file(cbz, METRON)
    tag_cbz_file(cbz, dict(METRON, title="New", stories=["New"], metron_issue_id=2002))
    with zipfile.ZipFile(cbz) as z:
        assert z.namelist().count(mi.NAME) == 1 and z.testzip() is None
        assert _doc(z.read(mi.NAME)).findtext("IDS/ID") == "2002"
        assert "ComicInfo.xml" in z.namelist() and "001.jpg" in z.namelist()


def test_invalid_xml_never_blocks_or_touches_the_archive(tmp_path, monkeypatch):
    cbz = _cbz(tmp_path)
    monkeypatch.setattr(mi, "build_xml", lambda m: b"<MetronInfo><Bogus/></MetronInfo>")
    tag_cbz_file(cbz, METRON)                                          # must not raise
    with zipfile.ZipFile(cbz) as z:
        assert mi.NAME not in z.namelist() and "ComicInfo.xml" in z.namelist()
    assert mi.write_metroninfo(cbz, METRON) is False


def test_unreadable_archive_returns_false_without_raising(tmp_path):
    bad = tmp_path / "x.cbz"
    bad.write_bytes(b"not a zip")
    assert mi.write_metroninfo(str(bad), METRON) is False


def test_metron_lookup_carries_the_extra_keys(patch_metron):
    from metadata.get_comic_metadata_metron import get_comic_metadata_metron, _series_cache
    _series_cache.clear()
    issue = {"id": 1001, "number": "3", "name": ["Chapter Three"], "cover_date": "2012-06-01", "store_date": "2012-04-18",
             "desc": "d", "cv_id": 366245, "series": {"id": 9164, "name": "Saga"}}
    series = {"id": 9164, "publisher": {"id": 3, "name": "Image Comics"}, "issue_count": 66, "year_began": 2012, "volume": 1}

    def handler(fn, *a, **k):
        return {"issues_page": [{"id": 1001}], "issue": issue, "series": series}[fn]
    patch_metron(handler)
    md = get_comic_metadata_metron(("Image", "Saga", "2012", None, None, "9164"), "3")
    assert (md["metron_issue_id"], md["metron_series_id"], md["metron_publisher_id"]) == (1001, 9164, 3)
    assert (md["series_year"], md["volume"], md["cover_date"], md["stories"], md["comicvine_issue_id"]) == (2012, 1, "2012-06-01", ["Chapter Three"], 366245)
    mi._get_schema().validate(mi.build_xml(md).decode())


def test_manual_comicinfo_edit_drops_the_stale_metroninfo(tmp_path):
    from metadata.comicinfo_io import write_comicinfo
    cbz = _cbz(tmp_path)
    tag_cbz_file(cbz, METRON)
    assert write_comicinfo(cbz, {"Series": "Saga", "Number": "3", "Title": "Fixed by hand"})
    with zipfile.ZipFile(cbz) as z:
        assert mi.NAME not in z.namelist() and "ComicInfo.xml" in z.namelist() and "002.jpg" in z.namelist()
        assert b"Fixed by hand" in z.read("ComicInfo.xml")


def test_remove_is_a_noop_without_metroninfo(tmp_path):
    cbz = _cbz(tmp_path)
    assert mi.remove_metroninfo(cbz) is True
    with zipfile.ZipFile(cbz) as z:
        assert z.namelist() == ["001.jpg", "002.jpg"]
