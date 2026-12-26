# atomic-comic-write — a failed rewrite never damages a library comic

## Objective
comicapi 3.2.0 `ZipArchiver.rebuild()` writes a random `tmpXXXXXXXX` beside the comic, **unlinks the original**, then moves the temp
into place; `write_file` then appends in place. A crash or NFS error loses or corrupts the comic and leaves orphans (one 94 MB orphan
found in the library). MetronInfo's append and `convert_cbr_to_cbz` also write straight into the library file.

## Requirements
1. Every rewrite (ComicInfo via comicapi, MetronInfo add/replace/remove, cbr→cbz) builds the new file in a hidden folder beside the
   target and `os.replace`s it in; on any failure the original is byte-identical and nothing else is left.
2. The new file is fsynced, and keeps the original's mode and owner.
3. Archive content (ComicInfo.xml, entries) is what comicapi wrote before.
4. No new dependencies.

## Out of scope
Cleanup after a hard kill (the hidden `.rewrite-*` folder stays); `install_to_library`'s hidden dot-temp; the existing orphan on the
server (report only).

## Definition of done (gate)
Docker `pytest -q` green incl. `tests/test_atomic_write.py`; `/code-review` clean.
