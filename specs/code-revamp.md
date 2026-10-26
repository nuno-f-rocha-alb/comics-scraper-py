# code-revamp — whole-repo review + fixes (Opus 5.5 pass)

Branch `flow/code-revamp`; snapshot `backup/main-20261026-1005`. Each unit lands as its own gated commit
(`BACKEND-JOURNAL §12+`). Decisions from the interview are pinned below.

## Decisions (user, 2026-10-26)
- **Reading lists don't narrow monitor-all series.** MonitoredIssue rows are only added to a series that the
  add created, or that is already selective (has regular rows).
- **Monitoring is per type.** Regular and annual are independent: no rows of a type ⇒ monitor all of that
  type. Scraper, RSS poll, pause logic, reading-list status and the SPA all follow this one rule.
- **Delete the txt-era scripts** (`process_comics.py`, `migrate_series_list.py`,
  `comic_search/read_series_list.py`, `series_list.txt`, `SERIES_FILE_PATH`/`CURRENT_DATE`).
- Scope: all four units below.

## U1 — Backend correctness
1. **Series delete cascades.** `DELETE /api/series/{id}` and `bulk/delete` also delete that series'
   `MonitoredIssue` + `DownloadJob` rows (a reused SQLite rowid otherwise inherits stale monitoring and the
   RSS dedup skips its issues). verify: pytest — delete → no dependent rows.
2. **Pause recompute sees pending monitoring.** `db.flush()` before `_recompute_pause_state` in issue-monitor,
   monitor-all and bulk-monitor (session is autoflush=False). verify: pytest — ended series, monitor the
   only missing issue's sibling → state computed from the new rows.
3. **Per-type monitoring** via one helper `monitored_sets(db, series_id) -> (regular|None, annual|None)`
   used by `main._load_series`, `rss_monitor._issue_is_monitored`, `_has_all_monitored_files`,
   reading-list `_item_status`; SPA `isMonitored` uses the per-type set. verify: pytest.
4. **Reading-list add respects monitor-all** (decision above). verify: pytest.
5. **Decimal-safe matching:** worker `_search_for_issue` compares `norm_issue_number(found)` (a `#1.5` post
   must not satisfy a request for `#1`); scraper monitored check uses `norm_issue_number`;
   `api_issue_download` dedup compares normalized numbers. verify: pytest.
6. **Partial cbr→cbz never installs:** `process_downloaded_comic` raises when conversion keeps the `.cbr`
   (and removes the partial `.cbz`). verify: pytest.
7. **Scraper survives a series with no year** (`int(entry[2])` guard). verify: pytest.
8. **Scanner flag can't stick:** lazy import inside the try. verify: pytest.
9. **Metron add-series search is API-first**, cache only as fallback on RateLimited/error (cache-first hid
   any series not already cached). verify: pytest.
10. **`bulk/refresh` never blocks the request** on a Metron rate limit (`block=False`, stop + report).
11. **Metron series-detail memo expires** (6h) so the tagged issue count isn't months stale.

## U2 — CI / Docker / deps
1. GH Actions: a `test` job (build `Dockerfile.test`, run pytest) gates `build-and-push`.
2. Dockerfile: copy `requirements.txt` + pip install before `COPY . .`; drop noise RUNs + stale comment;
   clean apt lists.
3. requirements: drop unused `jinja2`, `python-multipart`; bump FastAPI so Starlette ≥ 0.49.1
   (FileResponse Range-header DoS). verify: pytest green on new pins.

## U3 — Frontend hygiene
1. `npm audit --omit=dev` clean (react-router, zod). 2. `npm run lint` 0 errors. 3. `npm run build` green.
4. Live: SPA renders against `frontend/mock_api.py`, no console errors.

## U4 — Cleanup + docs
Delete dead scripts (decision); dedupe issue-number normalisers (komga, suggest, app alias) onto
`util.norm_issue_number` and the year-strip regex onto `util.strip_year_suffix`; remove Jinja leftovers
(`_monitor_btn`, empty gaps, duplicate log-cleanup); `datetime.utcnow()` → naive-UTC helper; refresh
CLAUDE.md (nightly scope, routes table, templates section).

## Definition of done (the gate)
- `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` green (new tests per U1 item).
- `cd frontend && npm run build` + `npm run lint` (0 errors) + `npm audit --omit=dev` clean.
- `/code-review` (high for U1/U2) on each unit; Critical + relevant findings fixed.
- Live: SPA against mock API renders; backend routes via TestClient in pytest.
- Wiki: "Comics Scraper" book updated (monitoring rule, CI gate, removed scripts).
