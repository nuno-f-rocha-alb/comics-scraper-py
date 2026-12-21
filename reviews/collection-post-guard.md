Iteration 1/4 · PASS · gaps open: 0

Context: see specs/collection-post-guard.md (step-0 receipt). Advisor: skipped — session on Sonnet, change is two guards with a pinned repro.

| # | Requirement | Result | Evidence |
|---|---|---|---|
| 1 | repro: range post not accepted as #1 | MET | `test_range_post_is_not_issue_one` red before (`DID NOT RAISE`, returned `#1 – 8 (2015)`), green after |
| 2 | `is_collection_post` + worker skips | MET | 8 parametrised cases + `test_single_issue_post_still_wins_over_a_range_post` |
| 3 | `unwrap_download` refuses ≥2 comic archives; job fails, not retried, staging empty | MET | `test_zip_with_several_comics_is_refused`, `test_worker_refuses_a_pack_zip_and_leaves_nothing_behind` |
| 4 | single issues unaffected | MET | `test_single_comic_zips_still_unwrap` + the existing zip/install suites |

Gate: `docker run … pytest -q -p no:cacheprovider` → 312 passed. `/code-review` high: 1 nit, 1 pre-existing (see journal §42). Live-verify: the real
archive (N:\Comics\Marvel\X-Men '92 (2015)\…#001 (2015).cbz) lists 13 nested .cbr/.cbz + ComicInfo/MetronInfo → `unwrap_download` rule matches it (≥2).
