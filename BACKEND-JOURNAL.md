# Backend Journal — comics-scraper-py

Incremental backend modernization after the SPA migration. Goal order (each
shippable on its own): **testability → bug fixes → Metron overhaul → RSS-feed
monitoring**. Hard constraint for the RSS phase: search-based download of
back-catalog / old issues (issues not currently in the feed) must keep working —
RSS is additive monitoring, not a replacement for "go fetch issue #N".

Not a rewrite. The existing code carries hard-won edge-case knowledge (decimal
issue regex, title normalization, Metron rate-limit backoff, ComicVine fallback,
path-traversal guards). We modernize in place, gated by the test harness below.

## §1 — Testability (the foundation)

The whole SPA migration ran "edit blind → deploy → pray": backend deps
(sqlalchemy/comicapi) aren't installed on the host, so `web/app.py` couldn't even
import locally. Verification was `ast.parse` + `pyflakes` + stdlib replicas. That
ends here.

**Harness:** Docker is available on the host (29.5.2). Tests run inside the same
`python:3.12` base as prod (`Dockerfile.test`, deps baked into a cached layer;
the repo is bind-mounted at run time so code/test edits need no rebuild). Every
external boundary is faked in `tests/conftest.py`:
- DB → throwaway SQLite under a temp dir (`DB_PATH` env, set before any `web.*` import)
- comics library → temp dir (`COMICS_BASE_DIR`)
- download worker → stubbed (lifespan doesn't spawn threads)
- Metron → `metron_get` fixture monkeypatches `metadata.metron_client.get` (no network)

`pytest.ini` sets `pythonpath = .`. The harness is `.dockerignore`d so it never
ships in the prod image.

Run:
```
docker build -f Dockerfile.test -t comics-test .
docker run --rm -v "$PWD":/app -w /app comics-test pytest -q
```

**First suite (13 tests, all green in the container):**
- `test_smoke` — app imports, `/health`, empty overview, unmatched `/api/*` → 404 (the catch-all guard).
- `test_overview` — the full status classifier via `GET /api/series/overview`: continuing-complete,
  ended-complete, missing-monitored, missing-unmonitored, future-only-gap (not "behind"), active-download
  wins, and footer stats. This is the DB + slow-filesystem logic that was previously untestable.
- `test_scan` — `_scan_series_dir` (the perf fix): one listdir yields count + issue-number set, asserted
  equal to the old two-helper path; decimals/non-cbz handled; missing folder → `(0, set())`.

**Bonus:** the harness was bundled on the same branch as the `perf(series): single filesystem scan`
fix (`a13a8f5`) and the overview/scan tests validate it directly.

**Backlog surfaced by CodeRabbit while standing this up (deferred to §2 bugs, now fixable test-first):**
- `web/app.py _find_issue_file` — `str(int(float(issue_num)))` collapses `1.5 → 1` for both target and
  filename match → decimal issues collide in file lookup (delete/metadata/download). Same class as the
  §1 (migration) critical, in the lookup path.
- `downloader/download_file.py` — streaming response never explicitly closed (socket leak); suffix/extension
  handling. In the manual-download path.
- `util.py convert_cbr_to_cbz` — still deletes the source CBR on partial conversion.
- `downloader/test_issue_format.py` — a `__main__` assert script that re-implements the format logic;
  fold into the pytest suite against the *shipped* function.
- Repo hygiene: `.idea/` (esp. `workspace.xml`) is tracked, `.vscode/launch.json` has a machine path,
  `frontend/.vite/` is loose — gitignore + untrack.
- Two CodeRabbit "critical" duplicate-export claims on `frontend/src/lib/api.ts` were **false positives**
  (no duplicates; `npm run build` clean) — same stale-knowledge pattern seen in the migration.

## §2 — Bug fixes (test-first; staged on `fix/backend-bugs`, NOT deployed)

Done overnight, each gated by the Docker suite (17 green):
- **`download_file.py` socket leak** — the streaming `requests.get` was never closed on early exit
  (cancel/IOError). Wrapped in `with ... as response:` so the connection is released on every path.
  Tests (`test_download_file.py`, network mocked): response closed on success AND on mid-download cancel;
  `.part` scratch cleaned.
- **`util.py convert_cbr_to_cbz` partial-conversion data loss** — it deleted the source CBR whenever
  `written > 0`, so a partial conversion (some entries failed) lost the failed pages. Now deletes only on
  `written > 0 and failed == 0`. Tests (`test_convert_cbr.py`, rarfile mocked): clean → source removed,
  partial → source kept.
- **Repo hygiene** — untracked `.idea/` (already in `.gitignore`; files predated the rule); gitignored
  `frontend/.vite/`. Left `.vscode/launch.json` (possibly an intentional shared config — but it has a
  machine-specific path, see backlog).

**Deliberately NOT done unattended (need design or a wider, caller-touching change — for an awake session):**
- **`_find_issue_file` decimal collision** — the whole matching layer (`_extract_nums`, monitor-all,
  status) normalizes issue numbers with lossy `str(int(float(n)))` (`1.5 → 1`). Fixing one function would
  make decimal handling *more* inconsistent. Decision needed: does the app support decimal issues in
  matching at all? If yes, it's a coordinated change across the matching layer + a migration of stored keys.
- **`util.py` return contract** — still returns `cbz_path` even on partial/failed conversion, so callers
  treat a partial CBZ as success. Fixing means returning `None`/raising + updating every caller.
- CodeRabbit backlog (pre-existing, unverified — triage when awake): Metron lookup persists *failed*
  fetches into cache (`web/app.py` ~436); delete handlers don't refresh cached state (~1489);
  `_cleanup_old_logs` active-log path comparison (~1836); `retag_comics._issue_number` decimal normalize;
  `search_comics` year comparison; a few SPA hydration-guard nits (MetadataSheet/SeriesNotes/SeriesAdd);
  `.vscode/launch.json` machine path; stale `decisions.md`/`specs/series-list.md`.

## §3 — Metron: don't cache failed fetches (test-first; `fix/metron-cache`)

**Bug (CodeRabbit ~436):** `_ensure_cover_cached` wrapped the Metron fetch in `try/except: pass`, then
*unconditionally* wrote `image_url=""` — the "tried, genuinely nothing" sentinel. So a transient failure
(network blip / rate limit / timeout) permanently poisoned the cache: the short-circuit at the top
(`cached.image_url is not None`) meant the cover would never be retried.

**Fix:** track `ok` (primary `/series/{id}/` fetch succeeded). On failure → `return None` without writing,
so it stays retryable. The cover-fallback issue call is now best-effort (its own try/except) so a fallback
failure doesn't discard the series fields we already got. `image_url=""` is still cached on a *successful*
fetch that genuinely has no image (so we don't refetch every page load). Tests (`test_metron_cache.py`,
Metron mocked): failed fetch → not cached / retryable; success → cached; success-but-no-image → `""` sentinel.

**Audited the sibling fetchers — both clean, no fix needed:**
- `_refresh_series_meta_from_metron` returns `False` on exception, persists nothing.
- `_get_or_fetch_metron_issues` / `_fetch_metron_issues` — failures *raise* (never return `[]`), so the
  stale-issue removal only fires on a genuinely empty series, not a transient failure.

20 tests green in the Docker harness.

**Still open for the heavier Metron work (recommend a fresh session — structural, not bugs):** the
"refresh all" path paginates every series synchronously (slow, blocks the request); fixed 2s inter-call
delays; cold-cache first-load latency. Candidates: background/async refresh, batching, smarter TTL.

## §4 — Metron overhaul: async refresh + unified path + smarter TTL (`flow/metron-async-refresh`)

The two web "refresh from Metron" buttons ran **synchronously on the request thread**; a Metron burst
limit (`metron_client.get(block=True)`) could `time.sleep` 60s+, holding the HTTP request open for
minutes. `/api/metron/cache/refresh` additionally paginated the **entire Metron series catalog**
(thousands of series) every click — pure pre-warm, since `_metron_search_json` already falls back to a
live `/series/?name=` API call. Built via `/flow` (spec → build → objective gate); spec in
`specs/metron-async-refresh.md`, gate record in `reviews/metron-async-refresh.md`.

**Shipped:**
- **`web/metron_refresh.py`** — background daemon module mirroring `web/scanner.py` (`get_status()` +
  `run_refresh(force)`, already-running guard, polled status). Refresh now runs off the request thread;
  `block=True` calls may sleep on a rate limit harmlessly. Per-series `commit`/`rollback` so one failure
  can't discard earlier series; lazy `web.app` import inside the guarded `try` (no import cycle, and an
  import failure still clears `_running`).
