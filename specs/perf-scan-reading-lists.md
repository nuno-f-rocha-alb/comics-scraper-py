# Speed up the library scan and the reading-list pages, same output

Step 0 (measured on the production server, read-only, code = `main`): library scan "tag missing only" 10–20 s for
952 files (per-file check median 10 ms warm, 15 ms first pass); `GET /api/reading-lists` and
`/api/reading-lists/{id}` ~376 ms median. Series grid 89 ms: no dominant cost, out of scope.
Approval: the user asked for results by next morning and was asleep; nothing is committed until they say so.

## Causes
1. Scan (`retag_comics.has_metadata`, one call per file, serial): comicapi opens the zip several times and
   natural-sorts every page name only to count pages (unneeded), one file at a time while waiting on NFS (serial).
2. Reading lists (`web/app.py`): per item, not per series, a series lookup, a folder listing and a monitored query
   (repeated); the detail route computes every status twice.

## "Same result" (old code = `main`)
1. `has_metadata(path)` returns the same bool, or raises the same exception type, for every real library file and for:
   no ComicInfo, ComicInfo without/with empty `<Series>`, no image pages, only `._x.jpg` pages, `comicinfo.xml`
   (wrong case), nested path, malformed XML, not a zip, truncated zip, unreadable ComicInfo entry.
2. A scan makes the same metadata lookups in the same order, and reports the same (tagged, skipped) counts and errors;
   an exception on file k still stops that folder after the files before k were processed.
   Tagging and metadata calls stay serial.
3. The JSON of `GET /api/reading-lists` and of `/api/reading-lists/{id}` is identical (values and array order).
4. No new dependency; no change to what is written to disk or to the DB.

verify: `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` (equivalence tests included), plus the
old-vs-new comparison on the replica of the real library and on the real server (read-only).

## Done
Gate above green, outputs identical on real data, before/after times re-measured one at a time on an idle machine.
