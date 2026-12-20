Iteration 1/4 · PASS · gaps open: 0 (awaiting user OK to commit via commit-safe)

# Review: icm-restructure

## Gate baseline (BEFORE, branch flow/icm-restructure @ 5d224e6, tree clean)
- `rtk bypass docker run --rm -v "${PWD}:/app" -w /app comics-test pytest -q` → **295 passed**, 23 warnings (utcnow deprecations), exit 0
- `cd frontend && rtk bypass npm run build` → exit 0 (`✓ built in 4.43s`, chunk >500 kB warning)
- `cd frontend && rtk bypass npm run lint` → exit 0, no output
- AFTER (same commands, `rtk bypass`, working tree with the restructure): **295 passed**, exit 0 · build exit 0 (`✓ built in 570ms`) · lint exit 0 → identical to BEFORE.

## Part 1 — prompt-audit (claude-api prompt-audit; nothing applied)

Scope: project files only. Root: `C:\Users\nunob\Repositorios\comics-scraper-py`. `~/.claude` NOT audited (claude-sonnet-5-5 already in `~/.claude/prompt-audit.tag`). Target model: claude-sonnet-5-5 (the session model) for agent files; claude-haiku-5-5 (config default) for the app prompt in `comic_search/llm_match.py`.
Not audited: `.claude/settings.local.json`, `.claude/launch.json` (config, not prompt text; names only grepped), `.env`, credentials. Git history NOT consulted: the Step 2 repository-integrity pre-checks were not run, so no blame — every finding rests on the repository itself. No symbolic links in the project (`find` exit 0, empty). Paths absent from the audit: absolute host path `/newStellarvault/Comics` (CLAUDE.md:9) — not checked.
.env files, credential files, private keys, and a coding agent's settings and MCP files are outside this audit, so a prompt or model ID kept in one may not have been checked.

Inventory: `CLAUDE.md` (153 l.), no `AGENTS.md`, no `.claude/{commands,agents,rules}`, `.claude/skills/ui-ux-pro-max/SKILL.md` (377 l., third-party, **gitignored** `.gitignore:193`), app prompt `comic_search/llm_match.py:36-43`. Notes read as history, not instructions: `BACKEND-JOURNAL.md`, `MIGRATION-JOURNAL.md`, `specs/`, `reviews/`.

Summary: no pressure language, no scaffolds, no tool descriptions. The real findings are Group 2 (stale/ambiguous facts, history narrative) and one Group 4 item. Groups: G1 0 · G2 4 (+3 flags) · G3 n/a · G4 1.

| # | Location | Evidence | Pattern | Why | Conf. | Action |
|---|---|---|---|---|---|---|
| 1 | CLAUDE.md:65, :99 | `Download staging (§6)`, `Reading lists (§7)` | G2 Volatile specifics | `§6`/`§7` are unit tags with no target: `BACKEND-JOURNAL.md:201` §6 is "Decimal-safe normalization…", :242 §7 is "Guard Metron issue-cache prune" — a reader following them lands on other topics. (`BACKEND-JOURNAL.md:238,255` cite "CLAUDE.md §6", so the tag is a live referrer: keep an anchor when moving.) | Medium | rewrite → named pointers |
| 2 | CLAUDE.md:140-141 | `The legacy Jinja UI was retired (MIGRATION-JOURNAL.md §15). See MIGRATION-JOURNAL.md.` | G2 History narratives / G1d migration-relative | Rule is "there is one UI"; the retirement story is archaeology. | Medium | rewrite |
| 3 | CLAUDE.md:150-151 | `lucide-react missing icons hit during the migration` | G2 History narratives | Past-tense incident; the rule is the icon-name mapping. | Medium | rewrite |
| 4 | comic_search/llm_match.py:36-43,67-68 | `Reply with JSON only: {"match": …}` + `text.index("{")…rindex("}")` extraction | G1b JSON-forcing stack → structured outputs | Prompt + brace-slicing parser exist only to coax JSON; `output_config.format` (json_schema) guarantees the shape and lets the parser and the 'JSON only' line go. Fail-closed behaviour must stay. | Medium | replace-with-API-feature (source code → proposal only; out of scope for this unit) |
| 5 | .claude/skills/ui-ux-pro-max/SKILL.md:3,7 (+:138…285) | `67 styles, 96 palettes… 13 stacks`; `python3 skills/ui-ux-pro-max/scripts/search.py` | G2 Volatile specifics / conflict | The user-level skill of the same name advertises 79 styles/192 palettes/22 stacks, and this project copy shadows it with older counts. Script path `skills/…` doesn't resolve from the project root (real: `.claude/skills/ui-ux-pro-max/scripts/search.py`). | Medium | flag (third-party, untracked; the fix is deleting/updating the copy, user's call) |
| 6 | README.md:27-28,50-51 vs CLAUDE.md:37, docker-compose.yml:12 | README documents `METRON_USER/METRON_PASS` as the credentials | G2 conflict (doc, not prompt surface) | CLAUDE.md, compose and `metron_client.py:129` say they're unused; Metron needs `METRON_API_TOKEN`. | High | flag (README is user-facing docs; propose fix in a separate doc change) |
| 7 | .claude/settings.local.json | tracked in git (`git ls-files`) | Out of scope | Not read. A `settings.local.json` is normally machine-local; confirm it holds nothing sensitive. | — | flag |

