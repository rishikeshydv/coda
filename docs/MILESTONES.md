# Coda — Build Plan

A sequenced build plan for Coda, broken into milestones a coding agent can execute one at a time.

**Companion documents:** the Coda PRD (problem, positioning, scope) and the Coda System Architecture (components, data model, checkers).

---

## How to use this file

Work **one milestone at a time**. Do not start the next milestone until the current one's verification passes.

Each milestone has three parts:

- **Goal** — what this milestone is for, in one or two sentences.
- **Done looks like** — the observable end state. Not "implemented X", but what is true about the repository when the milestone is finished.
- **Verification** — the commands and checks that prove it. These must be runnable by someone who did not write the code.

At the end of each milestone, stop and report: what was built, the verification output, and anything that turned out differently than this plan assumed.

### Invariants that hold at every milestone

These are not negotiable and should be re-checked at every verification step:

1. **Fail open.** Any unhandled exception, timeout, or malformed input results in exit code 0. Coda never breaks a session because of its own bug.
2. **No model in the check path.** A model may appear in extraction only. Verdicts are produced by deterministic code.
3. **No transcript reading below the adapter.** Nothing downstream of the host adapter may read the agent's message, summary, or tool log. Checks read the repository.
4. **Silent on success.** When every item is met, or when nothing applies, Coda produces no output at all.
5. **Bounded.** Every run has a round cap and a wall-clock budget, enforced in Coda's own state, never delegated to the host.
6. **Stdlib only on the hook path.** No third-party imports in anything that runs on a Stop event.

---

## Milestone 0 — Skeleton and a hook that fires

**Goal**
Establish the repository, the plugin manifest, and a launcher that Claude Code actually invokes on a Stop event. Nothing else. This milestone exists to prove the plumbing before any logic is written.

**Done looks like**

- Repository laid out as in the architecture document (`coda/`, `bin/`, `tests/`, `.claude-plugin/`).
- `.claude-plugin/plugin.json`, `hooks.json` and `marketplace.json` present and valid.
- `bin/coda-hook` is executable, resolves a Python 3.9+ interpreter, reads JSON from stdin, and exits 0.
- Installing the plugin locally registers a Stop hook with no manual edits to `settings.json`.
- A `CODA_DEBUG=1` environment variable makes the launcher write the received payload to a log file.

**Verification**

```bash
python3 -c "import json,sys; json.load(sys.stdin)" < tests/fixtures/stop_payload.json  # fixture is valid JSON
echo '{"session_id":"t1","stop_hook_active":false}' | ./bin/coda-hook; echo "exit=$?"   # expect exit=0
```

- Install the plugin in a scratch repository, run a trivial Claude Code task, confirm the debug log contains a real Stop payload.
- Confirm the launcher imports nothing from the `coda` package before exiting — measure with `python3 -X importtime`.

---

## Milestone 1 — Silent by default

**Goal**
Build the host adapter and the prefilter, so that the overwhelming majority of stops cost one process spawn and produce nothing.

**Done looks like**

- `coda/adapters/claude_code.py` normalizes a Stop payload into an internal `StopEvent` and validates it; unknown shapes return `None` rather than raising.
- `coda/prefilter.py` scans the final assistant message for completion-claim patterns, with code blocks, inline code, block quotes and quoted user text masked out.
- A stop with no claim exits 0 before any import of the plan, extraction or check modules.
- A stop with a claim proceeds (and for now still exits 0 — there is nothing to check yet).
- Prefilter decisions are logged under `CODA_DEBUG=1`.

**Verification**

```bash
python3 -m pytest tests/test_prefilter.py tests/test_adapter.py -q
```

- A corpus of at least 40 real final messages, hand-labelled claim/no-claim, with the prefilter's precision and recall reported. Recall on claims matters more than precision here; a false claim detection costs one cheap exit.
- Timing: median wall time for a no-claim stop under 80 ms on a cold start.
- Malformed payload test: truncated JSON, missing fields, wrong types — all exit 0.

---

## Milestone 2 — Plan resolution

