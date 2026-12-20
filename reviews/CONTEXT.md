# reviews/ — contract

One job: record the gate result of one unit of work in `reviews/<name>.md`.

## Inputs
- Working (this run): `../specs/CONTEXT.md` (the spec for `<name>` lives next to it as `../specs/<name>.md`)
- Reference (every run): `../docs/testing-and-tooling.md` (the gate commands)

Do NOT load: other units' reviews, unless one is cited as the precedent.

## Process
1. Walk the spec requirement by requirement: MET or FAILED with evidence.
2. Paste the build/test/lint results (before and after when the spec asks).
3. Rewrite line 1 on every gate run: `Iteration <n>/4 · PASS|FAIL|PENDING · gaps open: <k>`. Stop at 4 iterations.

## Outputs
- `<name>.md` -> `reviews/`

Records written before this contract (`app-findings-fix`, `cf-challenge-solver`, `metron-async-refresh`, `rss-monitoring`) carry `Iteration n/a (pre-contract)` on line 1 and their result in the body.

## Check
A reader gets a unit's status from line 1 alone; a PASS lists no open gap.
