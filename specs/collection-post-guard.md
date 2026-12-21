Context: graph read (generic communities, no labels) · journal §40 read · memory read · spec/review new · glossary none · wiki Projetos/Comics Scraper/Visão geral e operação.md (read this session) · prompt-audit tag ok (claude-sonnet-5-5 2026-12-20) · icm n/a

# collection-post-guard — a range/TPB post must never install as a single issue

## Objective
"X-Men '92" (2015) #1 installed a 461 MB `.zip` of 8 Infinite Comics + 5 variant covers (getcomics post "X-Men ’92 #1 – 8 (2015)") as
`X-Men '92 #001 (2015).cbz`. Two holes: (1) the web worker's title match (`worker._find_in_page`) accepts any `#N … (YYYY)` shape, so
a range post `#1 – 8 (2015)` satisfies "issue 1" (the RSS matcher and the scraper are strict and ignore it); (2) `unwrap_download`
treats a `.zip` holding several comic archives as "a zip that holds the pages" and renames it `.cbz`.

## Requirements
1. **verify:** `pytest tests/test_collection_guard.py::test_range_post_is_not_issue_one` — a search page whose only match is
   `X-Men ’92 #1 – 8 (2015)` ends as "not found"; before the fix it returned that post (repro, red).
2. A post title is a *collection* (never an issue) when, after `#N`, it continues with a range (`– 8`, `-10`), or contains TPB(s) or
   Omnibus: `util.is_collection_post(title)`. The worker skips such posts for the exact match and for the LLM candidates.
3. `unwrap_download` raises `NotASingleIssue` when the zip holds ≥2 comic archives (`.cbz/.cbr/.rar/.zip`); nothing is installed,
   the staged zip is removed, the job fails with a readable message (not retried as transient).
4. A real single issue still works: `.zip` of pages, `.zip` wrapping one `.cbr/.cbz`, `#1 (of 4) (2015)` style titles unaffected.

## Out of scope
Telling a digital Infinite-Comic chapter post (`X-Men ’92 #3 (2015)`) from a print issue (same title shape). Importer uploads.

## Definition of done (gate)
Docker `pytest -q` green (incl. new tests); `/code-review` high clean; journal §42; docs/decisions.md updated.
## Docs
docs/decisions.md (matching + staging bullets), BACKEND-JOURNAL.md §42, vault note "Visão geral e operação".
