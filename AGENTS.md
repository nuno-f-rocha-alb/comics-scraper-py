# Comics Scraper — agent entry point

Dockerized app: downloads comics from getcomics.org, tags them with Metron metadata (ComicVine fallback), serves a React SPA over a FastAPI JSON API. Routes only here — facts live in [docs/](docs/CONTEXT.md).

## Where am I
Single repo, Python backend + `frontend/` SPA. Read this file, then the one doc your task needs (below). Mirror the user's language.

## Where things live
| Path | What | Read |
|---|---|---|
| `web/` | FastAPI app, worker, scheduler, DB models | [architecture](docs/architecture.md) |
| `comic_search/` | getcomics search, RSS matching, optional Haiku fallback | [decisions](docs/decisions.md) |
| `downloader/` | download, Cloudflare solver, post-processing | [decisions](docs/decisions.md) |
| `metadata/` | Metron / ComicVine clients, ComicInfo + MetronInfo XML | [decisions](docs/decisions.md) |
| `frontend/` | React SPA (Vite) | [testing-and-tooling](docs/testing-and-tooling.md) |
| `tests/` | pytest (runs in Docker) | [testing-and-tooling](docs/testing-and-tooling.md) |
| `docs/` | the facts, one home each | [docs/CONTEXT.md](docs/CONTEXT.md) |
| `specs/`, `reviews/` | one spec + one gate record per unit of work | [specs](specs/CONTEXT.md), [reviews](reviews/CONTEXT.md) |
| `_archive/` | obsolete files, kept not deleted | — |
| `BACKEND-JOURNAL.md`, `MIGRATION-JOURNAL.md` | why things were done (append-only `§N`) | — |
| `.claude/launch.json` | preview server config | leave as is |

## Where to go for task X
- Backend feature or bug → [architecture](docs/architecture.md), then [decisions](docs/decisions.md) for the area.
- Metron, ComicVine, tagging → [decisions](docs/decisions.md).
- Reading lists / Komga → [reading-lists](docs/reading-lists.md).
- SPA change → [testing-and-tooling](docs/testing-and-tooling.md) (Frontend section).
- Why was X built this way → the journals, then `specs/<name>.md`.

## Gate (what "done" means)
Backend: pytest in the Docker test image. SPA: `npm run build` (typecheck) and `npm run lint`. Exact commands: [testing-and-tooling](docs/testing-and-tooling.md).

## State
- Per unit: first line of `reviews/<name>.md` (`Iteration n/4 · PASS|FAIL`).
- Latest decisions: last `§N` of the journals. A paused job leaves `handoff.md` at the root.
- Code graph (local, git-ignored): `graphify-out/GRAPH_REPORT.md`.

## Rules
- Work on a `flow/<name>` branch, never on `main`; commit through the user's commit-safe workflow.
- Secrets are env-only; never read or edit `.env`, credentials or settings files.
- Delete nothing: obsolete goes to `_archive/`.