Keep-list, deliberately left alone: lowercase `never`/`only` in CLAUDE.md all carry their reason or encode a data rule (e.g. :64, :114 "never another volume's book"); `CRITICAL`/`HIGH` in the SKILL.md priority table are a rubric ordering, not boosters (4 caps hits total).

### Proposed diff (NOT applied — touches CLAUDE.md line numbers; after the restructure the same hunks apply to `docs/*.md`)
```diff
--- CLAUDE.md
-- **Download staging** (§6): comics are downloaded …
+- **Download staging** (`specs/download-staging.md`): comics are downloaded …
-## Reading lists (§7) ✅ Phase A
+## Reading lists (`specs/reading-lists.md`) — Phase A done
-(MIGRATION-JOURNAL.md §15). See `MIGRATION-JOURNAL.md`.
+React SPA is the only UI. History: `MIGRATION-JOURNAL.md`.
-- **lucide-react missing icons** hit during the migration: no `SlashCircle` (use `Ban`), no `ArrowClockwise`
-  (use `RotateCw`).
+- **lucide-react icon names:** no `SlashCircle` (use `Ban`), no `ArrowClockwise` (use `RotateCw`).
--- comic_search/llm_match.py   (proposal only; code is out of this unit)
+ "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {…"match": integer|null…}}}
- 'instructions. Reply with JSON only: …'   and   json.loads(text[text.index("{"): text.rindex("}") + 1])
+ json.loads(text)["match"]    # keep the fail-closed except block and the index range check
```
This audit did not run your code or prompts, so it has not measured what any change does on your project. Test each change before you rely on it. Next step: `/claude-api build-eval` for the llm_match change (tests mock the HTTP call, so nothing measures match quality).

## Gate record (build) — spec approved with Q1–Q5 as recommended
Inventory, referrers and migration table were produced by hand before moving anything; the migration followed the approved spec. **`icm-architect` (Restructure mode) was then run as a validation pass** (after the build, not before): `links.py` → `37 files, 29 links and inputs checked, 0 broken`. Its gaps, fixed in this unit: (1) contracts used bold bullets, so `links.py` did not check their inputs → rewritten with `## Inputs` / `## Process` / `## Outputs` / `## Check` and exact backticked paths; (2) three docs had no `# ` heading naming their job → added. Gap left as is, for the owner: the skill's convention is `_archive/`, the approved spec uses `_archive/` (same function; `links.py` would skip `_archive/`, not `_archive/`). Outside consumers of `CLAUDE.md` / `frontend/README.md` (other repos, scheduled jobs) were not confirmed by the owner beyond the memory notes and journals found. Advisor: not consulted (no open design choice; spec decided). /code-review: skipped — markdown/doc-only (global rule). Security: n/a.

