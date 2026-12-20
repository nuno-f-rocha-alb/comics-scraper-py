<!-- Facts moved verbatim from the old CLAUDE.md (L1-22, L77-97). One home per fact; entry point: ../AGENTS.md -->

# Comics Scraper — Claude Context

Dockerized Python scraper that downloads comics from getcomics.org, tags them with Metron metadata (ComicVine as fallback), and saves to `/app/comics`.

## How it runs
Single Docker container. `entrypoint.py` starts uvicorn (port 8000) + APScheduler.
APScheduler runs `main.py:run_scraper()` every `SCHEDULE_INTERVAL_HOURS` hours (default 24), immediately on startup.
`docker-compose.yml` mounts:
- `/newStellarvault/Comics` → `/app/comics`
- `./logs` → `/app/logs`
- `./cache` → `/app/cache` (search_cache.json + comics.db live here)

## Series storage
SQLite DB at `/app/cache/comics.db`, managed by SQLAlchemy (`web/models.py`).

### Series tuple shape (used internally by scraper)
`(publisher, series_name, year, cv_id, annual_cv_id, metron_series_id, getcomics_search_name, issue_min, total_issues)`
- `[6] getcomics_search_name` overrides `[1] series_name` as the getcomics.org search term and cache key
- getcomics posts of another volume's year never match: the worker's search and the RSS matcher apply `util.year_plausible`
  (start-1 … start+1+n//10); the scraper drops posts older than the series year and takes the earliest year per issue.
- A trailing `(YYYY)` on `series_name` is stripped (`util.strip_year_suffix`) before searching/matching

## Web interface
FastAPI JSON API (`/api/*` + `/health`, all in `web/app.py`) + the React SPA (served at `/`, see [testing-and-tooling](testing-and-tooling.md)).
Schema changes go through `migrate_columns()` in `database.py` (ALTER TABLE — safe for existing DBs).
Deleting a series also deletes its MonitoredIssue/DownloadJob rows (`_delete_series`; SQLite reuses rowids).

**Download all missing** (series page): `POST /api/series/{id}/download-missing` queues every *Missing* regular issue from the
cached list (no Metron call; ignores monitoring/`issue_min`/pause; annuals excluded). Shares `_enqueue_issue_download` with the
single-issue route.

### Issue status logic (detail page)
Local files scanned from `/app/comics/{publisher}/{series_name} ({year})/` for `.cbz`/`.cbr`.
Issue numbers extracted via regex `#(\d+(?:\.\d+)?)`, normalised with `norm_issue_number`.
Status: **Downloaded** (local match) → **Upcoming** (future date) → **Missing** (past date) → **TBA** (no date).

## Manual import (§18)
`web/importer.py` + `/import` page: upload `.cbz/.cbr` (streamed `PUT`, no multipart dep) → detect series/number
(ComicInfo, else filename) → match local/Metron → preview → commit installs via the normal staging pipeline.
Each row's series can also be picked from the whole library ("Pick from library…", `GET /api/series`) when the filename didn't match.
Series created by an import are **paused, unmonitored**; existing series are never re-monitored. Staging lives in
`.downloads/import/<token>/` (client filename never used on disk). `create_series_directory` refuses folders that
leave the library. Series list filters by reading list via `?list=<id>` (SPA-only).