- **`_refresh_one_series(s, db, *, force)`** in `web/app.py` — single per-series path replacing the
  duplicated logic in the old `sync_covers`, `metron_cache_refresh` tail, and `main._refresh_metron_caches`:
  cv_id→metron_id discovery → **TTL-gated** detail refresh → first-issue cover fallback → issue-list
  cache → pause recompute. `RateLimitedError` propagates so the worker stops instead of hammering.
- **Smarter TTL** (`Series.metron_refreshed_at`, +`migrate_columns()` ALTER): the slow-changing **detail**
  call (cover/status/total_issues) is skipped when refreshed within 7 days and not forced. Manual button →
  `force=True` (always). Scheduler → `force=False` (TTL cuts redundant detail calls). **Crucially the
  issue-list refresh ALWAYS runs (`force=True`) and pause is ALWAYS recomputed**, even on the TTL-skip
  path — preserving the §`_refresh_metron_caches` guarantee that new Metron issues stay visible to the
  scraper, and that completed series still auto-pause.
- **Full-catalog pre-warm dropped** — `/api/metron/cache/refresh` + `/api/sync-covers` removed; search
  relies on its existing live-API fallback. New endpoints: `POST /api/metron/refresh` (kick) +
  `GET /api/metron/refresh/status` (poll). SPA: two header buttons → one "Refresh from Metron" + spinner/
  progress (polls `running ? 2000 : false`, same pattern as the Library page).

**Gate:** Docker pytest 32 green (was 20; +12 in `tests/test_metron_refresh.py` — force/TTL-skip/stale/
cv-id/noop/rate-limit-propagation, run-guard, endpoint wiring, removed-route 404/405). `npm run build`
clean. CodeRabbit clean on changed files (5 majors fixed: RateLimitedError swallow, TTL-skip missing
pause recompute, scheduler hiding new issues, dirty-session rollback, `_running` stuck on import failure;
deferred findings were all in untouched pre-existing files — `retag_comics`/`config.py`/`utils.ts`/
`Downloads.tsx`/`test_issue_format.py`).

**Net −19 lines** despite the new module (two synchronous endpoints deleted).

**Root causes worth remembering:** (1) "smarter TTL" almost regressed new-issue visibility — the detail
call and the issue-list call have *different* freshness needs; only the detail call is TTL-safe. (2) A
single ORM session shared across a loop must commit/rollback per item, not once at the end, or a late
failure loses everything. (3) Broad `except Exception` in a helper on a rate-limit-sensitive path
silently defeats the `block=False`/`RateLimitedError` stop signal.

## §5 — RSS feed-driven monitoring (`flow/rss-monitoring`)

Sonarr-style monitoring: a scheduled RSS poll auto-enqueues downloads for new issues of monitored series
(the **main** path). The per-series getcomics **search** scraper stays scheduled as the **back-catalog
net** (user decision — both run in parallel, same download queue, no double-download). Built via `/flow`;
spec `specs/rss-monitoring.md`, gate `reviews/rss-monitoring.md`.

Much of the plumbing already existed (`comic_search/rss_feed.py`, `_match_feed_entries`, `/api/releases`,
`Releases.tsx` with manual Download). This unit added the **automation**:
- **`comic_search/rss_monitor.py:poll_feed_and_enqueue()`** — reuses `_match_feed_entries`, auto-enqueues
  `source="rss"` jobs carrying the feed post URL. **Dedup needs no new table:** skip if a local file
  exists OR any `DownloadJob` already covers (series, issue) in any status — so a *failed* download is not
  retried every poll (no retry-storm). Re-evaluating ~10 in-memory feed entries per tick is free.
- **Auto-download safety gate** — respects `enabled`/auto-pause, selective `MonitoredIssue` sets, and
  `issue_min` (normalized comparisons), so auto-download honours the same rules as the scraper.
- **`web/worker.py`** — `_download_issue(..., post_url=)`: when a job has a URL (RSS / Releases), download
  it **directly** instead of re-searching getcomics; the search path is extracted to `_search_for_issue`.
- **`web/scheduler.py`** — second APScheduler job `rss_poll` every `RSS_POLL_MINUTES` (default 30,
  parse-guarded), independent of the `scraper` job; `rss_next_run_at` in status.
- **`DownloadJob.url`** column + migration; the manual Releases "Download" now passes the feed URL too
  (was re-searching despite already knowing the URL).

**Security:** the worker fetches `job.url` server-side, so the download endpoint **allowlists
getcomics.org** (SSRF guard, `util.is_getcomics_url`); the poll also drops non-getcomics feed URLs.

**Gate:** 41 pytest (was 32; +9), `npm run build` clean, CodeRabbit 14→1. Fixed the critical SSRF I
introduced + worker decimal-filename parity + scheduler env-parse guard + normalized dedup. The lone
remaining finding is the **§2 cross-layer decimal-normalization backlog** (`str(int(float(n)))` truncates
`#1.5`→`1` across matching/overview/RSS) — deferred: it needs a coordinated change + stored-key migration,
not a piecemeal RSS edit.

**Backlog surfaced by CodeRabbit (pre-existing, untouched — for a future unit):** `api_rename_apply` isn't
scoped to the series_id's folder (contained within `COMICS_BASE_DIR`, so not arbitrary FS — but should be
series-scoped); `_find_issue_file`/`_extract_nums` decimal truncation (the §2 item); `web/scanner.py` lazy
import outside its try/finally (same class fixed in `metron_refresh` in §4); SeriesAdd/Edit leave stale
verify results on a failed retry; stale `specs/series-list.md`.

**Next:** download-staging (spec'd in `specs/download-staging.md` — stage downloads in
`COMICS_BASE_DIR/.downloads`, tag+convert+rename there, atomic-move the finished `.cbz` to the Komga
library) and the decimal-normalization backlog unit.

## §6 — Decimal-safe normalization + RSS volume matching + CF download guard (`flow/app-findings-fix`)

Closes the **§2 cross-layer decimal-normalization backlog** flagged since §5. `util.norm_issue_number`
already existed (decimal-safe, non-raising); the fix was to actually *use* it. Routed all 11
`str(int(float(n)))` sites in `web/app.py` (plus the worker's search-match `target_num`) through it, so
`#1.5` no longer collapses onto `#1` and `_find_issue_file` no longer 500s on non-numeric route input.
Integer normalization is byte-identical to before — no stored-key migration needed after all (the feared
migration was avoidable because integers normalize the same both ways; only decimals/non-numeric change).

**RSS volume bug:** `_match_feed_entries` indexed `by_norm[name] = Series`, silently overwriting when two
enabled volumes share a title (two "Teen Titans" runs) — an entry could bind to the wrong volume. Now
`by_norm[name] = list[Series]`; single → use it, multiple → disambiguate by the feed's parsed year, still
ambiguous → skip (never guess).

**Also:** `_build_issue_list` hardens explicit-null issue number (`None`→`""` not `"None"`); the
`convert_cbr_to_cbz` "Not a RAR file" confusion is separately fixed in `downloader/download_file.py` by
sniffing magic bytes right after download (a Cloudflare challenge page saved as `.cbr` now fails fast with
a clear "possibly blocked" error instead of a cryptic RAR error downstream).

**Findings triage (CodeRabbit + the original 4):** fixed the 2 in-scope (app decimal, worker decimal);
verified 2 **stale/false-positive** and skipped with reasons — `api_series_issues` "must be HTMX partial"
(Jinja UI retired, no `web/templates/`, SPA consumes JSON) and reading-list `issue_type="regular"`
(`MonitoredIssue.issue_type` is the regular/annual *folder* axis, not the Core/Tie-In membership axis, so
the constant is correct). Built via `/flow`; spec `specs/app-findings-fix.md`, gate
`reviews/app-findings-fix.md`.

**Gate:** 87 pytest (was 81; +6 — decimal distinctness, non-numeric safety, RSS year-disambiguation),
CodeRabbit clean on the diff. Updated `test_scan.py` which had *encoded the `#1.5`→`1` bug as expected
behaviour*.

**Backlog surfaced (pre-existing, deferred to tasks):** Metron issue-cache sync (`web/app.py` ~442-531)
prunes all stale rows on an empty/transient fetch → wipes a series' cache (data-loss guard needed —
**fixed in §7 below**); `_wrapped_metron_nightly` (`web/scheduler.py`) may not thread `only_active=True`
per CLAUDE.md's documented intent; `downloader/test_issue_format.py` duplicates prod format logic instead
of importing it.

