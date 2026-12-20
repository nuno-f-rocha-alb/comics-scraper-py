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

## Key decisions already made
- `normalize_title()` lowercases before prefix stripping — fixes site title-case changes breaking matches
- `_resolve_url()` in `get_comic_download_url.py` skips HTTP check for `.cbz/.cbr` URLs (avoids timing out on large file downloads)
- Search cache (`/app/cache/search_cache.json`) stores `seen_urls` (ALL URLs encountered, not just filtered ones) so broad searches like "The Darkness" (97 pages) stop early on re-runs
- 2s delay + 30s backoff on 429 in `get_comic_download_url.py` to avoid rate limiting
- Metron is primary metadata source; ComicVine is automatic fallback — both return the same normalised dict
- **Cache-first Metron:** passive page-opens never block on Metron. `api_series_issues` reads the issue cache
  with `refresh_if_stale=False` (serves stale cache; only fetches when the cache is empty, `block=False`).
  A nightly APScheduler cron job (`metron_nightly`, default `0 3 * * *` via `METRON_NIGHTLY_CRON`) refreshes
  meta + full issue lists (with titles, blocking) for **all** series — finished ones too, so a surprise new
  issue is found — via `metron_refresh.run_refresh(force=True, skip_titles=False)`. Metron is otherwise only
  hit by explicit user actions (Add-Series search — API-first, cache only on error — "Fetch from Metron",
  manual/bulk refresh, reading-list search). Request handlers call Metron with `block=False`.
