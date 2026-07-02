# partial-series-install

Two related robustness fixes in the download/tagging pipeline. Independent — build/gate each as its
own commit — but shipped together in one flow run.

---

## Part A — install already-downloaded issues when a later one fails

### Problem
`downloader/check_and_download_comics.py` downloads every new issue into a `downloaded` list in the
main loop, then tags + `install_to_library()` them in a **batch block that runs only after the loop
completes** (~line 220). When one issue's `get_comic_download_url()` / `download_file()` raises (a CF
403 at `raise_for_status()`, a network blip, etc.), the exception propagates out of the loop, past the
batch block, up to `main.py:run_scraper`'s per-series `except`. Result: every issue already downloaded
into `comics/.downloads` for that series is **orphaned** — never tagged, never moved to the library.

Observed: House of Slaughter #1–13 downloaded to staging, #14 hit a Cloudflare 403, and #1–13 were left
untagged in `.downloads` instead of being installed.

### Requirements
- **A1** — A per-issue download failure inside the loop must NOT abort the batch install. Wrap the
  per-issue download attempt (annual + regular branches that call `get_comic_download_url` /
  `download_file` / append to `downloaded`) so an exception is caught per issue; the loop then reaches
  the existing batch tag+install block, which installs whatever was successfully downloaded.
- **A2** — A Cloudflare 403 is mirror/series-wide, so on a 403 **stop attempting further issues for this
  series** (`break`) but still fall through to the batch install. Log one WARNING naming Cloudflare, the
  issue it stopped at, and that already-downloaded issues are being installed and the rest retried next
  run. Detect 403 duck-typed: `getattr(getattr(exc, "response", None), "status_code", None) == 403`
  (don't import `main` — circular). Record a failed `DownloadJob` for the blocked issue.
- **A3** — A non-403 single-issue failure → `continue` (try remaining issues), log a WARNING, record a
  failed `DownloadJob`. One bad link shouldn't skip the rest of the series.
- **A4** — Don't regress `main.py`'s §8 CF-403 WARNING handler (fallback for other 403 sources like
  `search_comics`). Don't touch the cf_solver / FlareSolverr work.

---

## Part B — convert .cbr → .cbz at the naming/tag step so metadata writes succeed

### Problem
comicapi can *read* RAR but can only *write* ComicInfo.xml into a RAR via the proprietary `rar` binary,
which isn't (and shouldn't be) in the image. So tagging or saving metadata to a `.cbr` in the library
fails with `Error saving CIX! ... [Errno 2] No such file or directory: 'rar'`. The staging download path
already converts (`process_downloaded_comic` → `convert_cbr_to_cbz`) and `process_comics.py` converts
before tagging — but three library-facing paths keep the `.cbr` and then fail to write:
- `web/app.py:api_rename_apply` (~1695) — `os.rename(src, dst)` preserves the `.cbr` extension.
- `retag_comics.py:retag_directory` (~85, used by the library scanner) — tags `.cbr` files directly.
- `web/app.py:api_issue_metadata_save` (~1597) — `write_comicinfo` on a `.cbr` from `_find_issue_file`.

Observed: `Book of Cutter #001 (2025).cbr` in the library — scanner "Failed to tag …" and the Metron
metadata save "Failed to write ComicInfo.xml …", both `[Errno 2] … 'rar'`.

### Requirements
- **B1** — Add a shared helper `util.ensure_cbz(path) -> str`: if `path` ends `.cbr`, convert via the
  existing `convert_cbr_to_cbz` (which writes the `.cbz` and removes the source on clean conversion) and
  return the new `.cbz` path; otherwise return `path` unchanged. If conversion fails/partial (source
  kept), return the original path unchanged (don't pretend success — the caller then logs the same tag
  error, no worse than today).
- **B2** — `api_rename_apply`: when the source is `.cbr`, produce a `.cbz` in the library instead of a
  renamed `.cbr` — i.e. convert then land the final name with a `.cbz` extension. Keep the existing
  path-traversal (`commonpath`) guard and the `dst` existence check; the final dest is the `.cbz` name.
- **B3** — `retag_directory`: `ensure_cbz` the file before `tag_cbz_file`, mirroring what
  `process_comics.py` already does (convert `.cbr` first, tag the `.cbz`).
- **B4** — `api_issue_metadata_save`: `ensure_cbz` the file from `_find_issue_file` before
  `write_comicinfo`, so a pre-existing library `.cbr` is converted then written (handles files that
  predate B2/B3). Return the final path/filename so the response and any DB row reflect the `.cbz`.
- **B5** — Net effect: the library trends to all-`.cbz`; no path attempts to write CIX into a `.cbr`.
  Ownership/`os.chown` of any newly-created `.cbz` matches the surrounding code (PUID/PGID) where those
  paths already chown.

---

## Definition of done (objective gate — applies to both parts)
1. `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` — full suite green + new tests.
2. Part A test: drive `check_and_download_comics` with a fake download that succeeds for the first N
   issues then raises a 403 on N+1; assert the N already-downloaded issues were tag+installed (mock
   `install_to_library` / `process_downloaded_comic`), the loop stopped (no attempt on N+2), and a
   Cloudflare WARNING was logged. Second case: a non-403 failure on one issue → remaining issues still
   attempted + installed.
3. Part B tests: `ensure_cbz` converts a `.cbr` (rarfile mocked, like `test_convert_cbr.py`) and is a
   no-op on `.cbz`; `retag_directory` and `api_issue_metadata_save` write to a `.cbz` (not `.cbr`) when
   handed a `.cbr`; `api_rename_apply` lands a `.cbz` when the source is `.cbr`.
4. CodeRabbit `-t uncommitted` clean on the diff (no new Critical/Major).

## Out of scope
- The cf_solver / FlareSolverr CF-bypass work (separate branch `flow/cf-challenge-solver`).
- Installing the `rar` binary (proprietary; conversion to `.cbz` is the correct fix, not enabling RAR writes).
- Cleaning up staging orphans left by past crashes (self-heal: next run re-downloads; worker wipes staging
  on start). Note as a possible follow-up.
