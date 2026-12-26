Iteration 1/4 · PASS · gaps open: 0

# Gate record: faster library scan and reading lists (spec: `../specs/perf-scan-reading-lists.md`)

## Spec points
| Point | Result | Evidence |
|---|---|---|
| 1 `has_metadata` same bool / exception | MET | 952 tracked real files, identical on the server; fixtures in `tests/test_scan_perf.py` |
| 2 scan: same lookups, order, counts, errors | MET | same would-tag list on real data; order/stop-on-error tests |
| 3 reading-list JSON identical | MET | identical on the server and on the replica; `tests/test_reading_lists_perf.py` |
| 4 no new dependency, no change to writes | MET | stdlib only; the write paths are untouched |

Tests: 345 passed (Docker test image).
`/code-review medium`: no `important` findings. Accepted nit: a file replaced while its folder is being scanned can be
judged on its old content.

## Before / after, production server (12 cores, read-only, new code loaded in memory, warm cache)
| Operation | median | p90 | total of the runs | speed-up |
|---|---|---|---|---|
| `GET /api/reading-lists` | 376 → 49 ms | ~420 → ~60 ms | 7.8 → 1.0 s (20 requests) | 7.7x |
| `GET /api/reading-lists/{id}` | 377 → 33 ms | ~406 → ~38 ms | 7.6 → 0.7 s (20 requests) | 11x |
| library scan, 952 files | 11.0 → 1.9 s | 17.2 → 2.45 s | 181 s (15 scans) → 24 s (12 scans) | 5.8x |
| series grid (not changed) | ~90 → ~90 ms | ~145 ms | — | — |

Same server pinned to 2 cores (`taskset`): scan 9.9 → 0.95 s (10x), lists 348 → 41 ms, detail 370 → 32 ms.
Scan with the client page cache dropped: 23.4 → 6.8 s (3.4x; old runs 21–37 s).
Replica on this PC, 2 cores, local disk: lists 128 → 15 ms, detail 179 → 21 ms, scan 4.6 → 1.2 s.

## What was tried and dropped
- Listing reading-list folders in threads: no gain on the server for the index (50 → 48 ms), 3x slower on local disk.
- 16/32 scan threads: no better than 8. Warm on 12 cores, 8 threads are ~0.3 s slower than 1 (likely GIL contention),
  but cold they cut 12 → 7 s and on 2 cores 1.3 → 0.95 s, so they stay.

## Evidence files (`perf-scan-reading-lists/`)
`flame-{old,new}-*.html` flame graphs (replica). `replica.py`, `bench.py`, `flame.py` run old against new on a
replica built from a copy of the real data; `make_remote.py <tree> <rounds>` emits the read-only server run.
The data copies themselves are not in the repo.
