# docs/ — contract

One job: hold each project fact in exactly one file; every other file links instead of copying.

## Inputs
- Working (this run): the code change or decision being documented
- Reference (every run): `../AGENTS.md` (must stay routing-only)
- Reference (every run): `../BACKEND-JOURNAL.md` (why a thing was built that way)

Do NOT load: all four docs at once; take only the one for the area.

## Process
1. Find the fact's home in the table below; edit it there, never in a second file.
2. A changed behavior updates its doc in the same change.

## Outputs
| File | Holds |
|---|---|
| [architecture.md](architecture.md) | how it runs, series storage, web interface, issue status, manual import |
| [decisions.md](decisions.md) | decisions already made (search, Metron, ComicVine, MetronInfo, Haiku fallback, monitoring, staging, folder names) |
| [reading-lists.md](reading-lists.md) | reading lists and the Komga push |
| [testing-and-tooling.md](testing-and-tooling.md) | backend test gate in Docker, SPA tooling gotchas |

## Check
`../AGENTS.md` repeats no fact from here; every path or link in these files resolves (`python -I <icm-architect>/scripts/links.py .`).
