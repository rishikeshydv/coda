# Changelog

All notable changes to Coda are listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims
to follow [Semantic Versioning](https://semver.org/). This file is written by
hand.

## [Unreleased]

## [0.5.0] - 2026-12-21

### Added

- The summary after a claim is now a table: one row per plan item, numbered
  the way the plan numbers them, with `Done`, `Not done`, `Couldn't tell` or
  `n/a`, and how Coda knows (`checked` or `Claude`). A second claim that
  changes nothing shows one line instead of the table again.
- Claude now reads the real code, not just the diff, to verify plan items:
  from a cleaned snapshot of the working tree (secrets and large or binary
  files left out), read and search tools only, with a quoted line that Coda
  checks is really in the file. A quote that is not found counts as "couldn't
  tell". See `docs/adr/0007`.
- Coda runs the plan's chained commands (`&&`, `;`, `|`) and local servers
  itself, for a plan you approved in plan mode. A server is probed at the
  address the plan names and always stopped; a port already in use is left
  alone. Tickets and guessed plans keep the old refusal.
- `coda review` lists what Claude said, records whether you found each read
  right or wrong, and reports the mistake rate. Nothing relies on it yet.
- The session history now records, per item, what Claude said and whether its
  quote was found.

### Changed

- Claude can withdraw a block that Coda only inferred from the code (a file
  or function it could not find) when it quotes a line that proves otherwise.
  It still cannot create a block or overrule a failed command or test.
- Tests no longer call the real `claude` by accident.

## [0.4.0] - 2026-12-19

### Added

- Coda can use the coding agent you already have as its judge. With the
  default `"judge": "auto"`, prose criteria that no check can verify are read
  by Claude through `claude -p` and your existing login, with no API key. It
  runs slimmed down (Haiku, no tools, hooks disabled), took 2 to 5 seconds in
  testing, and is advisory only. Set `"judge": "off"` to turn it off, or
  `"claude"` / `"api"` to choose. If it cannot ask, you get a plain sentence
  saying why. See `docs/adr/0006`.
- The summary after a claim now reads like a person wrote it: what was
  confirmed (named in the plan's own words), what looks off but is only
  inferred, what could not be verified and why, what has nothing to look up,
  and what Claude thought. `coda log` shows the same text.

### Changed

- The old one-line "checked N items, all met" was wrong whenever an item was
  unmet or failed to run. It is gone. "Coda sent the agent back" now names the
  items instead of counting them.

### Fixed

- Commands that start a server (`uvicorn`, `--reload`, `npm start`, `flask
  run`, `docker compose up`, ...) are never run as checks. One had run until
  its time limit, 108 seconds, and been reported as a failure.

## [0.3.0] - 2026-12-18

### Added

- Coda now tells you what it did after every turn: a spinner label while the
  hook runs ("Coda: checking whether the work is done...") and one closing
  line, shown to you only (Claude Code prints it as "Stop says: ..."), such as
  "Coda: checked 4 items, all met in 0.4s." or "no completion claim this
  turn". Set `telemetry` to `all` (default), `claims` or `off`. Shadow mode
  stays silent. Also registered for Codex and Cursor. See `docs/adr/0005`.

### Fixed

- **Monorepos.** When the agent worked in a package folder, Coda looked for
  every file the plan named relative to that folder, so files named from the
  repository root were reported missing. In the author's first real session
  all 10 blocks were this. Checks now run against the repository root, a path
  named loosely (a bare file name, or relative to a package) is found by its
  ending, `make` falls back to the root Makefile, and `.coda.json` and ticket
  files are found from a subfolder.
- A plan sentence that says to ask first ("ask before running `make test`",
  "only if needed, run ...") is no longer treated as a command to run. It had
  run a 270-second test suite twice.

## [0.2.1] - 2026-12-17

### Fixed

- A small Python project with `pytest.ini` and a `tests/` folder but no
  `pyproject.toml`, `setup.py` or `requirements.txt` was not recognised, so
  a "the suite is green" criterion was silently skipped. Found by running
  Coda in a real session. Such projects now get `python3 -m pytest -q`.

## [0.2.0] - 2026-12-17

### Added

- An opt-in model judge (`"judge": true` plus an Anthropic API key from the
  environment or a `.env`): for criteria no check can verify, a model gives an
  advisory opinion on the diff. It can never block; the person gets one line
  and `coda log` shows it. Files that look like secrets are never sent. See
  `docs/adr/0003`.
- "The suite is green" / "tests pass" criteria now run the project's own test
  command (`test_command`, else `make test`, else the language's runner). If
  the tests cannot start, the item is uncheckable, not unmet.
- Codex support: `coda install --host codex [--user | --project DIR]` writes
  Codex's `hooks.json`; plan mode is read from the hook payload's
  `permission_mode` (also used for Claude Code); ticket references are read
  from Codex session files. Not yet run against a live Codex; Codex must
  trust the hook in `/hooks`.
- Coda binds to the tickets a session was actually handed: ticket files the
  person named (`/implement .scratch/x/issues/03-y.md`, or a whole feature
  folder), ones the session wrote, and issue text shown by `gh issue view`,
  instead of guessing from the branch name. A ticket whose Status says done,
  delivered, resolved, closed, superseded or decided (plain or in bold) is not
  open.
- `python3 scripts/verify.py --task tasks/X.md`: the one command an agent
  runs on itself to learn whether a task is done. It prints `UNMET` lines with
  evidence and ends in `RESULT: DONE` or `RESULT: NOT DONE`. Coda starts no
  agent; `AGENTS.md` is the full procedure for any agent pointed at the
  repository (Claude Code, Codex, Cursor, Aider, others).
- A mascot (a border collie holding a checklist), shown at the top of the
  README, at `docs/assets/coda-mascot.png`.
- `tasks/`: a task format a coding agent can finish without help, written in
  the form Coda itself checks, with a template and one example task.
- `scripts/verify.py`: one command that runs the tests, the Markdown link
  check and `claude plugin validate`, so "done" means one thing.

### Changed

- Docs corrected: the README's **Adding a language** now lists every file a new
  language touches (it claimed one module was enough), the example task says
  the same and asks for a test for each list edit, the glossary defines **Task**
  and **Self-check**, and the first-run write-up is now
  `docs/dogfood/first-agent-run.md`.

### Fixed

- Coda no longer checks a plan while the session is still in plan mode. It
  blocked agents at the end of the planning turn for not having done work they
  had only been asked to plan. A plan now counts once the user approves it, and
  Coda checks the approved text.
- A trailing shell comment on a plan's command (`cmd  # note`) is no longer
  passed to the program as arguments.
- A claim with no plan or tickets to check now leaves a line in `coda log`
  ("claim seen, nothing to check", with the reason) instead of nothing, so
  "working, nothing to do" is distinguishable from "not running".
- `python` and `python3` commands in a plan get a 120 s limit (they were 30 s),
  so `python3 scripts/verify.py` is no longer reported undecided.
- The gaming-corpus `lib/` fixtures were hidden by the `.gitignore` rule
  `lib/`, so a fresh clone failed two tests. They are now tracked.
- Plan sections titled "Do not", "Must not" or "Needs a person" are no longer
  read as work to do.

## [0.1.0] - 2026-12-16

First version. There is no git tag for it yet (see [RELEASING.md](RELEASING.md)).

### Added

- Claude Code Stop-hook plugin: when an agent claims it is done, checks the
  repository against the approved plan and sends the agent back with the
  specific unmet items.
- Plan binding by transcript hint, falling back to the newest plan written
  during the session; tickets for the branch as a second source.
- Deterministic checks: artifact (file, symbol, export exists), execution (run
  the plan's command), reachability (something outside tests and its own
  module uses it), and an opt-in sensitivity check (mutate changed lines and
  see whether a test notices; Python only).
- Python, TypeScript/JavaScript, Go and Rust readers, and time limits that
  depend on the tool a command starts with (`cargo` 600 s down to 30 s for
  unknown tools).
- Bounded rounds (default 3) and a time budget (default 120 s) kept in Coda's
  own state, after which the agent is released with a one-line note.
- Shadow mode (`"mode": "shadow"`): checks and records what Coda would have
  blocked, prints and blocks nothing.
- `coda doctor`, `extract`, `check`, `log`, `eval`, `replay`, `install`,
  `uninstall` and `purge`; a gaming corpus with its results in `AUDIT.md`.
- Cursor config writer (untested against Cursor) and a Windows launcher (never
  run).
- Glossary ([CONTEXT.md](CONTEXT.md)) and two decision records
  ([docs/adr/](docs/adr/)).

### Changed

- Reachability is advisory, and never blocks, unless the plan asks for the
  thing to be used. `strict_reachability` restores blocking.
- Python code reorganised to the Google Python Style Guide; no behaviour change.

### Fixed

- A race in the language registry that could make a Rust file look unreadable
  when checks ran on several threads at once.
- Several false alarms found by running Coda on a real Rust project
  ([docs/dogfood/dumbledore.md](docs/dogfood/dumbledore.md)): over-eager name
  extraction, enum variants and struct fields, `pub use` re-exports, generic
  names such as `RevisionView<'a>`.

[Unreleased]: https://github.com/rishikeshydv/coda/compare/main...HEAD
[0.4.0]: https://github.com/rishikeshydv/coda/commits/main
[0.3.0]: https://github.com/rishikeshydv/coda/commits/main
[0.2.1]: https://github.com/rishikeshydv/coda/commits/main
[0.2.0]: https://github.com/rishikeshydv/coda/commits/main
[0.1.0]: https://github.com/rishikeshydv/coda/commits/main
