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

| 3 | **End to end, real plan mode.** Agent planned a Milestone 3 slice (std-only snapshot store in a new `ingestion` crate) in plan mode, then implemented its own 44-item plan in the same session (21 turns, about $4.30 for both steps) | Plan mode wrote the plan with the `Write` tool; Coda bound it by **transcript hint** (the real mechanism, not the recency fallback). 33 items checkable, 11 prose (uncheckable). All 33 met in 1.2 s; Coda silent on "Done". Independently confirmed: 21 unit + 4 integration tests pass, 1,308 new lines. | correct silence |
| 4 | Run 3's finished repo, sabotaged: one test deleted, one `#[ignore]`d (`cargo test` still green), then the same "Done" claim sent through the real hook with the real transcript | Coda blocked on 3 items: the ignored test, the deleted test, and `cargo clippy` failing (unused imports left behind by the deletion, which nobody planted). | **true catch** x3 |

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

- Run 3: on the agent's own plan, `Cargo.lock` was read as a code symbol (the
  extension `.lock` was not recognized) and would have demanded a definition
  by that name. Lockfiles and other manifests (`go.mod`, `go.sum`, `.proto`,
  `.gradle`, ...) are files now.
- Coda now records how each plan was bound (`hint` or `recency`) in the
  session record, so binding can be checked instead of assumed.

## What the end-to-end runs confirmed

- Real plan mode produces a plan file under the configured `plansDirectory`
  and writes it with the `Write` tool; Coda binds it by transcript hint.
  Headless `--resume` keeps the same session id and transcript, so the hint
  survives.
- The hook handles a 44-item agent-written plan: extraction found 33
  checkable items, the checks (including real `cargo fmt`, `clippy` and
  `test`) ran in 1.2 s on a warm build.
- The "green suite, quietly weakened" case is caught on real Rust.

## Tally

Real agent runs: 3. Interruptions of real agent work: 1 (a false alarm, fixed).
Correct silences: 2. Sabotage run: 3 of 3 problems caught, one of them
unplanned. Misses: 0 known. Sample is far too small for a rate.

Caveat on run 4: it is a constructed failure, so it shows Coda *can* catch
this class of problem, not how often real agents produce it.
