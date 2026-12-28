# Using Coda

What you will see, the commands, the settings, time limits and shadow mode.

## What you will see

Coda runs after every agent turn, so it tells *you* what it did each time. It
never tells the agent anything unless it blocks.

* **While it runs**, Claude Code (and Codex) show the spinner label "Coda:
  checking whether the work is done...".
* **When it finishes**, a few plain sentences appear in the terminal, shown to
  you only. Claude Code prints each line after "Stop says:".

After a turn where the agent did not say it was done:

```
Coda: the agent didn't say it was done, so there was nothing to check.
```

After a claim that was checked, a table with one row per plan item, numbered the
way the plan numbers them:

```
Coda checked the work against the plan (47s).
  #  What the plan asked                                    Status         How
  1  Write config.py, database.py, models.py                Done           checked
  2  Write schemas.py with validation constraints           Done           checked
  3  Tables created at startup via Base.metadata.create_all Couldn't tell  -
     -> looks missing (Base.metadata.create_all isn't defined in main.py);
        not confirmed
  4  uv run ruff check . && uv run ruff format --check      Done           checked
  5  TodoCreate: title is 1-200 characters                  Done           Claude
     -> schemas.py:12 has Field(min_length=1, max_length=200)
  6  Commit subjects are imperative                         n/a            Claude
4 of 5 done, 1 couldn't be told, 1 not applicable.
```

| Column | Means |
|---|---|
| `#` | The plan's own number for the item (`2.1` is the first item under "Phase 2"). If the plan has none, or they clash, items are numbered 1, 2, 3. |
| `Status` | `Done`, `Not done`, `Couldn't tell`, or `n/a` (an instruction, not something to check). |
| `How` | `checked`: Coda proved it (a file exists, a test passed, a command ran). `Claude`: Claude read the code and quoted the line. `-`: nobody could tell. |
| `->` line | The reason, only when a row is not plainly done. |

If a later claim in the same session changes nothing, you get one line instead
of the table again: "Coda checked again (31s): nothing changed since the last
check."

Coda runs the plan's commands itself, including chains such as `uv run ruff
check . && uv run mypy src` and local servers (`uvicorn ...`, then a request
to the address the plan names), but only for a plan you approved in plan mode.
Tickets and plans Coda only guessed keep the old rule: they are shown as
"couldn't tell" with the reason. A server is always stopped afterwards, and one
already running on that port is never touched.

Other turns: `Coda: you're still planning, so there's nothing to check yet`,
`Coda: the agent said it was done, but there is no approved plan or ticket`,
`Coda sent the agent back. Still not done: ...`, `Coda stopped checking because
it reached 3 rounds`, and `Coda hit an internal problem and skipped this check`.
`coda log` keeps the same table for every claim.

A hook cannot print live progress while it works, so the spinner label and the
closing lines are the whole timeline. Set `"telemetry": "claims"` to hear only
about claims, or `"off"` for no extra lines (blocks and releases are always
shown). Shadow mode stays silent. `coda doctor` shows the setting. See
[docs/adr/0005](adr/0005-coda-tells-the-person-what-it-did-after-every-turn.md).

## Commands

| Command | What it does |
|---|---|
| `coda doctor` | Show the mode, languages, time limits, plans directory, tracker and what resolves for a session |
| `coda extract PLAN.md` | Print a plan's punchlist as JSON |
| `coda check [--plan PLAN.md] [--sensitivity]` | Run the checks on the working tree, no hook needed |
| `coda log [--home DIR]` | Show, per session, which plan was found, what each "done" claim was checked against, and what Coda did about it |
| `coda eval --corpus tests/gaming --report [--markdown]` | Run the gaming corpus |
| `coda replay --since 30d [--details]` | Measure your own false-done rate on past sessions, locally |
| `coda install` / `uninstall [--host cursor\|codex] [--project DIR \| --user]` | Register or remove the hook for Cursor or Codex |
| `coda purge --yes` | Delete Coda's state directory |

## Configuration

Optional `.coda.json` in the repository root (all keys optional):

```json
{
  "max_rounds": 3,
  "budget_seconds": 120,
  "check_timeout": 30,
  "timeouts": {"cargo": 900, "go": 300},
  "sensitivity": false,
  "demo_dirs": ["demo", "examples", "playground"],
  "public_api": ["slugify"],
  "tracker": ".scratch/issues",
  "block_mode": "json",
  "mode": "enforce",
  "test_command": ["make", "test"],
  "judge": "auto",
  "judge_model": "claude-haiku-5-5",
  "telemetry": "all"
}
```

Environment overrides: `CODA_MAX_ROUNDS`, `CODA_BUDGET_SECONDS`,
`CODA_CHECK_TIMEOUT`, `CODA_SENSITIVITY`, `CODA_BLOCK_MODE`, `CODA_MODE`,
`CODA_JUDGE`, `CODA_JUDGE_MODEL`, `CODA_TELEMETRY`, `CODA_HOME`
(state, default `~/.coda`), `CODA_DEBUG=1` (log what the hook saw and decided
to `$CODA_HOME/debug.log`).

## Time limits

Builds and test runs take very different amounts of time, so limits depend on
the tool the plan's command starts with, not one global number:

| Tool | Limit per check |
|---|---|
| `cargo`, `rustc`, `mvn`, `gradle` | 600 s |
| `go`, `make`, `tox`, `nox`, `golangci-lint` | 300 s |
| `npm`, `pnpm`, `yarn`, `tsc`, `jest`, `vitest` | 180 s |
| `pytest`, `mypy`, `uv`, `poetry`, `python`/`python3` (scripts) | 120 s |
| everything else | 30 s |

These are ceilings, not expectations: a fast run still finishes fast. The
session budget (default 120 s) grows to rounds x the slowest tool the plan
names, so a plan that says `cargo test` is not cut off after one round. Both
can be set in `.coda.json` (`"timeouts": {"cargo": 900}`, `"budget_seconds"`);
an explicit budget is never scaled. `coda doctor` shows what applies to your
repository.

## Shadow mode: try it before you trust it

Set `"mode": "shadow"` in a project's `.coda.json` (or `CODA_MODE=shadow`) and
Coda runs every check on every "done" claim, but **prints nothing, blocks
nothing, and changes no counters**. It only records what it would have done.
Read the record afterwards:

```
coda log
  shadow: nothing was sent to the agent; Coda would have blocked 2 of 5 checked claims
  14:02:11  claim -> would BLOCK (shadow)   26 items (21 met, 5 unmet) in 0.5s
      [p12] Add `RepositoryGraph::view` ...
          artifact: no definition of ...
```

Judge each would-block yourself. If they are right, switch to `enforce` (the
default). If one is wrong, you found a false alarm without it costing an agent
a turn budget; please report it. Shadow mode records "would block" only:
there is no "would release", because a release exists only because an agent
keeps answering blocks, and in shadow mode it never sees one.
