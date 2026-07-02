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