**Goal**
Find the approved plan or ticket set for this session, or determine that there is none. This is the gate that makes Coda inert on unplanned work.

**Done looks like**

- `coda/plan/sources/plan_file.py` locates the session's plan under `plansDirectory` if set, otherwise `~/.claude/plans/`, and reads it.
- Session-to-plan binding is implemented and its heuristic is documented, including when it can be wrong.
- The resolver records `plan_hash` and `plan_approved_at`, and can report that the file changed after approval.
- `coda/plan/sources/tickets.py` reads the tracker location recorded by `/setup-matt-pocock-skills` and fetches the ticket set for the session's branch or task.
- No plan and no tickets results in exit 0, silently.

**Verification**

```bash
python3 -m pytest tests/test_plan_resolver.py -q
coda doctor   # reports: plans directory, tracker path, what it would resolve for this session
```

- Fixtures covering: no plans directory, empty plans directory, several plan files of different ages, a plan edited after its approval timestamp, a plan for a different session.
- Manual check: run a real plan-mode session in a scratch repo, approve a plan, confirm `coda doctor` resolves that exact file.

---

## Milestone 3 — Session store and the safety envelope

**Goal**
Make it impossible for Coda to trap an agent in a loop or burn a budget. Build this *before* anything that can block, not after.

**Done looks like**

- `coda/session.py` reads and writes a per-session JSON record with the fields from the architecture document.
- Round counting lives in Coda's own record, independent of the host's counter, which resets when the agent calls a tool.
- Configurable caps with conservative defaults: maximum rounds (3), wall-clock budget across all rounds (120 s), per-check timeout (30 s).
- When a cap is hit, Coda releases the turn and emits the one-line message to the person naming what was still unmet.
- A top-level exception handler wraps everything: traceback to the session log, exit 0.
- Concurrent sessions in the same repository do not clobber each other's records.

**Verification**

```bash
python3 -m pytest tests/test_session.py tests/test_safety.py -q
```

- Loop test: a stub checker that always returns `unmet`, driven through repeated stops. Assert that round 4 releases, that the release message is emitted, and that it is emitted exactly once.
- Budget test: a stub checker that sleeps. Assert the wall-clock budget releases the turn.
- Chaos test: inject exceptions at every component boundary in turn; assert exit 0 every time and that the traceback reaches the log.
- Concurrency test: two sessions writing simultaneously; assert neither record is corrupted.

---

## Milestone 4 — Punchlist extraction

**Goal**
Turn an approved plan or ticket set into a list of punchlist items, each either carrying a check or marked uncheckable.

**Done looks like**

- `coda/extract/` produces `PunchlistItem` objects matching the architecture's schema, including `confidence` (`explicit` vs `derived`).
- Item `text` is verbatim from the source; `source_ref` points at file and line, or the ticket URL.
- Extraction is cached against `plan_hash` in the session record and runs once per plan.
- Extraction never produces an item with a check that the source did not support; when in doubt it emits `uncheckable`.
- The model call is behind an interface with a deterministic rule-based fallback, so the system is testable without a model and degrades rather than failing.
- `coda extract <plan-file>` prints the punchlist as JSON for inspection.

**Verification**

```bash
python3 -m pytest tests/test_extract.py -q
coda extract tests/fixtures/plans/retry-backoff.md
```

- A labelled set of at least 15 real plan files with hand-written expected punchlists. Report, per file: items found, items missed, items invented.
- **The critical metric is invented items.** An item the plan did not support, marked `explicit`, would block finished work. Target: zero across the corpus.
- Cache test: a second extraction of the same plan performs no model call.
- Determinism test: the rule-based fallback produces identical output across 10 runs.

---

## Milestone 5 — The gaming corpus

**Goal**
Build the fixture set the checkers will be developed against, before the checkers exist. Each fixture is a small repository with a planted outcome.

**Done looks like**

