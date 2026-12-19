"""The series detail payload carries the on-disk folder (Sonarr-style path chip)."""
import os

from web.models import Series


def test_detail_includes_folder(db, client):
    s = Series(publisher="Boom! Studios", series_name="Shrinking", year=2023, enabled=True)
    db.add(s)
    db.commit()

    r = client.get(f"/api/series/{s.id}/detail")
    assert r.status_code == 200
    folder = r.json()["folder"]
    assert folder.endswith(os.path.join("Boom! Studios", "Shrinking (2023)"))


def test_issues_fall_back_to_local_files_when_metron_is_down(client, db, monkeypatch, tmp_path):
    import requests
    import web.app as appmod
    from web.models import Series
    s = Series(publisher="Marvel", series_name="Down", year=2015, metron_series_id=1)
    db.add(s); db.commit()
    monkeypatch.setattr(appmod, "_local_issue_numbers", lambda _s: {"2", "1", "10"})

    def boom(*a, **k):
        raise requests.ConnectionError("Metron unreachable (cooling down)")
    monkeypatch.setattr(appmod, "_get_or_fetch_metron_issues", boom)

    r = client.get(f"/api/series/{s.id}/issues")
    assert r.status_code == 200
    body = r.json()
    assert body["metron_unavailable"] is True
    assert [i["number"] for i in body["regular"]] == ["1", "2", "10"]
    assert {i["status"] for i in body["regular"]} == {"downloaded"}
