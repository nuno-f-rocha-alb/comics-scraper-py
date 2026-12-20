<!-- Facts moved verbatim from the old CLAUDE.md (L124-153). -->

# Testing and tooling — backend gate in Docker, SPA gotchas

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
in prod (root catch-all → index.html; `/api/*` + `/health` 404 as JSON). History: `MIGRATION-JOURNAL.md`.
- **Typecheck = `cd frontend && npm run build`** (runs `tsc -b` then Vite). Bare `tsc` misses the Vite step
  and the path-alias resolution — don't use it as the gate.
- **Backend deps are Docker-only on the host** (no sqlalchemy/comicapi locally), so `web/app.py` won't
  import and uvicorn won't run on the host. Verify the SPA against `frontend/mock_api.py` (stdlib,
  gitignored) via the `.claude/launch.json` "comics-frontend" preview (Vite 5173 → mock 8000). The backend
  itself (routes, the root StaticFiles mount) is tested via the Docker pytest harness above.
  Port 8000 busy? `API_PORT` moves both the mock and the Vite proxy (launch.json uses 8011).
- **CodeRabbit free CLI caps at 150 files** → review per unit with `--type uncommitted`, not the whole branch.
- **lucide-react icon names:** no `SlashCircle` (use `Ban`), no `ArrowClockwise` (use `RotateCw`).
- **`preview_screenshot` times out on fast-poll pages** (a 2–3s `refetchInterval` never lets the network go
  idle) — verify those via DOM `eval` checks instead.