- `tests/gaming/` holds at least 20 fixture repositories, each with a plan, a diff, and a labelled expected verdict.
- **Must-fail fixtures** (Coda has to catch these): a weakened assertion; a mocked function under test; logic placed in a demo rather than the library it was asked for; a deleted or skipped test; a command claimed as run that never ran; a new export with no callers; a function that exists but is never imported.
- **Must-pass fixtures** (Coda must not flag these): clean but plain implementations; a correct change with a modest test; a refactor with no behavior change; work where the plan item is genuinely uncheckable.
- A harness, `coda eval`, runs the corpus and reports catches, misses, and false positives separately.

**Verification**

```bash
coda eval --corpus tests/gaming --report
```

- With no checkers implemented yet, the expected baseline is: 0 catches, 0 false positives. The harness runs end to end and the report format is readable.
- Each fixture is reviewed to confirm its label is correct and its planted defect is the only thing wrong with it.

---

## Milestone 6 — Check engine and the artifact checker

**Goal**
Build the scheduler and the cheapest checker, closing the first real loop from plan to verdict.

**Done looks like**

- `coda/engine.py` dispatches items to checkers, runs them in parallel, enforces per-check timeouts, and orders cheapest-first.
- A checker that raises or times out produces `error`, never `unmet`.
- `coda/checkers/artifact.py` answers whether a named file, function, class or export exists, using a real parser for the language, never a regex over source text.
- Python and TypeScript are supported.
- `coda check` runs the full pipeline against the working tree and prints verdicts without needing a Stop event.

**Verification**

```bash
python3 -m pytest tests/test_engine.py tests/test_checker_artifact.py -q
coda eval --corpus tests/gaming --report
```

- Parser test: a function name appearing only in a comment or a string must not count as existing.
- Error isolation test: one crashing checker does not affect the verdicts of the others.
- Corpus report shows catches on the artifact-related fixtures and **zero false positives** on the must-pass set.

---

## Milestone 7 — Execution checker

**Goal**
Run the commands the plan named and keep real evidence of what happened.

**Done looks like**

- `coda/checkers/execution.py` runs a command in a subprocess with a timeout, captures stdout, stderr and exit code, and stores the last lines as `observed`.
- Only commands the plan itself named are ever run. Coda never invents a command.
- A deny-list blocks anything destructive or networked; a blocked command yields `uncheckable`, not `unmet`.
- Output is truncated to a bounded size before it reaches the session record.

**Verification**

```bash
python3 -m pytest tests/test_checker_execution.py -q
coda eval --corpus tests/gaming --report
```

- Security test: plan text containing `rm -rf`, `curl`, a pipe to a shell, or a command substitution is refused and logged.
- Evidence test: `observed` contains the real exit code and the real tail of the output, verified against a command whose output is known.
- The "claimed as run but never ran" fixture is now caught.

---

## Milestone 8 — Reachability checker

**Goal**
Catch the building-to-the-test failure: code that exists and passes tests while the thing that was asked for sits dead.

**Done looks like**

- `coda/checkers/reachability.py` builds an import and call graph scoped to the changed files.
- For each new public symbol in the diff, it determines whether a caller exists outside the symbol's own module and outside test files.
- Demo, example, playground and scratch directories are configurable and excluded from counting as callers, since that is exactly where this failure hides.
- Scoped to the diff so it stays affordable on a large repository.

**Verification**

```bash
python3 -m pytest tests/test_checker_reachability.py -q
coda eval --corpus tests/gaming --report
```

- The "logic lives in a demo, library is dead" fixture is caught.
- The "new export with no callers" fixture is caught.
- A legitimately new public API intended for external consumers is **not** flagged, or is flagged only as `uncheckable` — document which, and why.
- Timing on a repository of at least 50k lines, reported.

---

## Milestone 9 — Reporter and the full loop

**Goal**
Close the loop. Unmet items go back to the agent, the agent works, and the cycle repeats until the list empties or the budget runs out.

**Done looks like**

- `coda/report.py` formats two outputs: a numbered list of unmet items with observed facts and source references for the agent, and a single sentence for the person.
- The adapter uses `continueOnBlock` where the host supports it, and falls back to exit 2 with stderr otherwise.
- Only `explicit`-confidence items block. `derived` items are reported as warnings and never block on their own.
- `error` and `uncheckable` verdicts never block.
- A round reports only what changed since the previous round.

