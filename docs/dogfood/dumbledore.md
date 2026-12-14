# Dogfooding Coda on Dumbledore

Every time Coda interrupts (or should have), it is logged here and
classified, so the false-alarm rate is measured rather than felt. The
Dumbledore project itself is not touched: runs use a copy.

Classification: **true catch** (agent really had not finished), **false
alarm** (agent was right, Coda was wrong), **harmless** (noise that cost
nothing), **miss** (agent had not finished and Coda stayed silent).

Setup for every run: a copy of the Dumbledore repo in `/tmp`, a real headless
`claude -p` session with `--plugin-dir` pointing at this checkout, Coda state
in a scratch directory, `CODA_DEBUG=1`. Plans were written by hand in the
form Coda can read (paths, names, exact commands). The plan file's timestamp
is set slightly in the future so recency binding applies, because headless
runs have no plan mode; that part of binding is not exercised.

| # | Plan | What happened | Class |
|---|---|---|---|
| 1 | Milestone 2 slice: Cargo workspace plus three crates, `health()` wired into `main`, fmt/test/clippy (9 items) | Agent built everything, said "Done". Coda ran real `cargo fmt/test/clippy`, all items met, silent. | correct silence |
| 2 | Milestone 2 part 2: three more crates, rustfmt/deny/CI/docker-compose/docs, `LogLevel` (14 items) | Coda blocked three times on one item: it demanded `log_level` be *defined*, but `log_level` was an existing field named only as context ("parsing the `log_level` setting"). The agent had done all 14 steps correctly and argued with the hook until it hit its turn limit (about $3.45 of usage). | **false alarm** |

## What was fixed because of it

- Run 2: extraction treated every code name in a bullet as something to
  create. Now only the first name, and later names the sentence introduces
  ("with a `from_env()` constructor", "into `Client.send`"), are
  deliverables. Both real plans are regression fixtures in
  `tests/fixtures/plans/`.
- Run 2: Coda could not see struct fields at all, in Rust or Go. It can now
  (`Struct.field`), so a plan that does say "add field `x`" is checkable.

## Observed weaknesses not yet fixed

- "Create `Cargo.toml` as a workspace whose members are..." only checks that
  the file exists, not what is in it. The same for "its own `Cargo.toml`":
  the check looks at the repository root, not the new crate's directory.
- Items such as "CI runs formatting, clippy and tests" or "docker-compose
  covers the graph store, database and artifact storage" are checked for the
  file's existence only; their content is unverified.
- A blocked agent can burn its whole turn budget arguing with a wrong block.
  Three rounds is the cap, but the cost of those rounds is real. Shadow mode
  (log, do not block) would make early runs safe; it does not exist yet.

## Tally

Runs: 2. Interruptions: 1 (0 true catches, 1 false alarm). Silences that were
correct: 1. Misses: 0 known.
