# specs/ — contract

One job: turn a task into `specs/<name>.md` (kebab-case) that a builder can implement and a gate can check.

## Inputs
- Working (this run): the task as the user states it
- Reference (every run): `../AGENTS.md`
- Reference (every run): `../docs/CONTEXT.md` (then the one doc for the area)
- Reference (every run): `../BACKEND-JOURNAL.md` (last `§N` only)

Do NOT load: other units' specs, unless one is cited as the precedent.

## Process
1. Write objective, numbered requirements each with a `verify:` command, edge cases, and a definition of done that names the gate. The step-0 receipt goes on top.
2. Get it approved before building. Finished specs stay: tests, journals and docs cite them.

## Outputs
- `<name>.md` -> `specs/`

## Check
A person approves the spec; every requirement has a `verify:`; the gate it names is runnable as written; `../reviews/<name>.md` exists once the build starts.
