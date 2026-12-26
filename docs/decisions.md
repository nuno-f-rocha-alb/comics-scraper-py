<!-- Facts moved verbatim from the old CLAUDE.md (L23-76). "Download staging (§6)" below was formerly "CLAUDE.md §6" (BACKEND-JOURNAL.md pointers now name this file). -->

# Decisions already made — search, metadata, monitoring, staging, naming

## Key decisions already made
- `normalize_title()` lowercases before prefix stripping — fixes site title-case changes breaking matches
- `_resolve_url()` in `get_comic_download_url.py` skips HTTP check for `.cbz/.cbr` URLs (avoids timing out on large file downloads)
- Search cache (`/app/cache/search_cache.json`) stores `seen_urls` (ALL URLs encountered, not just filtered ones) so broad searches like "The Darkness" (97 pages) stop early on re-runs
- **Collection posts are never an issue:** `util.is_collection_post()` (`#1 – 8`, `#1-10`, TPB(s), Omnibus) is skipped by the worker's
  title match (exact + LLM candidates); the scraper/RSS regexes (`#N (YYYY)` only) never accepted them. `util.unwrap_download` raises
  `NotASingleIssue` for a zip holding ≥2 comic archives (job fails, no retry, nothing installed) instead of renaming it `.cbz`.
- The scheduled search (`comic_search/search_comics._fetch_results`) retries a getcomics page that has neither posts nor
  "No Results Found" (429 / challenge / outage; 2 retries, 5/10 s, 30 s on 429), logs `HTTP <status>, <n> bytes` as a WARNING and keeps
  ≥1 s between requests across series — such a page used to read as "no results" ("No comics found for series" with the posts online)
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
- **Library rewrites are atomic** (`metadata/atomic_write.py`): ComicInfo, MetronInfo and cbr→cbz build the new file in a
  hidden `.rewrite-*` folder beside the comic, fsync it and `os.replace` it in, keeping mode and owner. Never point
  comicapi at a library file: its zip rebuild unlinks the original before moving its temp in (use `write_cix`). A hard
  kill can leave the folder behind; nothing sweeps it.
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
- **Download staging** (`specs/download-staging.md`): comics are downloaded + cbr→cbz + tagged + final-named in a hidden
  `comics/.downloads` folder (`STAGING_SUBDIR`, `util.staging_dir()`), then moved into the library via
  dot-temp + `os.replace` (`util.install_to_library()`) so Komga never indexes a partial/untagged file.
  `process_downloaded_comic()` returns the final path; chown happens after the move. Worker wipes staging
  orphans on start. **Ops:** Komga ignores dotfolders, but verify `comics/.downloads` is excluded from the
  Komga library; if not, exclude it in Komga's library settings.

- **Series folder/file names** = `util.series_folder_name(name, year)` / `series_file_name(name)`: sanitized name **without a trailing
  `(YYYY)`**, year added once (`Name (2026)/Name #001 (2026).cbz`). Publisher folder = `util.publisher_folder()` (`PUBLISHER_ALIASES`,
  default `DC Comics=DC,DC Studios=DC`; `Series.publisher` stays the Metron one). Old-style folders/files are renamed at startup
  (`_migrate_series_folders`) and by `create_series_directory`.

