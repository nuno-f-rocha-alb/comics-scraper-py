"""One-off: fix library .cbz files that wrap a single .cbr/.cbz (getcomics .zip wrongly
renamed .cbz before the unwrap fix). Usage (inside the container):
    python repair_nested_cbz.py [--dry-run]"""
import argparse
import logging
import os
import zipfile

from config import COMICS_BASE_DIR
from util import repair_nested_cbz, _nested_archive_name

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    dry = ap.parse_args().dry_run
    root = os.environ.get("COMICS_BASE_DIR", COMICS_BASE_DIR)
    bad = fixed = 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            if not f.lower().endswith(".cbz"):
                continue
            p = os.path.join(d, f)
            try:
                with zipfile.ZipFile(p) as zf:
                    nested = _nested_archive_name(zf) is not None
            except zipfile.BadZipFile:
                logging.warning("bad zip: %s", p)
                continue
            if not nested:
                continue
            bad += 1
            if dry:
                logging.info("would repair: %s", p)
                continue
            try:
                fixed += repair_nested_cbz(p)
                logging.info("repaired: %s", p)
            except Exception as exc:
                logging.error("FAILED %s: %s", p, exc)
    logging.info("%d nested, %d repaired%s", bad, fixed, " (dry run)" if dry else "")


if __name__ == "__main__":
    main()