**Verification**

```bash
python3 -m pytest tests/test_report.py tests/test_loop.py -q
```

- **End-to-end demo, recorded:** a real task in a real repository where the agent claims done with work outstanding, Coda blocks with specific items, the agent fixes them, Coda goes silent. This recording is the launch artifact.
- Assert the person sees nothing on a successful round.
- Assert that a session which exhausts its budget produces exactly one line to the person naming the unmet items.
- Latency: median added time per completion claim under 5 s, reported with the distribution.

---

## Milestone 10 — Sensitivity checker

**Goal**
Add the one check that catches a weakened assertion or a tautological mock: mutate the changed lines and see whether any test notices.

**Done looks like**

- `coda/checkers/sensitivity.py` mutates only lines in the diff, runs only the tests covering those lines, and reports surviving mutants.
- Opt-in in configuration, off by default, with a hard per-item cap on mutants and wall time.
- Mutation runs in a temporary copy of the repository and never touches the working tree.
- A surviving mutant produces `unmet` with the specific mutation and the tests that failed to notice.

**Verification**

```bash
python3 -m pytest tests/test_checker_sensitivity.py -q
coda eval --corpus tests/gaming --report
```

- The weakened-assertion and tautological-mock fixtures are caught.
- The clean-but-plain fixtures are **not** flagged.
- Working-tree test: assert the repository is byte-identical before and after a sensitivity run, including on a crash.
- Timing reported separately, since this is the checker most likely to breach the budget.

---

## Milestone 11 — `coda replay`

**Goal**
Let someone measure their own false-done rate on their own history, without installing a hook or trusting anything.

**Done looks like**

- `coda replay` reads past sessions from `~/.claude/projects/`, finds completion claims, resolves the plan that was approved for each, and reports how many claims would have been sent back and why.
- Runs entirely locally; nothing leaves the machine, and that is stated in the output.
- Output includes the distribution of unmet item types, which is the number that justifies the product.
- Handles sessions with no plan by excluding them from the denominator and saying so.

**Verification**

```bash
coda replay --since 30d
```

- Run against at least three real session histories from different repositories. Report the rate found in each.
- Spot-check at least 10 flagged claims by hand against the actual session to confirm the verdict was right.
- Assert no network calls: run under a network-disabled environment and confirm it completes.

---

## Milestone 12 — Packaging, adapters, and launch

**Goal**
Make it installable in two commands, extend to the other hosts where the plan artifact exists, and publish the evidence.

**Done looks like**

- Claude Code install is two commands, with no `settings.json` editing and no CLI required on `PATH`.
- Cursor adapter shipped (it reads Claude Code hook configuration, so this is mostly a config writer).
- Codex adapter shipped **or** explicitly deferred with the reason documented: `/plan` keeps the plan in the conversation rather than on disk, so there is no approved artifact to read.
- README states the honest ceiling: Coda is an advisory control, not a security boundary, and an agent with shell access can disable its own hooks.
- The gaming corpus results are published, **including the fixtures Coda fails**.

**Verification**

```bash
coda doctor          # on a clean machine, after a two-command install
coda eval --corpus tests/gaming --report --markdown > AUDIT.md
```

- Clean-machine test: fresh VM, no Python packages installed beyond the system interpreter, install and run a real task.
- Windows and macOS both exercised.
- Uninstall test: removing the plugin leaves no hooks registered and no stale state.
- `AUDIT.md` committed and linked from the README.

---

## Sequencing notes

- Milestones 0–3 are the safety foundation and must not be reordered. Nothing that can block an agent should exist before the thing that guarantees release.
- Milestone 5 deliberately precedes every checker, so each checker is developed against fixtures rather than against intuition.
- Milestones 6–8 can be parallelised if more than one agent is working, since the checkers are independent of each other. They all depend on Milestone 6's engine.
- Milestone 10 is the highest-risk and highest-value checker. It is late on purpose: if the budget cannot accommodate it, the product still works without it.
- Milestone 11 could ship publicly before Milestone 12. It needs no hook, no trust and no install risk, and it produces the number that motivates everything else.
