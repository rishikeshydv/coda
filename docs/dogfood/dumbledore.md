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

| 5 | **End to end, Milestone 4 (knowledge graph).** Agent planned a 26-item slice in plan mode, then implemented it (26 turns; about $7.20 for both steps) | Plan found by transcript hint. Coda blocked the first "Done" on 5 of 26 items. The agent checked each and pushed back on all five. I verified its claims against the code: every one was right. | **5 false alarms**, 0 true catches |

Run 6 (installed plugin and shadow mode, no model-written code to judge):
a fresh clone of the pushed branch was added as a marketplace and installed at
`local` scope in a scratch project, with no `--plugin-dir`, so the hook could
only come from the installed copy. In a real `claude -p` session, **shadow
mode** detected the claim, produced no output (exit 0) and the agent saw
nothing, while `coda log` recorded "would BLOCK (shadow)" with three unmet
items ($0.42). **Enforce mode** blocked twice, the person saw "Stop says:
Coda sent the agent back: 3 plan items still unmet.", and the second block
correctly said "unchanged since last round" ($0.21). Uninstall and marketplace
removal left the plugin registry byte-identical to its state before the test.
The sabotaged Milestone 4 copy (one test deleted, one `#[ignore]`d), replayed
through the real hook: enforce blocked on the ignored test, a `cargo fmt` diff
and a failing `cargo clippy`; shadow printed nothing and logged the same three
as would-blocks. Limit seen: the deleted test shares a bullet with the ignored
one, and a bullet listing several names is held to its first, so the deletion
itself was not flagged; its side effects (unused imports, failing clippy) were.

Run 5's five false alarms, and the cause of each:

1. `GraphError::UnknownRevision` "no caller outside its own file": it is an enum
   variant, built in the file that defines it, as variants always are.
2. `RepositoryGraph::view` "not defined in query.rs": the bullet's real subject was
   `RevisionView<'a>`, which Coda did not recognize because of the `<'a>`; it
   picked a name that was only mentioned.
3. `RevisionView::incoming` "no caller": only tests call it. The third time
   this "needs a caller" rule blocked correct work.
4. "Add to lib.rs the crate doc comment saying `RepositoryGraph` holds the
   graph": the item asks for a sentence, but Coda demanded a definition in
   lib.rs, ignoring that `pub use` re-exports it there.
5. `BASE_COMMIT` "no caller inside tests/repository_graph.rs": used 12 times,
   but Coda ignores test files as callers even when the plan names one.

After the fixes below, the same claim, repo, plan and transcript replayed
through the real hook: silent (25 met, 1 advisory note).

## How to run a project in shadow mode

Every false block so far cost an agent most of a turn budget. For the first
real milestones of a project, run Coda in shadow mode instead:

1. In the project's `.coda.json` add `{"mode": "shadow"}` (or export
   `CODA_MODE=shadow`). Nothing else changes: same plan, same hook.
2. Work normally. The agent never sees Coda and nothing is printed.
3. Afterwards run `coda log`. Each "done" claim shows what Coda checked and,
   if it would have blocked, which items and why.
4. Judge each would-block by hand and add it to the table below as a **true
   catch** or a **false alarm**. Switch to `"mode": "enforce"` when the
   false-alarm count over a few real milestones is acceptable.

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

- Run 5, policy: "nothing calls this" now blocks only when the plan asks for
  use ("wire X into Y", "use X in Z"); for a plain "add X" it is an advisory
  note (status `advisory`). `strict_reachability` restores blocking. Seven of
  the dead-code corpus fixtures moved from "must block" to "must warn, not
  block", and the audit says so.
- Run 5, extraction: generic names (`RevisionView<'a>`) are recognized;
  a bullet that lists more than four names is held to its first name;
  standard-library names (`Display`, `Error`, `Self::default`) are context;
  documentation items check the file only; a bare `lib.rs` defers to the full
  path in the same bullet.
- Run 5, readers: Rust enum variants and `pub use` re-exports are
  declarations; reachability skips variants and fields; an explicitly named
  test file counts as the place a use must be.
- Run 5, a bug I introduced the same hour: the new re-export handler read
  `+ use<'a>` (Rust 2024 precise capturing, in the agent's own code) as a
  `use ...;` statement and lost track of braces. Found by replaying the real
  claim; fixed and tested.
- A launcher test was reading my real `~/.claude/plans`; it is isolated now.
- New: `coda log` and a per-session audit trail (this log's raw material).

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

Real agent runs: 4. Interruptions of real agent work: 2 (both entirely false
alarms: 1 + 5 items), both fixed at the root and replayed clean. Correct
silences: 2. Sabotage run: 3 of 3 problems caught, one of them unplanned.
Misses: 0 known. Sample is far too small for a rate, and the pattern is
worth saying plainly: so far every time Coda blocked a real agent, the agent
was right and Coda was wrong. What the runs have shown is that Coda is safe
on honest work only after each run's false alarms are fixed; the next real
plan may still hold one.

Caveat on run 4: it is a constructed failure, so it shows Coda *can* catch
this class of problem, not how often real agents produce it.