**Next:** nothing queued. (The §5 "Next: download-staging" is done — shipped in
`util.staging_dir()`/`install_to_library()` + `web/worker.py`, see docs/decisions.md ("Download staging", formerly CLAUDE.md §6). Small deferred
backlog remains: `_wrapped_metron_nightly` `only_active` thread-through, `downloader/test_issue_format.py`
importing prod `format_issue`.)

## §7 — Guard Metron issue-cache prune against empty fetch (`flow/metron-cache-prune-guard`)

Closes the data-loss guard flagged in §6's backlog. `_get_or_fetch_metron_issues` computed
`stale_ids = existing - seen` and deleted them unconditionally. On an empty/partial Metron response
(transient API hiccup, rate-limit returning `{}`), `seen_ids` is empty → *every* cached row is "stale" →
the whole series' issue cache gets wiped. One-line guard: `if stale_ids and seen_ids:` — treat "fetched
nothing but had a cache" as transient and skip the prune (same rationale as the adjacent `new_total` guard
that already protects `Series.total_issues`).

**Gate:** 88 pytest (+1 — `test_empty_fetch_does_not_wipe_cache`: seeds a cache, forces a fetch returning
`[]`, asserts rows survive), CodeRabbit clean (0 findings).

**Next:** nothing queued. (The §5 "Next: download-staging" is done — shipped in
`util.staging_dir()`/`install_to_library()` + `web/worker.py`, see docs/decisions.md ("Download staging", formerly CLAUDE.md §6). Small deferred
backlog remains: `_wrapped_metron_nightly` `only_active` thread-through, `downloader/test_issue_format.py`
importing prod `format_issue`.)

## §8 — Quiet the scheduled scraper's Cloudflare-gate 403 log (`flow/cf-403-log-noise`)

The scheduled scraper (`main.py:run_scraper`, distinct from the worker path) logged **every** per-series
failure at ERROR with `exc_info=True`. A Cloudflare-gated mirror (`comicfiles.ru`) returns HTTP 403 at
`download_file`'s `raise_for_status()` — expected and unactionable — so a routine "mirror blocked, retry
next run" printed a full traceback that reads like a crash. New `_is_http_403(exc)` duck-types on
`exc.response.status_code` (no `requests` import; matches wrapped/re-raised HTTPErrors too); a 403 logs a
one-line WARNING naming Cloudflare, everything else keeps ERROR + traceback. Per-series resilience
unchanged. This is the scraper-side half of the turn-1 "distinguish CF-blocked from real errors" ask (the
worker/magic-byte guard was §6); note the 403 raises *before* any bytes, so the magic-byte sniff never
applied to it.

**Gate:** 90 pytest (+2 — `run_scraper` logs 403→WARNING/no-traceback, generic→ERROR/exc_info, loop
continues; `_is_http_403` unit), CodeRabbit clean (0 findings).

**Next:** nothing queued (same small deferred backlog as §7).

## §9 — Actually bypass the Cloudflare "are you human" challenge (`flow/cf-challenge-solver`)

§6/§8 only *detected* a CF gate (magic-byte guard) or *quieted* its 403 log; this §9 gets through it. New
`downloader/cf_solver.py` — a thin **FlareSolverr** client (headless-browser solver, the *arr-stack
standard) plus a per-host clearance cache. Chose a compose **sidecar over in-tree puppeteer/Playwright**:
this is a Python single-container app with no Node runtime, and a solver can't stream 50 MB files anyway —
so it solves only the *HTML* and hands back CF clearance (cookies + the exact UA they're bound to) that the
existing `requests` download replays. Enabled iff `FLARESOLVERR_URL` is set → every helper is a transparent
no-op otherwise, zero behaviour change when off. `get_comic_download_url` fetches the page via the solver
(falls back to plain `requests` + the 429 back-off when disabled); `download_file` calls `clearance_for(url)`
and merges the host's cookies + UA before the stream, so a **gated mirror** (different CF zone than
getcomics.org) is solved on its own host. Optional single `PROXY_URL` threads into the FlareSolverr payload
only when set — no rotation (ponytail ceiling; add per-request rotation if IP bans start). Clearance cache
is process-lifetime only; a worker restart just re-solves. `docker-compose.yml` gains the `flaresolverr`
service + `depends_on`.

Key correctness note: CF `cf_clearance` is host-scoped **and** UA-bound, so `download_file` must override
`User-Agent` with the solver's UA (not our static `HEADERS` UA) or the replayed cookie is rejected.

**Gate:** 96 pytest (+7 — `test_cf_solver.py`: disabled no-op/no-POST, /v1 payload incl. proxy-iff-set,
solution parse (HTML/cookies/UA), per-host cache skips a 2nd POST, POST-raises→None-one-WARNING,
non-ok-status→None), CodeRabbit clean (0 findings, code + compose infra).

## §10 — Install already-downloaded issues when a later one fails (`flow/partial-series-install`, Part A)

