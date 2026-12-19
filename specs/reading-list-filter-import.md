Context: graph read (GRAPH_REPORT 2026-10-26, god nodes Series/ReadingList*) · journal §16–§17 read · memory read · spec/review new · glossary none · wiki Projetos/Comics Scraper/{Visão geral e operação (id 67), Estado, pendentes e lições (id 68)} read

# spec: reading-list-filter-import

## Objective
(1) On the series page, filter series by reading list. (2) Manual **Import** of `.cbz/.cbr` the user found by hand
(issues getcomics didn't have): upload in the browser, auto-detect series + number, auto-fill metadata via
Metron, preview/edit, then on confirm create the series if missing and install the file tagged + renamed into
the library like a normal download.

## Decisions (interview 2026-12-19)
- **Upload:** browser upload of several files. **No `python-multipart`** (removed in §14, CVE history): each file
  is streamed raw with `PUT /api/import/upload?filename=…` (body = file bytes), one request per file.
- **Flow:** preview first, install only on confirm (two phases).
- **New series from import:** created **paused (`enabled=False`), no MonitoredIssue rows**. Existing series'
  monitoring is never touched.
- **Preview editability:** series (pick candidate / Metron search / create manually), issue number; shows Metron
  issue title + store date read-only. Full ComicInfo is written by the normal tagging pipeline; further edits via
  the existing metadata editor.
- **No Metron match:** manual Metron search (`/api/metron/results`) or manual create (publisher, name, year, no
  Metron id). Tagging falls back to ComicVine; if no metadata at all the file is installed untagged with a
  warning in the result.
- **Filter:** SPA-only (no new API) — `?list=<id>` search param; uses `GET /api/reading-lists` +
  `GET /api/reading-lists/{id}` (items carry `series_id`).

## Requirements

### R1 — Detection (`web/importer.py: detect_comic(filename, comicinfo) -> dict`) — pure, unit-tested
Returns `{series, number, year, publisher, source}`. Priority: ComicInfo.xml (`Series` + `Number` non-empty;
year from `Year`/`Volume`; publisher) → else filename: number via `retag_comics._issue_number`, series = stem up
to `#`/number token with `(YYYY)`, `(of N)`, `(Digital)`-style tags stripped, year from the first `(YYYY)`.
Missing ComicInfo year is filled from the filename. Unreadable ComicInfo (incl. `.cbr`) ⇒ filename path, no error.
verify: parametrised pytest on real-world names (`Absolute Batman #003 (2024) (Digital).cbz`,
`Secret Wars 004 (of 009) (2015).cbr`, `Batman #1.5.cbz`, ComicInfo-wins case).

### R2 — Upload + analysis — `PUT /api/import/upload?filename=<name>`
- Streams the body to `<staging>/import/<token>/<basename>` (token = uuid4 hex). Never trusts `filename`:
  `os.path.basename` + `sanitize_filename`; extension allowlist `.cbz/.cbr`; magic check (`PK` for cbz,
  `Rar!` for cbr, else 400); **max 1 GiB per file** (reject on `Content-Length` and while streaming, delete the
  partial); max 50 pending tokens. Errors 400/413/429 as JSON.
- Response: `{token, filename, detected, match, metadata, exists}`:
  - `match`: local Series by name+year (`_find_local_series`; year unknown → only if exactly one by name) ⇒
    `{series_id, ...}`; else Metron `/series/?name=` (`block=False`) ⇒ `candidates[]` (id, name, year_began,
    publisher); auto-pick when exactly one candidate matches the year. `RateLimitedError` ⇒ `candidates: []`,
    `rate_limited: true` (UI offers manual search). Never raises on Metron failure.
  - `metadata`: `{title, store_date}` for the resolved series+number via Metron (`block=False`), else null.
  - `exists`: filename the library already holds for that series+number (`norm_issue_number` comparison via
    `_local_issue_numbers`), else null.
- `POST /api/import/{token}/resolve` body `{series_id | metron_series_id, number}` → recomputed
  `{series, metadata, exists}` after the user changes the series/number in the preview.
- `DELETE /api/import/{token}` removes the staged file. Tokens validated `^[0-9a-f]{32}$` (no traversal).

### R3 — Commit — `POST /api/import/commit`
Body: `{items:[{token, number, series_id? , metron_series_id? , new_series?:{publisher, series_name, year}, overwrite?:bool}]}`.
- Existing series ⇒ use as is. `metron_series_id` ⇒ `_create_or_get_series_from_metron`; `new_series` ⇒ manual
  `Series`. Created series: `enabled=False`, no monitoring. IntegrityError (publisher+name+year exists) ⇒ reuse.
- If `exists` and not `overwrite` ⇒ item result `skipped: already in library`.
- Runs in a daemon thread (`web/importer.py`, one batch at a time, in-memory status like `scanner.py`): per item
  rename staged file to `expected_filename(entry, number, ext)` → `process_downloaded_comic` (cbr→cbz + tag; may
  block on Metron — fine, background) → `install_to_library(staged, create_series_directory(entry))`; staged
  artifacts removed on failure. Response `{started:true}`; `GET /api/import/status` →
  `{running, items:[{token, status: queued|processing|done|skipped|error, final?, detail?}]}`.
- After install, unlinked `ReadingListItem`s whose `series_name`/`series_year` match the series (local match
  only, no Metron) get `series_id` set (so the list shows them owned). Monitoring untouched.
- Startup (`worker` staging wipe already clears `.downloads`) must also leave no `import/` orphans.

### R4 — Reading-list filter (SPA)
`SeriesList` gets a "Reading list" Select (All + each list). Selected ⇒ `?list=<id>`, grid shows only series
whose id appears in that list's items; header note "N issues of this list have no series yet" when the detail
reports `unlinked > 0` or untracked items. Clearing returns to all. Works together with the existing search and
filters; state survives reload via the URL.

### R5 — Import page (SPA) `/import` (+ nav entry)
Drop zone / file picker (multiple), per-file upload progress, then a table: filename · detected series+number ·
series chooser (matched local / Metron candidates / "Search Metron…" / "Create manually") · number input ·
title+date · "already in library" badge (needs "overwrite" tick) · remove. "Import N files" confirms; then polls
`/api/import/status` and shows per-file result. `?list=<id>` shows a read-only "Missing from this list" panel
(items with status `missing`/`untracked` from the list detail).
`ReadingListDetail` gets an "Import missing issues" button → `/import?list=<id>`.
UI built with shadcn/Magic UI components already in the repo; a11y (labels, focus-visible, ≥44px targets).

## Edge cases
Duplicate uploads of the same file ⇒ two tokens, second flagged `exists` after the first installs; non-numeric
issue ⇒ number field blank + blocks confirm; decimal `1.5` ⇒ `001.5` naming; `.cbr` conversion incomplete ⇒ item
error, nothing installed; restart mid-batch ⇒ staged files orphaned and wiped (items lost, user re-uploads);
Metron rate-limited during preview ⇒ manual path still works.

## Docs
Wiki "Visão geral e operação" (new Import section, filter) + "Estado, pendentes e lições" (remove the pending);
journal §18; CLAUDE.md "Web interface" import paragraph.

## Definition of done (gate)
1. `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` green, with new tests: `detect_comic`
   params; upload rejects bad ext/magic/oversize/traversal; upload→resolve→commit installs a tagged, renamed
   file and creates a paused series without monitoring (Metron mocked); existing-series commit leaves
   `MonitoredIssue` untouched; `exists` skip + overwrite; reading-list item linked after import.
2. `cd frontend && npm run build` and `npm run lint` clean.
3. `/code-review` (high) clean of Critical; `/security-review` (file upload = file I/O) with a `Security:` line.
4. Live verify: backend through TestClient run above; SPA against `frontend/mock_api.py` (add import + list
   mock endpoints): filter narrows the grid via `?list=`, `/import` page renders the preview table and result,
   checked by DOM `eval`.
5. Wiki pushed, journal §18 written.

## Corrections after advisor review (Advisor 1/3, applied)
Advisor 1/3 · (a) design+security before first build · 12 corrections · applied except: none rejected.
- Staged file saved as `<token>/source<ext>` — client filename is display-only (no traversal); ext decided by
  **magic** (`PK`→.cbz, `Rar!`→.cbr; a mislabeled `.cbr` that is a zip is handled as cbz).
- `worker.start()` wipe must `rmtree` directories (it only `os.remove`d files → `import/` orphans stayed).
- Re-check `exists` per item inside the batch thread right before install; `overwrite` removes the existing
  same-number file(s) (even if named differently) so no duplicate copies remain.
- `.cbr` pre-check before conversion: total unpacked ≤ 2 GiB and ≤ 20 000 entries, else item error.
- ComicInfo read from the cbz zip only if ≤ 1 MiB, any error → filename path (no comicapi on upload).
- Stale tokens (> 24 h) purged on each upload; 507 when free disk < declared size + 256 MiB; size cap also
  enforced while streaming (no/lying Content-Length); partial file removed on any failure/disconnect.
- Token registry under a lock; commit while a batch runs → 409; delete/resolve of a queued/processing token → 409.
- New series created paused only if it did not exist before the call; existing series keep their state.
- Local match: year given ⇒ exact (name, year) else the sole same-name series; year unknown ⇒ only if exactly one.
- Commit validates number (non-negative finite Decimal, normalised) and `new_series.year` required → 400 per item.
- Out of scope / accepted: annuals (`Batman Annual #1` → series "Batman Annual"), batch status lost on restart,
  no auth on `/api/*` (app-wide; noted in the `Security:` line).
