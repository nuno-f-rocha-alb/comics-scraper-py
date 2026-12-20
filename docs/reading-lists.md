<!-- Facts moved verbatim from the old CLAUDE.md (L99-122). Formerly "CLAUDE.md §7". -->

# Reading lists and the Komga push

## Reading lists (`specs/reading-lists.md`) — Phase A done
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