| Req | Status | Evidence |
|---|---|---|
| R1 AGENTS.md ≤60 lines, routes only | MET | 41 lines; tables + links, no facts |
| R2 CLAUDE.md one line | MET | `@AGENTS.md` |
| R3 no loss | MET with 1 deliberate edit | 139/140 non-blank original lines present verbatim in `docs/*.md`; the 140th is `docs/architecture.md:26` where "see below" became a link to `testing-and-tooling.md` (its target moved) |
| R4 one home per fact | MET | see walk-test (e) |
| R5 contracts | MET | `docs/`, `specs/`, `reviews/` `CONTEXT.md` (inputs · job · output · check); no folders for absent stages |
| R6 live refs | MET | nothing with a referrer moved; `§6` anchor kept as note in `docs/decisions.md` header |
| R7 archive | MET | `git mv frontend/README.md archive/frontend-README.vite-template.md` (0 referrers) |
| R8 baseline | MET | see above |
| R9 walk-test | MET | below |
| R10 prompt-audit | MET | report + diff above, nothing applied; tag line written |
| R11 wiki | MET | note «Visão geral e operação» got section «Documentação no repo»; `push --dry-run` then `push` OK (1 sent, 0 conflicts); vault committed e278549 |
Constraint check: `git diff --name-only HEAD` = `CLAUDE.md`, `_archive/frontend-README.vite-template.md` (rename); untracked new = `.claude/prompt-audit.tag`, `AGENTS.md`, `docs/*`, `specs/CONTEXT.md`, `specs/icm-restructure.md`, `reviews/CONTEXT.md`, `reviews/icm-restructure.md`. No source, tests, build config, CI, `.env`, settings or `.mcp.json` touched.

### Walk-test (cold reader, files only)
- **(a) where am I / where to go:** `AGENTS.md` says single repo (Python backend + `frontend/` SPA). Task «reading lists / Komga» → table row → `docs/reading-lists.md`: AGENTS.md + 1 read. Task «Metron tagging» → `docs/decisions.md`: AGENTS.md + 1 read. Task «SPA change» → `docs/testing-and-tooling.md`: AGENTS.md + 1 read.
- **(b) folder contracts:** `docs/CONTEXT.md`, `specs/CONTEXT.md`, `reviews/CONTEXT.md` each give inputs, job, output, check. Code packages are routed by the AGENTS.md table only (Q3) — no contract file by design.
- **(c) status from disk:** `reviews/<name>.md` line 1 (`Iteration n/4 · PASS|FAIL`): `haiku-match-fallback`, `metron-libs`, `reading-list-filter-import` and this one comply; four older records open with a title and carry status in the body (documented in `reviews/CONTEXT.md`). Latest `§N`: BACKEND-JOURNAL.md §25, MIGRATION-JOURNAL.md §15. Gap noted, not a failure: the older records were not edited (Q2).
- **(d) links resolve:** script (scratchpad `walk.py`) checked 42 markdown links and backticked repo paths in `AGENTS.md`, the 3 `CONTEXT.md` and the 4 docs: 0 broken.
- **(e) one home per fact:** `AGENTS.md` repeats no fact from `docs/` (it lists the gate by name and links the commands). Known cross-doc disagreement left for a separate doc fix: `README.md` still documents `METRON_USER/METRON_PASS` (audit finding 6).

### Follow-up pass (user: "corrige isto tudo") — all items done
- `archive/` → `_archive/` (git mv; AGENTS.md, spec, review updated). `links.py` now skips it by convention.
- Journals: the two "see CLAUDE.md §6" pointers in `BACKEND-JOURNAL.md` now name `docs/decisions.md`.
- Old reviews: line 1 `Iteration n/a (pre-contract) · <status> · gaps open: …` on the 4 records; `reviews/CONTEXT.md` updated.
- Audit hunks 1–3 applied to `docs/decisions.md`, `docs/reading-lists.md`, `docs/testing-and-tooling.md` (7 original lines now deliberately differ from the old CLAUDE.md: R3 "verbatim" holds for 133/140 lines + 7 edited by the audit hunks and the architecture link).
- `README.md`: `METRON_USER/PASS` → `METRON_API_TOKEN` (+ `METRON_PROXY_URL` row).
- `.claude/settings.local.json`: `git rm --cached` + `.gitignore` entry; file untouched on disk, contents never read.
- `comic_search/llm_match.py`: structured output (`output_config.format` json_schema), prompt no longer asks for JSON, brace-slicing parser replaced by `json.loads`; range check and fail-closed kept. `tests/test_llm_match.py` updated (+1 case).
- Gate after: pytest **296 passed**; `npm run build` exit 0; `npm run lint` exit 0; `links.py` 36 files / 29 links, 0 broken; /code-review (medium): 0 important, 3 nits (unverified live against the API, strict parse hides stop_reason, mocked tests can't catch a rejected schema).
- NOT done: the llm_match **eval** (needs `ANTHROPIC_API_KEY` and your approval of the cost) and a live probe of the new request.
