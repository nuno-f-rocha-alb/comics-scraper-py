"""Write MetronInfo.xml (schema v1.2) next to ComicInfo.xml inside a .cbz.

Best-effort: a failure here is logged and returns False, it never blocks tagging
(ComicInfo.xml is already written by then). The XML is built from the normalised
metadata dict (extra optional keys carry ids/dates) and validated against the
official XSD before it touches the archive.
"""
import logging
import os
import re
import shutil
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile

import xmlschema

log = logging.getLogger(__name__)

NAME = "MetronInfo.xml"
_XSD = os.path.join(os.path.dirname(__file__), "schemas", "MetronInfo-1.2.xsd")
_schema = None
_schema_lock = threading.Lock()
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR = re.compile(r"^\d{4}$")


def _get_schema():
    global _schema
    with _schema_lock:
        if _schema is None:
            _schema = xmlschema.XMLSchema11(_XSD)
    return _schema


def _text(parent, tag, value, **attrib):
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrib.items() if v not in (None, "")})
    el.text = str(value)
    return el


def _positive_int(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def build_xml(metadata: dict) -> bytes | None:
    """MetronInfo.xml bytes (unvalidated) or None when there is no series name (the only required field)."""
    series_name = (metadata.get("series_name") or "").strip()
    if not series_name:
        return None
    from_metron = bool(metadata.get("metron_issue_id"))
    root = ET.Element("MetronInfo")

    ids = []
    if metadata.get("metron_issue_id"):
        ids.append(("Metron", metadata["metron_issue_id"], True))
    if metadata.get("comicvine_issue_id"):
        ids.append(("Comic Vine", metadata["comicvine_issue_id"], not from_metron))
    if ids:
        ids_el = ET.SubElement(root, "IDS")
        for source, value, primary in ids:
            _text(ids_el, "ID", value, source=source, primary="true" if primary else None)

    if metadata.get("publisher"):
        pub = ET.SubElement(root, "Publisher", {"id": str(metadata["metron_publisher_id"])}
                            if from_metron and metadata.get("metron_publisher_id") else {})
        _text(pub, "Name", metadata["publisher"])

    series = ET.SubElement(root, "Series", {"id": str(metadata["metron_series_id"])}
                           if from_metron and metadata.get("metron_series_id") else {})
    _text(series, "Name", series_name)
    volume = metadata.get("volume")
    if volume not in (None, ""):
        try:
            if int(volume) >= 0:
                _text(series, "Volume", int(volume))
        except (TypeError, ValueError):
            pass
    if _YEAR.match(str(metadata.get("series_year") or "")):
        _text(series, "StartYear", metadata["series_year"])
    if _positive_int(metadata.get("issue_count")):
        _text(series, "IssueCount", _positive_int(metadata["issue_count"]))

    if metadata.get("issue_number"):
        _text(root, "Number", metadata["issue_number"])
    stories = [s for s in (metadata.get("stories") or []) if s]
    if not stories and metadata.get("title"):
        stories = [metadata["title"]]
    if stories:
        st = ET.SubElement(root, "Stories")
        for s in stories:
            _text(st, "Story", s)
    if metadata.get("description"):
        _text(root, "Summary", metadata["description"])
    for tag, key in (("CoverDate", "cover_date"), ("StoreDate", "store_date")):
        if _DATE.match(str(metadata.get(key) or "")):
            _text(root, tag, metadata[key])

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _install(cbz_path: str, xml: bytes | None) -> None:
    """Add MetronInfo.xml to the zip; replace it (zip rewrite) if already there; xml=None removes it."""
    with zipfile.ZipFile(cbz_path) as z:
        present = any(i.filename == NAME for i in z.infolist())
    if not present:
        if xml is not None:
            with zipfile.ZipFile(cbz_path, "a", zipfile.ZIP_DEFLATED) as z:
                z.writestr(NAME, xml)
        return
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cbz_path) or ".", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(cbz_path) as src, zipfile.ZipFile(tmp, "w") as dst:
            for item in src.infolist():
                if item.filename != NAME:
                    dst.writestr(item, src.read(item.filename), compress_type=item.compress_type)
            if xml is not None:
                dst.writestr(NAME, xml, compress_type=zipfile.ZIP_DEFLATED)
        shutil.copymode(cbz_path, tmp)
        os.replace(tmp, cbz_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def write_metroninfo(cbz_path: str, metadata: dict) -> bool:
    """Validate and write MetronInfo.xml. True when written; False (logged) otherwise — never raises."""
    try:
        xml = build_xml(metadata)
        if xml is None:
            log.info("MetronInfo skipped for %s: no series name", cbz_path)
            return False
        _get_schema().validate(xml.decode("utf-8"))
        _install(cbz_path, xml)
        log.info("Wrote %s to %s", NAME, cbz_path)
        return True
    except Exception as exc:
        log.warning("MetronInfo.xml not written to %s (%s): %s", cbz_path, type(exc).__name__, exc)
        return False


def remove_metroninfo(cbz_path: str) -> bool:
    """Drop a MetronInfo.xml that no longer matches a hand-edited ComicInfo.xml. Never raises."""
    try:
        _install(cbz_path, None)
        return True
    except Exception as exc:
        log.warning("Could not remove %s from %s (%s): %s", NAME, cbz_path, type(exc).__name__, exc)
        return False
