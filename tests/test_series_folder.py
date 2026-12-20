"""A series named 'X (2026)' must not get a folder 'X (2026) (2026)'; old doubled folders are renamed once."""
import os

import util
import web.app as appmod
from web.models import Series


def test_folder_name_adds_the_year_once():
    assert util.series_folder_name("Midnight Spider-Man (2026)", 2026) == "Midnight Spider-Man (2026)"
    assert util.series_folder_name("Saga", 2012) == "Saga (2012)"
    assert util.series_folder_name("Batman: Year One", 1987) == "Batman - Year One (1987)"


def test_series_dir_and_create_use_the_same_folder(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(appmod, "COMICS_BASE_DIR", str(tmp_path))
    s = Series(publisher="Marvel", series_name="Midnight Fantastic Four (2026)", year=2026)
    created = util.create_series_directory(("Marvel", s.series_name, s.year))
    assert os.path.basename(created) == "Midnight Fantastic Four (2026)"
    assert appmod._series_dir(s) == created


def test_migration_renames_doubled_folder(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    old = tmp_path / "Marvel" / "Midnight Fantastic Four (2026) (2026)"
    old.mkdir(parents=True)
    (old / "Midnight Fantastic Four (2026) #001 (2026).cbz").write_text("x")
    db.add(Series(publisher="Marvel", series_name="Midnight Fantastic Four (2026)", year=2026))
    db.commit()

    appmod._migrate_series_folders()

    new = tmp_path / "Marvel" / "Midnight Fantastic Four (2026)"
    assert not old.exists() and (new / "Midnight Fantastic Four (2026) #001 (2026).cbz").is_file()
    appmod._migrate_series_folders()  # idempotent


def test_migration_never_merges_two_folders(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    old = tmp_path / "Marvel" / "X (2026) (2026)"
    new = tmp_path / "Marvel" / "X (2026)"
    old.mkdir(parents=True); new.mkdir(parents=True)
    db.add(Series(publisher="Marvel", series_name="X (2026)", year=2026)); db.commit()
    appmod._migrate_series_folders()
    assert old.is_dir() and new.is_dir()


def test_migration_leaves_normal_series_alone(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    folder = tmp_path / "Image" / "Saga (2012)"
    folder.mkdir(parents=True)
    db.add(Series(publisher="Image", series_name="Saga", year=2012)); db.commit()
    appmod._migrate_series_folders()
    assert folder.is_dir()


# ── file names: the year suffix is not repeated either ───────────────────────
def test_expected_filename_has_no_duplicate_year():
    from retag_comics import expected_filename
    e = ("Marvel", "Midnight Fantastic Four (2026)", 2026)
    assert expected_filename(e, "1", ".cbz") == "Midnight Fantastic Four #001 (2026).cbz"
    assert expected_filename(("Image", "Saga", 2012), "5", ".cbz") == "Saga #005 (2012).cbz"


def test_migration_renames_files_and_annuals(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(appmod, "COMICS_BASE_DIR", str(tmp_path))
    folder = tmp_path / "Marvel" / "Midnight Spider-Man (2026)"
    (folder / "Annuals").mkdir(parents=True)
    for rel in ("Midnight Spider-Man (2026) #001 (2026).cbz", "Annuals/Midnight Spider-Man (2026) Annual #001 (2026).cbz",
                "Midnight Spider-Man #002 (2026).cbz"):
        (folder / rel).write_text("x")
    db.add(Series(publisher="Marvel", series_name="Midnight Spider-Man (2026)", year=2026)); db.commit()

    appmod._migrate_series_folders()

    assert sorted(os.listdir(folder)) == ["Annuals", "Midnight Spider-Man #001 (2026).cbz", "Midnight Spider-Man #002 (2026).cbz"]
    assert os.listdir(folder / "Annuals") == ["Midnight Spider-Man Annual #001 (2026).cbz"]


def test_scraper_sees_old_and_new_file_names_as_present():
    from downloader.check_and_download_comics import _issue_file_exists
    files = {"Name (2026) #001 (2026).cbz", "Name #002 (2026).cbz"}
    assert _issue_file_exists(files, "name", "001") and _issue_file_exists(files, "name", "002")
    assert not _issue_file_exists(files, "name", "003")


# ── publisher folder alias ───────────────────────────────────────────────────
def test_publisher_alias_maps_dc_variants_to_dc(monkeypatch):
    monkeypatch.setattr(util, "PUBLISHER_ALIASES", "DC Comics=DC, DC Studios=DC")
    assert util.publisher_folder("DC Studios") == "DC" and util.publisher_folder("dc comics") == "DC"
    assert util.publisher_folder("Marvel") == "Marvel"


def test_series_path_and_migration_use_the_alias(db, tmp_path, monkeypatch):
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(appmod, "COMICS_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(util, "PUBLISHER_ALIASES", "DC Studios=DC")
    wrong = tmp_path / "DC Studios" / "Batman (2025)"
    wrong.mkdir(parents=True)
    (wrong / "Batman #001 (2025).cbz").write_text("x")
    s = Series(publisher="DC Studios", series_name="Batman", year=2025)
    db.add(s); db.commit()

    assert appmod._series_dir(s) == str(tmp_path / "DC" / "Batman (2025)")
    appmod._migrate_series_folders()
    assert (tmp_path / "DC" / "Batman (2025)" / "Batman #001 (2025).cbz").is_file() and not wrong.exists()
    assert os.path.basename(util.create_series_directory(("DC Studios", "Flash", 2025))) == "Flash (2025)"
    assert (tmp_path / "DC" / "Flash (2025)").is_dir()


def test_create_series_directory_moves_old_folder_first(tmp_path, monkeypatch):
    """The scraper can run before the startup migration: it must not create an empty folder beside the old one."""
    monkeypatch.setattr(util, "COMICS_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(util, "PUBLISHER_ALIASES", "DC Studios=DC")
    old = tmp_path / "DC Studios" / "Batman (2025)"
    old.mkdir(parents=True); (old / "Batman #001 (2025).cbz").write_text("x")
    got = util.create_series_directory(("DC Studios", "Batman", 2025))
    assert got == str(tmp_path / "DC" / "Batman (2025)") and os.listdir(got) == ["Batman #001 (2025).cbz"]
