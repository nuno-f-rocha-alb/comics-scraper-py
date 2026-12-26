"""Reading-list routes: exact JSON for every status, and each series folder
listed / monitored query run once per request (not once per item)."""
from datetime import datetime

import web.app as appmod
from web.models import MonitoredIssue, ReadingList, ReadingListItem, Series


def _fixture(db, comic_file):
    # "Selective" has monitor rows (only #2); "All" has none (monitor-all).
    sel = Series(publisher="DC", series_name="Selective", year=2020)
    every = Series(publisher="DC", series_name="All", year=2021)
    db.add_all([sel, every]); db.flush()
    db.add(MonitoredIssue(series_id=sel.id, issue_number="02", issue_type="regular"))
    a = ReadingList(metron_id=1, name="A", num_items=6, added_at=datetime(2026, 1, 2),
                    synced_at=datetime(2026, 1, 3))
    b = ReadingList(metron_id=2, name="B", num_items=2, added_at=datetime(2026, 1, 1),
                    monitored_issue_types="Core Issue")
    db.add_all([a, b]); db.flush()
    rows = [  # (list, order, number, series_id) - inserted out of reading order on purpose
        (a, 2, "2", sel.id), (a, 1, "001", sel.id), (a, 3, "3", sel.id),
        (a, 4, "7", every.id), (a, 5, "1", None), (a, 6, "1", 999999),
        (b, 1, "1", sel.id), (b, 2, "1.5", every.id),
    ]
    for n, (rl, order, number, sid) in enumerate(rows):
        db.add(ReadingListItem(reading_list_id=rl.id, order=order, metron_issue_id=n, issue_type="Core Issue",
                               series_name="x", number=number, cover_year=2020, series_id=sid))
    db.commit()
    comic_file(sel, "Selective #001 (2020).cbz")
    comic_file(every, "All #1.5 (2021).cbz")
    return sel, every, a, b


def _count(monkeypatch):
    listed, queried = [], []
    extract, monitored = appmod._extract_nums, appmod.monitored_sets
    monkeypatch.setattr(appmod, "_extract_nums", lambda f: (listed.append(f), extract(f))[1])
    monkeypatch.setattr(appmod, "monitored_sets", lambda d, sid: (queried.append(sid), monitored(d, sid))[1])
    return listed, queried


def _summary(rl, metron_id, name, num_items, types, owned, total, unlinked, synced_at):
    return {"id": rl.id, "metron_id": metron_id, "name": name, "list_type": None, "attribution_source": None,
            "image_url": None, "average_rating": None, "num_items": num_items, "monitored_issue_types": types,
            "owned": owned, "total": total, "unlinked": unlinked, "synced_at": synced_at}


def test_index_json_and_one_lookup_per_series(client, db, comic_file, monkeypatch):
    sel, every, a, b = _fixture(db, comic_file)
    listed, queried = _count(monkeypatch)
    assert client.get("/api/reading-lists").json() == {"reading_lists": [
        _summary(a, 1, "A", 6, None, 1, 6, 1, "2026-01-03T00:00:00"),
        _summary(b, 2, "B", 2, ["Core Issue"], 2, 2, 0, None),
    ]}
    assert sorted(listed) == sorted([appmod._series_dir(sel), appmod._series_dir(every)])
    assert sorted(queried) == sorted([sel.id, every.id])


def test_detail_json_and_one_lookup_per_series(client, db, comic_file, monkeypatch):
    sel, every, a, _b = _fixture(db, comic_file)
    listed, queried = _count(monkeypatch)
    expected = [  # (number, series_id, status)
        ("001", sel.id, "owned"), ("2", sel.id, "monitored"), ("3", sel.id, "missing"),
        ("7", every.id, "monitored"), ("1", None, "untracked"), ("1", 999999, "untracked"),
    ]
    assert client.get(f"/api/reading-lists/{a.id}").json() == {
        **_summary(a, 1, "A", 6, None, 1, 6, 1, "2026-01-03T00:00:00"),
        "items": [{"order": order, "issue_type": "Core Issue", "series_name": "x", "number": number,
                   "cover_year": 2020, "series_id": sid, "status": status}
                  for order, (number, sid, status) in enumerate(expected, 1)],
    }
    assert sorted(listed) == sorted([appmod._series_dir(sel), appmod._series_dir(every)])
    assert sorted(queried) == sorted([sel.id, every.id])
