Context: graph read (graphify-out/GRAPH_REPORT.md, 2026-10-26; "Search & CBR Conversion" + "Download Link Resolution") · journal BACKEND-JOURNAL.md §12–§15 read · memory read (feedback_authoritative_signals: deterministic first, no heuristics where an explicit field exists) · spec/review new · glossary none · wiki Projetos/Comics Scraper/"Visão geral e operação" (bookstack_id 67) read

# haiku-match-fallback

## Objective
When the manual/worker search (`web/worker.py:_search_for_issue`) finds getcomics posts for the right
issue number but **no deterministic series-name match** (the failure class behind the curly-apostrophe bug),
ask Claude Haiku whether one of those candidate posts is the same series. Opt-in: no
`ANTHROPIC_API_KEY` → behaviour is byte-for-byte what it is today.

## Requirements
1. **Config (env-only, like Komga):** `config.py` → `ANTHROPIC_API_KEY` (default `""`), `ANTHROPIC_MODEL`
   (default `claude-haiku-5-5`). `docker-compose.yml` passes both through (`${VAR:-}`). Unset key = disabled.
   verify: pytest — disabled path makes zero HTTP calls.
2. **New module `comic_search/llm_match.py`** with `pick_matching_post(series_name, titles) -> int | None`.
   Plain `requests.post` to `https://api.anthropic.com/v1/messages` (no new dependency), timeout 15 s,
   `max_tokens` small, `anthropic-version: 2023-06-01`. Prompt = wanted series name + numbered candidate
   titles; reply must be JSON `{"match": <index or null>}`.
   verify: pytest with `requests.post` mocked.
3. **Fail closed, never raise.** Missing key, HTTP error/timeout, non-JSON, wrong type, index out of range,
   `null` → return `None`; the caller then raises the normal "not found" error. verify: pytest per case.
4. **Candidates are pre-filtered deterministically** in `_search_for_issue`: only posts whose `#N` issue
   number equals the target (decimal-safe) and that match the `"… #N … (YYYY)"` title shape are sent to
   Haiku, max 5. Haiku only judges the *series name*; issue number/year are never delegated.
   verify: pytest — a candidate with the wrong issue number is never in the prompt.
5. **Wire-in is fallback-only.** Deterministic `_find_in_page` runs first on both the precise and broad
   searches; Haiku is consulted at most once per `_search_for_issue` call, after both found nothing, using the
   candidates gathered across both pages. A deterministic hit never calls the API.
   verify: pytest — deterministic match → API not called; mismatch + Haiku index → that post's URL returned.
6. **Untrusted input:** titles come from the web. The model output is only ever used as an *index into the
   pre-filtered candidate list* (validated `int`, in range); nothing from the reply is used as text/URL/command.
7. **Auditability:** every Haiku decision is logged at INFO (`wanted`, chosen title or `none`); API failures
   at WARNING. Small in-process cache keyed by `(series_name, tuple(titles))` so a retried job doesn't
   re-bill. No user data beyond series name + public post titles is sent.
8. **Out of scope:** the scheduled scraper's matching (`check_and_download_comics`), RSS classification,
   search-name suggestion in Add Series (follow-ups).

## Definition of done (gate)
- `docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` green (local if Docker is up, else CI `test` job green on the pushed commit) — new tests in `tests/test_llm_match.py`.
- `/code-review` medium: no open findings.
- Live check: real call impossible without a key in this session → verified by the mocked-HTTP tests only; **say so in the review record**.
- Step-0 receipt present; Docs below done.

## Docs
- `CLAUDE.md`: one line under Key decisions (opt-in Haiku fallback, env-only, fail-closed).
- `docker-compose.yml`: env pass-through + comment.
- Journal `BACKEND-JOURNAL.md` §16.
- Wiki note "Visão geral e operação": new env var + behaviour (pt-PT), push after landing.
