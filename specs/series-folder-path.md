# series-folder-path

Show the library folder a series lives in on its detail page, like Sonarr's path chip.

## Requirements
- **B1** — `GET /api/series/{id}/detail` includes `folder`: the series' on-disk directory
  (`_series_dir(s)` = `{COMICS_BASE_DIR}/{publisher}/{series (year)}`). Detail-only — do not bloat
  the shared `_series_dict` (list/edit don't need it).
- **F1** — `SeriesDetail` type in `frontend/src/lib/api.ts` gains `folder: string`.
- **F2** — Detail header renders a Sonarr-style chip: a folder icon + the path, monospaced, muted.
  Placed in the header meta area, wraps on narrow screens.
- **F3** — `frontend/mock_api.py` detail response includes a `folder` value so the SPA preview renders it.

## Definition of done
1. `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` green + a test asserting the detail
   payload has `folder` ending in the series dir.
2. `cd frontend && npm run build` clean (tsc + Vite).
3. Live-verify: SPA preview (mock API) renders the chip with the path text.
4. CodeRabbit `-t uncommitted` clean on the diff.

## Note (ponytail)
`folder` is the container path (`/app/comics/...`), which differs from the host/NAS mount
(`/newStellarvault/Comics/...`). Shipping the container path as-is; a `COMICS_HOST_DIR` display override
is a trivial follow-up if the user wants the NAS path shown instead.