- **Metron client = mokkari** (`metadata/metron_client.py` is the ONLY module that imports it; env-only
  `METRON_API_TOKEN`, Bearer auth; `METRON_USER/PASS` are dead). Public functions (`series`, `series_search`,
  `issue`, `issues_page`, `series_issues`, `reading_list*`) return plain dicts in the raw Metron JSON shape
  (`model_dump(mode="json", by_alias=True)`), so DB caches/tests keep one format. Searches read page 1 only
  (`_page`); issue lists/reading-list items follow every page. Reading lists skip mokkari's models on purpose
  (Metron's `/items/` has no `series.id`, the model requires it). Pacing is our own `_Limiter`: `block=False`
  (handlers) raises `RateLimitedError`, never sleeps; `block=True` sleeps ≤300 s, longer (daily window)
  raises; background calls stop at 100 daily requests left. Missing token → `MetronUnavailable` (a
  `requests.ConnectionError`, so existing fallbacks work). mokkari is pinned (`_get`/`_get_results` are private).
- **Metron proxy:** env-only `METRON_PROXY_URL` (empty = direct) is applied in `_Session._build_http_session`
  (`trust_env=False`, so an env `HTTPS_PROXY` can't override it). For an IP blocked by metron.cloud.
- **ComicVine client = Simyan** (`metadata/comicvine_client.py` is the ONLY module that imports it; env-only
  `COMICVINE_API_KEY`). Every failure returns `None` + log (fallback must never break tagging). Simyan's own SQLite
  cache + 1 req/s · 200/h limiter live in `/app/cache/simyan` (`COMICVINE_CACHE_DIR`). The tuple's year is a *string*,
  Simyan's `start_year` an int — compare as strings. No proxy for ComicVine.
- **MetronInfo.xml** (`metadata/metroninfo_io.py`, called from `tag_cbz_file`) is written next to ComicInfo.xml,
  built with ElementTree and validated against the vendored official XSD v1.2 (`metadata/schemas/`). Best-effort:
  failure = log + ComicInfo only. No `darkseid` (pycountry conflict with comicapi 3.2.0). A manual metadata-editor save
  deletes it (stale). Old files get it only via `retag_comics.py --force`.
- **Opt-in Haiku name fallback** (`comic_search/llm_match.py`, env-only `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL`
  default `claude-haiku-5-5`): in `worker._search_for_issue`, only when the deterministic title match found
  nothing but posts with the right issue number exist, the model picks which (if any) is the same series.
  Candidates are year-filtered (`worker._year_plausible`), so a later volume's post ("What If…? X #1 (2026)" for X 2015) never reaches the model. Fail-closed (any error → "not found"), reply used only as an index into pre-filtered candidates. Unset key
  = off. Scheduled scraper matching is NOT covered. Search terms go through `util.fold_search_term`
  (getcomics returns 0 results for a curly apostrophe).
- **Monitoring is per type** (`web.models.monitored_sets`): regular and annual are independent; no
  MonitoredIssue rows of a type = monitor all of that type. Scraper, RSS poll, pause logic, reading lists and
  the SPA all use this one rule. Issue numbers always compare via `util.norm_issue_number` ('001'=='1',
  '1.5'≠'1'). Reading-list add never inserts rows into a monitor-all series.
- **Download staging** (§6): comics are downloaded + cbr→cbz + tagged + final-named in a hidden
  `comics/.downloads` folder (`STAGING_SUBDIR`, `util.staging_dir()`), then moved into the library via
  dot-temp + `os.replace` (`util.install_to_library()`) so Komga never indexes a partial/untagged file.
  `process_downloaded_comic()` returns the final path; chown happens after the move. Worker wipes staging
  orphans on start. **Ops:** Komga ignores dotfolders, but verify `comics/.downloads` is excluded from the
  Komga library; if not, exclude it in Komga's library settings.

- **Series folder/file names** = `util.series_folder_name(name, year)` / `series_file_name(name)`: sanitized name **without a trailing
  `(YYYY)`**, year added once (`Name (2026)/Name #001 (2026).cbz`). Publisher folder = `util.publisher_folder()` (`PUBLISHER_ALIASES`,
  default `DC Comics=DC,DC Studios=DC`; `Series.publisher` stays the Metron one). Old-style folders/files are renamed at startup
  (`_migrate_series_folders`) and by `create_series_directory`.

## Web interface
FastAPI JSON API (`/api/*` + `/health`, all in `web/app.py`) + the React SPA (served at `/`, see below).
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

## Reading lists (§7) ✅ Phase A
Search Metron reading lists, add one → creates/finds the series and monitors **only** the issues the list
needs (filtered by `issue_type`: Core/Tie-In/Prologue/Epilogue), exports a **CBL** for Komga import, and can
**push directly to Komga** via its API.
- Tables: `ReadingList` + `ReadingListItem` (`web/models.py`) — these are the **local backup**: CBL, status
  and monitoring read from here, so Metron is hit only on add / re-sync (search uses a short in-memory TTL).
- Modules: `metadata/metron_reading_lists.py` (Metron `/reading_list/` client + `parse_item`),
  `web/cbl.py` (CBL XML — Komga matches on Series+Number, so Series = Metron name = what the app tags),
  `web/komga_client.py` (best-effort name+number → bookId match, create/update read list).
- Routes in `web/app.py`: `/api/reading-lists/search|/metron/{id}/preview`, `POST /api/reading-lists`,
  `GET /api/reading-lists[/{id}]`, `/resync`, `DELETE`, `/cbl`, `POST /push-komga`, `GET /api/komga/status`.
- Frontend: `ReadingLists.tsx` (search + add sheet) + `ReadingListDetail.tsx`.
- **Komga config is env-only** (`config.py` → `KOMGA_URL`, `KOMGA_API_KEY`; in `docker-compose.yml`).
  Unset → push route returns 400 and the UI hides the button. CBL export needs no config.
- **Komga push matches series by name + year** (`komga_client._pick_series`): linked local series name+year (fallback Metron);
  title `(YYYY)` or release year ±1 must agree, else the item is *unmatched* (never another volume's book). CBL export can't.
- **Nightly Komga re-push** (`scheduler._wrapped_komga_nightly`, `KOMGA_NIGHTLY_CRON` default `30 3 * * *`)
  create-or-updates every reading list on Komga so issues added since are picked up; no-op when unconfigured.
  Shares `web/app.py:_push_reading_list_komga` with the manual push route.
- **Rate-limit resilient add:** the add route only stores items and links series non-blocking; on a Metron
  rate limit a background `rl-link` thread (blocking, resumable, per-series commit) finishes linking + monitoring.
  Also resumed on startup and nightly (`rl_link_nightly`, 03:15). Only list issues of the chosen types are monitored.
- **Phase B (deferred):** auto-suggest lists with ≥X% owned (needs a bounded background scan — Metron has no
  reverse "lists containing issue X" lookup). See `specs/reading-lists.md`.

## Backend tests (`tests/`) — run in a prod-faithful container
Backend deps (sqlalchemy/comicapi/…) aren't on the host, so tests run inside the same `python:3.12`
image as prod. `pytest` mocks every external boundary (DB → temp SQLite, comics → temp dir, worker
stubbed, Metron → `metron_get` / `patch_metron` fixtures), so no network/library state is needed.
```powershell
docker build -f Dockerfile.test -t comics-test .            # once; rebuild only when requirements.txt changes
docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q
```
`pytest.ini` sets `pythonpath = .` so `import web.*` resolves. The harness + Dockerfile.test are
`.dockerignore`d, so they never bloat the prod image (the test image bind-mounts the repo at run time).
This is the real gate for backend changes — it ends the "edit blind, deploy, pray" loop.
CI runs the same suite (`.github/workflows/docker-image.yml` `test` job) and only publishes `:latest` when
it passes.

## Frontend SPA (`frontend/`) — tooling gotchas
React SPA (Vite + React 19 + TS + Tailwind v4 + shadcn/ui), **the only UI** — served by FastAPI at `/`
in prod (root catch-all → index.html; `/api/*` + `/health` 404 as JSON). The legacy Jinja UI was retired
(MIGRATION-JOURNAL.md §15). See `MIGRATION-JOURNAL.md`.
- **Typecheck = `cd frontend && npm run build`** (runs `tsc -b` then Vite). Bare `tsc` misses the Vite step
  and the path-alias resolution — don't use it as the gate.
- **Backend deps are Docker-only on the host** (no sqlalchemy/comicapi locally), so `web/app.py` won't
  import and uvicorn won't run on the host. Verify the SPA against `frontend/mock_api.py` (stdlib,
  gitignored) via the `.claude/launch.json` "comics-frontend" preview (Vite 5173 → mock 8000). The backend
  itself (routes, the root StaticFiles mount) is tested via the Docker pytest harness above.
  Port 8000 busy? `API_PORT` moves both the mock and the Vite proxy (launch.json uses 8011).
- **CodeRabbit free CLI caps at 150 files** → review per unit with `--type uncommitted`, not the whole branch.
- **lucide-react missing icons** hit during the migration: no `SlashCircle` (use `Ban`), no `ArrowClockwise`
  (use `RotateCw`).
- **`preview_screenshot` times out on fast-poll pages** (a 2–3s `refetchInterval` never lets the network go
  idle) — verify those via DOM `eval` checks instead.