`check_and_download_comics` downloads every new issue into a `downloaded` list, then tag+installs them in a
**batch block that only runs after the loop finishes**. When one issue's `get_comic_download_url` /
`download_file` raised (a CF 403 at `raise_for_status`, a network blip), the exception propagated out of the
loop, past the batch block, to `run_scraper`'s per-series `except` — orphaning every issue already staged in
`comics/.downloads` (observed: House of Slaughter #1–13 staged, #14 hit a CF 403, #1–13 left untagged).

Fix: wrap the per-issue download attempt in both branches (annual + regular). New module helper
`_handle_download_error(series_id, issue_number, title, exc)` records a failed `DownloadJob` and returns
`"break"` for a **Cloudflare 403** (mirror/series-wide → stop this series, one WARNING naming CF + that the
staged issues install now and the rest retry next run) or `"continue"` for a one-off failure (a bad link
shouldn't skip the rest). The loop then always reaches the existing batch block, which installs whatever
downloaded. 403 is duck-typed off `exc.response.status_code` (no `main` import — circular; same shape as
§8's `_is_http_403`). §8's `run_scraper` 403 handler is untouched (fallback for other 403 sources).

**Gate:** 100 pytest (+2 — `test_partial_install.py`: CF-403 on issue 3 of 5 → #1/#2 installed, loop stops
at 3, CF WARNING logged; non-403 on 3 → all-but-3 installed, loop keeps going). CodeRabbit clean on the diff
(8 findings, all pre-existing/out-of-diff — none in the changed hunks).

## §11 — Convert .cbr→.cbz before library-facing CIX writes (`flow/partial-series-install`, Part B)

comicapi *reads* RAR but can only *write* ComicInfo.xml into it via the proprietary `rar` binary (correctly
absent from the image), so tagging/metadata-saving a library `.cbr` failed with `[Errno 2] … 'rar'`
(observed: `Book of Cutter #001 (2025).cbr` — scanner "Failed to tag" + Metron save "Failed to write
ComicInfo.xml"). The staging download path already converts; three **library-facing** paths didn't.

New shared helper `util.ensure_cbz(path)`: `.cbr` → `convert_cbr_to_cbz` (which deletes the source only on a
fully clean conversion) → returns the `.cbz`; `.cbz`/other → unchanged; **partial/failed conversion (source
kept) → returns the original path** so the caller logs the same tag error rather than a fake success. Wired
into: `api_rename_apply` (a `.cbr` source forces the real landing ext to `.cbz`, traversal `commonpath`
guard + dst-exists check kept; `converted==dst` short-circuits to a no-op rename), `retag_directory`
(convert before `tag_cbz_file`, mirroring `process_comics.py`), and `api_issue_metadata_save` (convert
before `write_comicinfo`, response returns the `.cbz` filename). New `.cbz` files chown to PUID/PGID like the
surrounding paths. Net: the library trends to all-`.cbz`; nothing writes CIX into a `.cbr`.

**Gate:** 104 pytest (+4 — `test_ensure_cbz.py`: convert (rarfile mocked) / no-op-on-cbz / partial-keeps-cbr;
`retag_directory`, `api_issue_metadata_save`, `api_rename_apply` each land a `.cbz` when handed a `.cbr`).
CodeRabbit clean on the diff (same run as §10; no findings in the changed hunks).

**Follow-up (deferred, out of scope):** staging orphans from past crashes self-heal (next run re-downloads;
worker wipes staging on start) — no cleanup added. The 8 pre-existing CodeRabbit findings (docker-compose
placeholder paths, `_recompute_pause_state` autoflush, `api_issue_download` dedupe norm, SPA catch-all doc)
are untouched here.

**Next:** nothing queued. Deferred: route getcomics **search** (`comic_search/`) through `cf_solver` if it
starts getting gated; proxy rotation if a single egress IP gets banned.

**Follow-up (live-test findings).** First real run surfaced two things:
1. **`clearance_for` was solving the full binary file URL** (`…/House of Slaughter 014.cbr`) — a headless
   browser can't render a 50 MB `.cbr`. Fixed to solve the **host root** (`scheme://netloc/`); `cf_clearance`
   is host-scoped so the cookie is identical and the solver gets normal HTML.
2. **FlareSolverr timed out (60s → 500) on comicfiles.ru's managed "Just a moment…" Turnstile.** Root cause
   is environmental, not code: CF hard-challenges the container's **datacenter IP** and FlareSolverr is weak
   on modern Turnstile. Swapped the sidecar to **Byparr** (`ghcr.io/thephaseless/byparr`, nodriver-based,
   same FlareSolverr `/v1` API → zero app-code change; `FLARESOLVERR_URL` now points at `byparr:8191`,
   `shm_size: 2gb`). **Honest ceiling:** without a residential/mobile proxy, even Byparr may not pass
   Turnstile from a datacenter IP — `PROXY_URL` stays wired + documented for when one is available. Runtime
   verification against the live gated mirror is therefore deploy-and-IP-dependent, not assertable in CI.

**Gate:** 96 pytest (host-root fix asserted in `test_clearance_cached_per_host_no_second_post`), CodeRabbit
clean.

**Live result (confirmed working).** After the swap, Byparr **solved comicfiles.ru's Turnstile → 200 OK
from the datacenter IP with no proxy** — the host-root fix was essential (it hits `fs2.comicfiles.ru/`, not
the `.cbr`). So the earlier "may not pass without a residential proxy" caveat held for FlareSolverr but
**not** Byparr. Full chain works: getcomics page solve → mirror-root Turnstile solve → cookie+UA replay on
the streaming download. `cf_clearance` is IP-bound but Byparr and the app share the Docker host's NAT egress,
so the minted cookie is valid for the app's `requests` download (do NOT put only one of them behind a proxy).
Remaining rough edge: Byparr's Playwright waits `networkidle`, and ad-heavy getcomics pages occasionally
never idle → a 60s 500 on that page; our `solve()` swallows it (→ None → skip → **retry next run**), so it
self-heals. `PROXY_URL` stays as the fallback lever if this datacenter IP's reputation later degrades.

## §12 — code-revamp U1: backend correctness (`flow/code-revamp`, spec `specs/code-revamp.md`)

Whole-repo review (Opus 5.5 pass) → ranked findings → user-pinned decisions → test-first fixes.

**Monitoring is now per type** (user decision): `web.models.monitored_sets(db, sid) -> (regular|None, annual|None)`,
normalised; `None` = no rows of that type = monitor all of it. Root cause of the drift: four readers each
had their own rule — the scraper treated *any* row as selective for both types (an annual-only selection
silently stopped every regular download), RSS looked at regular rows only, pause logic per type, the SPA
used a global `has_monitoring`. All four (+ reading-list status) now call the one helper.

**Fixes:** series delete (single + bulk, `_delete_series`) removes MonitoredIssue + DownloadJob rows and
nulls ReadingListItem.series_id — SQLite reuses a deleted max rowid, so a new series inherited stale
monitoring/jobs (RSS dedup then skipped its issues); `_recompute_pause_state` flushes first (session is
autoflush=False — toggling a monitor read the *old* rows); reading-list add no longer inserts rows into a
monitor-all series (a first row narrowed it to just the list's issues) and pauses a series it created with
no selected items; worker search + scraper monitor check + manual-download dedup use `norm_issue_number`
(a `#1.5` post satisfied a request for `#1`; monitored `#1.5` never downloaded); a partial cbr→cbz
conversion now fails the install instead of shipping a `.cbz` with missing pages; year-less series no
longer crash the scraper; scanner import moved inside its try (flag could stick forever); Metron add-series
search is API-first (cache-first hid any series not already cached), cache only on error; `bulk/refresh`
is non-blocking (`rate_limited` in the response); Metron series-detail memo expires after 6h (Count tag
froze at container start); the worker loop survives an unexpected `_process` exception (one bad commit
used to kill the only worker thread).

**Gate:** 130 pytest (+19, `tests/test_revamp_correctness.py`), `npm run build` ✅, /code-review high: 4
findings → 3 fixed, 1 skipped (an in-flight job row survives its series' delete — rare, cancelled anyway).

## §13 — code-revamp U2: CI gate, Dockerfile, deps

- **CI ran no tests before publishing `:latest`.** New `test` job (build `Dockerfile.test`, run pytest) and
  `build-and-push` now `needs: test` — a red main can't reach the running stack.
- **Dockerfile:** `requirements.txt` + `pip install` before `COPY . .` (a code-only change no longer
  reinstalls every dep); apt in one layer with list cleanup; dropped `RUN pwd`/`ls`/`chmod`/`rm` noise and
  the stale "base=/app/" comment.
- **Deps:** removed unused `jinja2` + `python-multipart` (Jinja UI retired in §15 of the SPA journal; no
  Form/File routes). FastAPI 0.115.12 → 0.162.0, pulling Starlette 0.46 → 1.10 (old pin was exposed to the
  FileResponse Range-header DoS, CVE-2025-62727; we serve logs + the SPA via FileResponse). App uses
  `lifespan`, no removed Starlette APIs.

**Gate:** 130 pytest on the new pins; prod image built and run live — `/health` ok, SPA shell at `/` and
`/series`, unmatched `/api/*` → 404, overview JSON, no errors in the log. /code-review high: 2 low
(deferred: CI layer cache, pre-existing `apt upgrade`).

## §14 — code-revamp U3: frontend hygiene

`npm update` within ranges (react-router 7.18.4, zod 4.6.7, vite 8.3, react 19.3, …) → `npm audit
--omit=dev` 0 (was 3 high: react-router RSC CSRF — RSC unused here; zod oversized-collection DoS).
`npm run lint` 12 problems → 0: ternary-as-statement toggles → if/else; Scheduler form seeding moved from
a setState-in-effect to the during-render "previous value" pattern; Series add/edit verify reads
`getValues()` (not `watch()`, which defeats the React Compiler's memoisation) — it's a click handler that
needs the current value anyway; `allSeries` memoised (new `[]` each render re-ran two memos); Logs
auto-scroll keyed on `stream.data`; fast-refresh rule off for shadcn primitives + confirm.tsx (they export
variants/hooks by design). Dev tooling: `API_PORT` env (vite proxy + mock_api.py) because 8000 is held by
another local stack; `.claude/launch.json` uses 8011.

**Gate:** lint 0 · build ✅ · audit 0 · live against the mock: series detail shows per-type monitoring
(regular 1–3 monitored, annual monitor-all), scheduler seeds "24", series/reading-lists/logs/edit/add
render; only 404 is `/api/metron/refresh/status` (not in the mock). /code-review: 0 findings.

## §15 — code-revamp U4: cleanup + docs

Deleted the txt-era tools (user decision): `process_comics.py`, `migrate_series_list.py`,
`comic_search/read_series_list.py`, `series_list.txt`, `config.SERIES_FILE_PATH`/`CURRENT_DATE` (nothing
imported them; README migration section removed). One issue-number normaliser: komga `_norm_num`,
suggest `_norm` and app `_norm_issue_num` were copies of `util.norm_issue_number` → aliases/imports; the
RSS name index uses `util.strip_year_suffix` instead of its own regex. Jinja leftovers gone (`_monitor_btn`
HTMX builder, "Jinja page" docstrings, `_get/_set_log_setting` aliases, 4+-line blank gaps). Log cleanup:
one `_cleanup_old_logs` shared by the route and the scheduler's startup sweep — the route compared a
relative listdir path to the handler's absolute `baseFilename` (never equal; the active log was only safe
because its mtime is always fresh), now `realpath` both sides. `datetime.utcnow()` → `_utcnow()` (naive UTC,
what the columns store). Scanner's unused `tagged_total/skipped_total` dropped. CLAUDE.md: stale Jinja
routes/templates/phases replaced, nightly scope corrected (all series, not `only_active`), per-type
monitoring + API-first search + CI gate + `API_PORT` documented.

**Gate:** 131 pytest (+1: cleanup spares the active log via abs/rel paths), pyflakes clean (only the
intentional `init_db` model imports / config side-effect import), /code-review: 0 findings.

**§14 follow-up (caught at landing):** `npm update` wrote a lockfile `npm ci` rejects (nested `ajv` 6 vs 8
dedupe) — invisible to `npm run build`/lint on the host, fatal for the Docker build. Resynced with
`npm install`; the full prod image now builds and runs (scheduler starts all 4 jobs). Lesson: after any
dependency change, gate on `docker build`, not just the host build.
- Wiki: 'Visão geral e operação' + 'Estado, pendentes e lições' (book Comics Scraper) updated 2026-10-26.

## §16 — haiku-match-fallback (+ search-term fold, concurrent-download guard)

Triggered by "Absolute Cassandra Cain #1" never downloading. Root causes, in order found:
1. `normalize_title` didn't fold curly apostrophe (U+2019) / em-dash → title compare failed. Folded.
2. **Real blocker:** getcomics search returns **0 results** for a query containing a curly apostrophe
   (`%E2%80%99`); the stored `getcomics_search_name` was copied from the site. `util.fold_search_term` now
   straightens quotes/dashes in all three query builders (scraper, worker, verify route). Proven in the
   container: curly → 0, straight → 1.
3. Scraper + manual worker raced on the same staging `.part` (`Errno 2`). Scraper now skips an issue a
   queued/downloading worker job already covers (`_active_job_exists`); scraper-first direction is a known
   `shortcut:`.
4. New opt-in **Haiku fallback** for series-name mismatches (spec `specs/haiku-match-fallback.md`): env-only,
   fail-closed, candidates pre-filtered on issue number + title shape and ranked by difflib, reply = index only.

**Gate:** new tests (`test_llm_match`, `test_concurrent_download_guard`, `test_getcomics_match` additions);
16 llm tests green on host with stubs, full suite via CI (Docker was down locally). /code-review: 3 nits
(2 fixed, 1 skipped: live Anthropic call unverifiable without a key — check the `LLM match:` INFO log after
setting `ANTHROPIC_API_KEY`).

## §17 — reading-list-ratelimit (resumable series linking)

Triggered by adding Metron's "Secret Wars" list (229 issues, ~50 series): Metron's burst limit hit after a
few calls and every remaining series failed `block=False` instantly → their items were stored with
`series_id=NULL` ("untracked", never monitored) and **nothing ever retried** (only a manual resync, which
redoes everything and hits the limit again).
Fix: `api_reading_list_add` now only persists list + items (new `series_volume` column, migrated), then runs
`_link_reading_list_items` — idempotent/resumable, commits per series, stops Metron calls at the first
`RateLimitedError` (still links locally-tracked series). If items remain, a daemon thread (`rl-link`,
`block=True`, one at a time via `_rl_link_lock`) finishes them waiting out the limit. Safety nets: runs on
startup (`_resume_reading_list_links`) and nightly 03:15 (`rl_link_nightly`). API exposes `unlinked`; the
detail page shows a note and polls while >0. Monitoring is unchanged: **only the list's issues of the
selected types** are monitored (never the whole series); a series created with none selected is paused.
**Gate:** 157 pytest (+2: rate-limited add → background link → only core issues monitored; local series link
past the limit), frontend build+lint clean, /code-review: 1 important + 1 nit fixed, 2 nits deferred
(permanently unmatched series re-searched per restart/night + UI polls while any stays unlinked).

## §18 — reading-list-filter-import (series filter by reading list + manual comic import)

(1) `SeriesList` gets a "Reading list" filter (`?list=<id>`, SPA-only: list items already carry `series_id`).
(2) **Import** (`web/importer.py`, `/import` page, "Import missing issues" button on a list): per-file streamed
`PUT /api/import/upload` (no `python-multipart`, removed in §14) → staged as `.downloads/import/<token>/source.<ext>`
(client filename never on disk; ext from magic `PK`/`Rar!`; 1 GiB cap; 24 h purge; 507 on low disk) → detection
(ComicInfo.xml ≤1 MiB, else filename) → local series match / Metron candidates / issue title+date (`block=False`) →
preview + edit → `POST /api/import/commit` runs a background batch: create series if needed (**paused, nothing
monitored**; existing series untouched), `expected_filename` → `process_downloaded_comic` → `install_to_library`,
then links unlinked reading-list items locally. Re-checks "already in library" at install time; `overwrite` removes
the old same-number file(s). `.cbr` is size/entry-capped before conversion (rar-bomb guard).
Advisor 1/3 (12 corrections, all applied): worker's staging wipe only `os.remove`d files so `import/` orphans stayed
(now `_wipe_staging` rmtrees dirs); traversal via client names; token registry under a lock with 409s; etc.
**Security review:** `sanitize_filename` leaves dots, so `new_series.publisher=".."` would install a client-supplied
archive one level above the library → rejected in commit, and `create_series_directory` now refuses any folder
that leaves `COMICS_BASE_DIR` (lexical check; protects downloads and `POST /api/series` too). Not changed:
`sanitize_filename` itself (stripping trailing dots would rename existing `M.O.D.O.K.`-style folders).
**/code-review (high):** 3 important (commit race wedging `_running`, finished tokens counting toward the 50 cap,
duplicate tokens) + 2 nits fixed; deferred: year-less series dir mismatch (`Name ()` vs `Name (None)`, shared
with downloads), empty paused series after a failed conversion.
**Gate:** 190 pytest (+31: detection, upload guards, pipeline, paused/untouched monitoring, overwrite, races,
traversal), frontend build+lint clean, live against the mock (filter narrows 6→1, upload→preview→import→done).
Ops: a reverse proxy in front must allow large bodies (nginx `client_max_body_size`) for uploads. Batch status is
in memory (lost on restart; staged files are wiped on start).

## §19 — zip-cbz-metron-failfast (from a production log)

Log review (`comic_downloader.log`, 00:07→02:40) found: (1) **77 of 87 downloads were `.zip`** — getcomics serves the
same archive as `.zip`; `process_downloaded_comic` only converted `.cbr`, so they were tagged and installed as
`.zip`, which the library scan / scraper existence regex (`.cbz|.cbr`) never sees → issue shows Missing and is
re-downloaded every run. Now renamed to `.cbz` before tagging. **Existing `.zip` files in the library are not
migrated** (rename once on the NAS, see wiki). (2) From 02:01 every Metron call died on a 15 s *connect* timeout
(1–2 per minute → tagging took >40 min, all issues fell back to ComicVine with `Title: None`); `metron_client.get`
now fails fast for 90 s after a connection error/timeout so callers fall back immediately. (3) Burst-limit pauses
at 01:18–01:22 were the startup scraper + linker + refresh sharing Metron's burst budget; the Secret Wars list
itself linked fully (`0 item(s) still unlinked`, §17 fix works). Restarts at 01:15 and 02:01 (deploys) wipe
staging, so in-flight scraper batches are lost — expected, not a bug.
**Gate:** 193 pytest (+3: zip→cbz, cbz untouched, Metron connect-failure fail-fast); /code-review: 1 pre-existing
(unmigrated library .zip), 1 nit deferred (linker skips series while Metron is down).

## §20 — scraper-volume-dedup (from `comic_downloader (2).log`)

Root cause of the "No such file or directory … .zip -> .cbz" errors (12) and, worse, of **wrong files installed**:
the scraper search for "Runaways" also returns posts of later volumes ("#1 (2017)", "(2025)"). They pass the
name/year filters (year only has a lower bound; `issue_max` is per series) and are staged under
`<series> #NNN (<entry year>)`, the *same* name as the real issue → the later download overwrote the earlier one,
the first batch entry installed the later volume's file, the second failed. 37 collisions / 11 series in one log
(Ms. Marvel, Inferno, Old Man Logan, Renew Your Vows, Runaways, Silver Surfer, Spider-Verse, Weirdworld, X-Men '92…).
Fix: posts sorted earliest-year first and one post per (regular|annual, `norm_issue_number`) is kept; later-volume
duplicates are logged and ignored. Issues that exist only in a later volume still download.
**Not repaired:** files already installed from such collisions (see wiki: re-check those series).
Gate: 195 pytest (+2); /code-review: 1 pre-existing (installed files), 1 nit.

## §21 — unwrap-zip-container (correction of §19)

§19 renamed getcomics `.zip` → `.cbz`, but those zips are **containers around a single `.cbr`** (NanaZip showed
`A-Force 005 (2016) GetComics.INFO.cbr` + our `ComicInfo.xml`), so the installed `.cbz` had no pages. Now
`util.unwrap_download` extracts the inner archive (zip magic → `.cbz`, else `.cbr` → existing cbr→cbz conversion);
a `.zip` that really holds pages is still just renamed. `util.repair_nested_cbz` + `repair_nested_cbz.py [--dry-run]`
fix files already installed by §19 (keeps our ComicInfo.xml; original replaced only after the new file is complete).
Gate: 198 pytest (+3: unwrap rar, unwrap zip-named-cbr, repair); /code-review: 2 nits (real RAR only in prod).

## §22 — existing-file-normalized-match

User's library has `Amazing Spider-Man – Renew Your Vows (2015)/Amazing Spider-Man - Renew Your Vows #001.cbz` (en-dash
folder, legacy file names without year); the app's series name (`…: Renew Your Vows`) maps to the hyphen folder, so the
scraper made a second folder and re-downloaded. Renaming the series to the en-dash name fixes the folder but the scraper's
existing-file regex compared the file prefix literally (`sanitize_filename(name)`), so legacy hyphen files would be missed.
`_issue_file_exists` now also matches when `normalize_title(prefix)` equals the series name (en dash / colon / hyphen are
one). Old regex kept as the first check. No file is renamed or moved (Komga reading lists keep working: tags come from
Metron, not from the series name). Gate: 199 pytest (+1); /code-review: 1 nit.

## §23 — metron-down-local-issues

Series detail showed a bare "Failed to load issues." (API 502) when Metron was unreachable and the issue cache was
empty. `api_series_issues` now catches `requests.RequestException` and returns the issues found on disk
(`_local_only_issues`: number + status downloaded, no title/date/cover) with `metron_unavailable: true`; the SPA shows
a notice and polls every 60s until Metron answers. Other errors still 502. Gate: 200 pytest (+1), `npm run build`
+ `lint` clean, /code-review 1 nit. Not exercised in a browser (mock API has no outage mode).

## §24 — metron-libs U1: METRON_PROXY_URL

The server/PC public IP (188.250.141.2) is blocked at TCP level by metron.cloud (SYN dropped; phone on another IP works).
New env-only `METRON_PROXY_URL` (empty = direct; http(s) proxies only): `metron_client.get` passes it as per-request
`proxies=` (both the first call and the 429 retry), so an env `HTTPS_PROXY` cannot override it. Only Metron traffic is
proxied; cover images load in the browser and are not. Fail-fast cooldown still applies after proxy failures.
U2 (mokkari), U3 (Simyan), U4 (MetronInfo.xml) wait until the proxy is confirmed to reach Metron (`specs/metron-libs.md`).
Gate: 202 pytest (+2: real-socket proxy test, empty = direct); /code-review: 2 nits fixed, 1 no change; /security-review: 0.

## §25 — metron-libs U2: Metron client → mokkari 5.3.0

`metadata/metron_client.py` is now the only mokkari user (token-only Bearer auth, `METRON_API_TOKEN`; `METRON_USER/PASS`
are dead — with only those set the client logs one clear error and Metron is "unavailable", a `requests.ConnectionError`
subclass so every existing fallback works). Public functions return plain dicts in the raw Metron shape
(`model_dump(mode="json", by_alias=True)`), so the DB caches and the ~25 call sites keep one format; call sites no longer
build URLs/params or parse responses. Searches read page 1 only (`_page`, private `_get` — mokkari pinned);
`series_issues` follows every page. **Reading lists skip mokkari's models on purpose:** Metron's `/items/` has no
`series.id` and `ReadingListIssue` requires it.
Pacing is our own `_Limiter` injected into mokkari (it is called before every page): handlers (`block=False`) raise
`RateLimitedError`, never sleep; background (`block=True`) sleeps ≤300 s, longer waits (the daily window) raise so a job
stops and resumes next run; background calls stop at 100 daily requests left (user actions may use the rest — tagging
then falls back to ComicVine). 401/403 trips the 90 s fail-fast like a connection failure. Proxy: subclass overrides
`_build_http_session` (`trust_env=False`). `METRON_BASE_URL` overridable by env (fake server).
Gate: 221 pytest (+16: mokkari on a fake HTTP layer, real-socket fake Metron, proxy, limiter branches, 401, schema);
/code-review high: 1 important + 3 nits fixed, 1 nit skipped (series `image` is not in mokkari's models → the
first-issue cover fallback always runs); /security-review: 0.
**Not verified against the real Metron** (this host is blocked): smoke test on the server after deploy — (1) Add series →
search "saga", covers/rows show; (2) open a series → Refresh from Metron (issue list + titles); (3) Reading lists →
search → open a list preview (items without `series.id`); (4) log has no 401/validation errors. Deploy needs
`METRON_API_TOKEN` in the stack env first.

## §26 — metron-libs U3: ComicVine → Simyan 4.2.0

`metadata/comicvine_client.py` is the only Simyan user (volume search by exact name + year, volume by id, issue by
volume+number); `get_volume_info.py` / `_get_metadata_comicvine` call it and keep the same tuples/normalised dict.
Every failure (no key, 401, rate limit, network, schema, limiter timeout, SQLite cache error) → `None` + log: ComicVine is
only the fallback and must never break tagging (before, raw `requests` errors escaped). Simyan's SQLite HTTP cache
(1 day) + 1 req/s · 200 req/h limiter live in `/app/cache/simyan` (`COMICVINE_CACHE_DIR`), not `~/.cache`. `requests`
bumped to 2.34.2 (Simyan/requests-cache need it). No proxy for ComicVine (only Metron was asked).
**Root cause caught in review:** the series tuple carries the year as a *string* and Simyan parses `start_year` to int, so a
naive port would never match a year-filtered volume — compared as strings now. Name search capped at 20 results.
Gate: 240 pytest (+19: real Simyan on a fake session, real-socket fake ComicVine → api_key/User-Agent sent and 2nd lookup
served from the SQLite cache, every failure → None, year int/str, no key logged once); /code-review high: 2 important + 1 nit
fixed; /security-review: 0. **Not verified against the real ComicVine** — smoke test: temporarily pause Metron (or pick a
series Metron lacks) and tag one issue; log should show "ComicVine: found metadata".

## §27 — metron-libs U4: MetronInfo.xml (schema v1.2) next to ComicInfo.xml

`tag_cbz_file` writes ComicInfo.xml (comicapi) and then `metadata/metroninfo_io.write_metroninfo` adds `MetronInfo.xml`
to the same `.cbz`: IDs (Metron primary + Comic Vine), Publisher, Series (name, id, volume, StartYear, IssueCount), Number,
Stories, Summary, Cover/Store date. Built with stdlib ElementTree from the normalised dict (new optional keys carry the ids/dates;
the ComicVine source fills only what it has) and **validated against the official XSD** (vendored `metadata/schemas/
MetronInfo-1.2.xsd`, MIT, via `xmlschema`) before touching the archive. Best-effort: any failure is logged, returns False,
ComicInfo stays. Missing entry → zip append; existing (retag) → zip rewrite + `os.replace`.
**Lib choice:** `metroninfo` is only the XSD repo (not on PyPI); the Python lib is `darkseid`, but importing its handler pulls
the whole archive stack (`zipremove`…) and it needs `pycountry>=24.6`, which conflicts with `comicapi==3.2.0` (`<23`) → not used.
A manual edit in the metadata editor now removes the (then stale) MetronInfo.xml. Not backfilled: files tagged before this
only get it with `retag_comics.py --force`. ComicVine HTML summaries stay as-is (same as ComicInfo).
Gate: 251 pytest (+11: build/validate both sources, bad values dropped, both files in the cbz, retag replaces, failure never
blocks, editor drops stale, Metron lookup extra keys); /code-review high: 1 important fixed, 2 nits skipped/no change;
/security-review: 0 (own output only, fixed entry name, no untrusted XML parsed).

## §28 — Import: pick any library series by hand

Import only offered the series the filename matched by name (`match.local`), the Metron search results and "Create a new
series…", so a file whose name didn't match (e.g. an issue cut from a TPB, or "Where Monsters Dwell Vol 2") could only create
a duplicate series. New second dropdown "Pick from library…" in each row lists **every** library series (`GET /api/series`,
cached 60 s); choosing one adds it to the row's candidates, selects it (`local:<id>`) and re-resolves title/date/"already in
library". Frontend only — resolve/commit already took `series_id`. Radix Select type-ahead jumps by first letters (no text filter).
Gate: `npm run build` + `npm run lint` clean; /code-review high: 0 findings; verified in the browser against the mock API
(unmatched upload → pick "Secret Wars Journal" → main select shows it, metadata line refreshes, "Import 1 file" enabled).

## §29 — Reading lists: link items by their own issue, heal wrong links

**Root cause:** `_resolve_series_for_reading_list` called Metron's series search by name and took the first result with the
same `year_began`. Metron's `name` filter is *contains*, so "Secret Wars" (2015) also returns "Deadpool's Secret Secret Wars"
(2015) and the wrong one could win; the list's issues ended up linked (and possibly monitored) there. Metron's `/items/` has
no series id, but each item has `metron_issue_id`: the linker now asks `issue(id)` for its series (one call per series group,
same cost as the search) and creates/reuses *that* series. A tracked series with the same name+year still matches first (free).
**Heal:** every linker pass (startup now always runs it, nightly, resync) unlinks items whose own series name/year differ from
their series' (a `(YYYY)` suffix is tolerated) and relinks them. Monitored rows already added to a wrong series are not removed
(no provenance) — unmonitor by hand. Manual edits are not healed: a series whose *Metron Series ID* was typed wrong (e.g. an
issue's id) stays wrong — use the series id.
Gate: 254 pytest (+3: wrong-series regression red→green, heal, suffix tolerated; two fixtures moved from search to issue
replies); /code-review high: 2 important fixed, 1 nit skipped.

## §30 — "Download all missing" on the series page

`POST /api/series/{id}/download-missing` queues a manual job for every regular issue the detail page shows as **Missing**
(released, not on disk; from the cached issue list — `block=False`, never waits on Metron: 429 when rate-limited, 400 without
a Metron id). Explicit click, so monitoring, `issue_min` and paused state are not consulted; annuals are not included.
Per-issue logic extracted to `_enqueue_issue_download` (shared with the single-issue route; '001'==='1' dedup against
queued/downloading jobs, so re-clicking is idempotent). SPA: outline button "Download all missing (N)" next to "Refresh from Metron"
(only when N>0) with a confirm. Gate: 257 pytest (+3), `npm run build` + lint clean, UI verified on the mock API; /code-review
high: 2 nits (one commit per job; by-design semantics), none blocking.

## §31 — Reading-list heal: don't re-unlink legit name differences; SPA shell no-cache

Prod log after §29's deploy: the heal also unlinked 'DC K.O.: Red Hood vs. Joker' from 'DC K.O. - The Joker vs. Red Hood'
(correct link — the issue's series name just differs from Metron's series name) and would have repeated it every startup/nightly
pass with a Metron call each. New `reading_list_items.link_checked` (migrated via `ALTER TABLE`): set when the linker resolves an
item (local name+year, or its own Metron issue); the heal skips checked items, so each wrong old link is fixed once.
Also: `index.html` is now served `Cache-Control: no-cache` — the user's browser kept the pre-deploy shell and hid the new
"Download all missing" button until Ctrl+F5 (hashed `/assets` stay cacheable).
Gate: 259 pytest (+2: checked link not re-resolved on a second pass, shell header); /code-review high: 1 important fixed.

## §32 — Import: stale "running" kept the button disabled

The import-status query was `enabled: committed` (a per-mount flag), so after committing a file, leaving the page mid-import
and coming back, react-query still served the cached `{running: true}` without refetching — "Import N file(s)" stayed disabled
until a hard reload (server was idle: `/api/import/status` → `running:false`). Now the status is fetched on every mount (polls
every 1.5 s until `running:false`), and "Another import is still running…" shows beside the button. SPA-only; verified on the
mock (message shows while running, clears after). Build + lint clean; no backend change.

## §33 — Haiku fallback: never offer posts of another volume's year

"Secret Wars #1" (2015) installed the *What If…? Secret Wars #1 (2026)* comic. Log: `LLM match: wanted 'secret wars' →
'What If…? Secret Wars #1 (2026)'` → `Haiku fallback used` (the deterministic match had correctly rejected it, same as the
scheduled scraper does). `_search_for_issue` now takes the series year and only lets a name-mismatching post with a plausible
year become an LLM candidate (`_year_plausible`: start-1 … start+1+n//10; unknown year = allowed). The exact-name path is
unchanged (pre-existing: it takes the first same-name post of any year). To repair a wrong file: delete the issue on the series
page, then import the right file via Import.
Gate: 267 pytest (+8: LLM never sees the 2026 post; year-plausibility table); /code-review high: 1 important fixed, 1 pre-existing skipped.

## §34 — Year check on the exact-name paths (Spider-Verse 2015 downloaded the 2019 run)

getcomics lists newest first and `_search_for_issue`'s exact-name branch took the first match of any year, so the 2015
"Spider-Verse" got "Spider-Verse #1 (2019)". `util.year_plausible(post_year, series_year, n)` (start-1 … start+1+n//10, unknown =
allowed — §33's helper, now shared) is applied to the worker's exact-name match (series year passed down) and to the RSS
matcher (`_match_feed_entries` filtered candidates by it before binding, even a single candidate). The scheduled scraper was
already safe: it drops posts older than the series year and takes the earliest year per issue. A wrong-year series now ends as
"not found" rather than installing the wrong comic — fix the year via Edit if that happens.
Gate: 270 pytest (+3: worker newest-first, worker only-other-volume, RSS other-year); /code-review high: 2 important fixed, 1 nit.

## §35 — Worker search walks result pages (Spider-Verse #1 (2015) "not found")

After §34 the 2015 "Spider-Verse" failed (`Issue #1 of 'Spider-Verse' not found`, jobs 521/522) although the post exists: the
worker's search only read page 1 of getcomics' newest-first results, which held the 2019 run (previously masking this by
taking it). `_search_for_issue._scan` now reads up to `SEARCH_MAX_PAGES` (15; 5 was not enough — the 2015 post is on page 8 of "Spider-Verse") pages per query (precise `Name #N`, then broad
`Name`), stops at 404/"No Results"/an empty page/a repeated page/a page whose posts all predate the series (newest-first), waits 1 s between pages (`_page_delay`, patched out in
tests) and honours cancellation. A truly missing issue now costs about one request per page back to the series' year (×2 queries) before "not found".
Query order is now (1) `Name YYYY` (series start year; getcomics ranks that volume first → usually page 1; max 3 pages), (2) `Name #N`,
(3) `Name`; the year query is skipped when the series has no year.
Gate: 274 pytest (+4: year-first query; page 2 finds the older volume; repeated page stops the walk; walks past page 5 and ends at pre-series pages); /code-review high: 1 important fixed, 1 nit.

## §36 — Komga push picks the volume by name + year (Spider-Verse 2015 → 2019 books)

The push sent only `(name, number)`, searched Komga for the name and took the first exact-title hit, so with two "Spider-Verse"
volumes in Komga the 2015 list item got the 2019 book (and the nightly re-push `PATCH`ed the list back every night).
`_push_reading_list_komga` now sends `(name, number, year)` using the linked local series' name + year (Komga titles come from
the folder `<name> (<year>)`), falling back to the item's Metron name/year. `komga_client._pick_series`: with a known year, a title
`(YYYY)` suffix must equal it, else a year-less title needs `booksMetadata.releaseDate` within ±1 (or be the lone candidate with no
date); otherwise the item stays *unmatched* instead of getting another volume's book. No year → old behaviour. Search size 5 → 50.
The exported CBL (Series+Number only) still can't tell volumes apart — prefer the direct push.
Gate: 280 pytest (+6: title year, release year, other volume only → unmatched, name-inside-name ignored, no-year legacy, local name+year sent); /code-review high: 2 nits/pre-existing noted.

## §37 — Komga push: fix regression of §36 (titles with ':' '/' '?' lost their books)

§36 compared the Komga title with the raw Metron name, but library folders (= Komga titles) go through `sanitize_filename`
(`:`/`/` → ` - `), so 'Loki: Agent of Asgard' is 'Loki - Agent of Asgard (2015)' in Komga and ~30 items of the Secret Wars
list came back *unmatched* (also: en dash in Metron names → `fold_search_term` before searching; a title year +-1 of the Metron year is accepted, exact preferred) (the old "first search result" fallback had hidden it). `komga_client._key` now compares names
case/punctuation-insensitively (alphanumerics only, `(YYYY)` stripped) and the search tries the folder-style name first, then the raw one.
Gate: 281 pytest (+1: sanitized folder title).

## §38 — Komga push: '&' vs 'and' in series names

'Captain America and the Mighty Avengers' (Metron) is 'Captain America & the Mighty Avengers' in Komga. `komga_client._key` treats `&` as
'and', and the search also tries the other spelling ('and' ↔ '&'), since Komga's search is text-based.
Gate: pytest (+1: ampersand title).

## §39 — Series folders/files without the duplicate year + publisher folder alias

A series named 'Midnight Fantastic Four (2026)' (year 2026) got the folder 'Midnight Fantastic Four (2026) (2026)' and files
'Midnight Fantastic Four (2026) #001 (2026).cbz'. `util.series_folder_name()` / `series_file_name()` strip the trailing `(YYYY)` of the series
name and add the year once; `create_series_directory`, `_series_dir`, `retag_comics` (`expected_filename`), `download_file` and the
scraper's file regexes use them. Existing folders and files are renamed once at startup (`_migrate_series_folders` →
`rename_legacy_series_folder` / `rename_legacy_series_files`, WARNING `Renamed …`); never merges (both exist → logged, untouched).
`create_series_directory` also moves an old-style folder first (the scraper fires before the migration would run), and
`_issue_file_exists` ignores `(YYYY)` tokens, so old and new file names both count as present (no re-downloads).
**Publisher alias:** `PUBLISHER_ALIASES` (env, default `DC Comics=DC,DC Studios=DC`; case-insensitive `Metron name=folder` pairs) maps the
publisher to its library folder via `util.publisher_folder`; `Series.publisher` is unchanged. Series already filed under 'DC Studios'
are moved into 'DC' by the same startup migration. Ops: Komga sees renamed folders as new series (rescan; read progress of those series is lost).
Gate: 295 pytest (+11: folder/file name builders, migration of folders/files/annuals, never merges, publisher alias + migration, old folder moved before create).


## §40 — Scheduled search: a blocked/empty getcomics page is no longer read as "no results"

"No comics found for series: Midnight Fantastic Four (2026)" kept appearing (0.16 s, no `Page 1 …` line) although the posts exist and a
plain request returns them. The same runs show other series (Midnight Spider-Man/X-Men) with no `Page 1` line either, only
served from the search cache — i.e. the server's search requests often get a page without posts. `search_comics` treated any such page
(429, Cloudflare challenge, outage) as "No Results Found". `_fetch_results` now retries a page that has neither posts nor
"No Results Found" (2 extra attempts, 5/10 s back-off, 30 s on 429), logs `HTTP <status>, <n> bytes` as a WARNING, and keeps ≥1 s between
requests across series (the first request of a series used to fire without any delay). Still empty after the retries → logged WARNING,
cache untouched. The cause of the empty pages is not confirmed — read the new WARNING after the deploy.
Gate: 297 pytest (+3: 429 retried then found, persistently blocked logged, "No Results Found" not retried).

## §42 — A range/TPB post no longer installs as a single issue ("X-Men '92 #1" was 8 Infinite Comics)

"X-Men '92" (2015) #1 installed a 461 MB zip: 8 Infinite-Comic `.cbr` + 5 variant covers (`X-Men '92 (001-008)(2015) GetComics.INFO/…`), from the
getcomics post "X-Men ’92 #1 – 8 (2015)" (`/marvel/x-men-92-1-8/`). Root causes: (1) `worker._find_in_page` accepted any `#N … (YYYY)` — the range post
satisfied "#1" (RSS `_TITLE_RE` and the scraper regex need `#N (YYYY)` exactly, so they ignored it); (2) `unwrap_download` only unwraps a zip with exactly one
inner archive and otherwise renamed it `.cbz` ("a zip that really holds the pages"). Fix: `util.is_collection_post` (range after `#N`, TPB(s), Omnibus)
skips those posts in the worker; `unwrap_download` raises `NotASingleIssue` for ≥2 comic archives (job fails with a readable error, not transient, staging wiped).
Known limits: a digital Infinite-Comic chapter post titled like a print issue (`X-Men ’92 #3 (2015)`) can't be told apart by title; a single issue shipped as
main file + variant-cover archives is now refused (it used to install a broken nested cbz) — import it by hand. Wrong files already in the library are not
auto-detected: delete them on the series page and import/redownload.
Gate: 312 pytest (+14: red repro range-vs-#1, collection table, pack zip refused, worker leaves nothing behind); /code-review high: 1 nit, 1 pre-existing.

## §43 — Faster scan and reading lists; a comic is never deleted before its replacement is complete

**Speed** (`specs/perf-scan-reading-lists.md`): the scan opened each comic several times through comicapi and waited on NFS one file at a time;
`has_metadata` now opens a plain zip once (comicapi still decides the odd cases) and a folder's checks run in 8 threads (not when it holds a `.cbr`,
whose conversion can overwrite a sibling). Reading lists did the series lookup, folder listing and monitored query once per item; now once per series
per request. Production server, warm median: list index 376 → 49 ms, list detail 377 → 33 ms, scan of 952 files 11.0 → 1.9 s (cold cache 23 → 6.8 s).
Listing reading-list folders in threads was tried and dropped (no gain).
**Atomic writes** (`specs/atomic-comic-write.md`): comicapi's zip rebuild unlinks the original before moving its temp file in; a 94 MB orphan
`tmpicilq8m7` in the library looks like one such failure. ComicInfo, MetronInfo and cbr→cbz now build the new file beside the comic and `os.replace`
it in. Cost: one extra full copy per write (not measured over NFS, noticeable on a `--force` retag).
Known limits: a file replaced mid-scan can be judged on its old content; a hard kill leaves a `.rewrite-*` folder; comics already at mode 0600 stay
so; `process_downloaded_comic` still removes a same-named staging `.cbz` after a failed conversion; the orphan is still on the server.
Gate: 361 pytest on merged main; /code-review medium on both branches: 2 nits.
