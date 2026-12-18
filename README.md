<p align="center">
  <img src="docs/assets/coda-mascot.png" alt="Coda's mascot: a smiling black-and-white border collie holding a checklist with one item ticked and one still open" width="200">
</p>
<h1 align="center">Coda</h1>
<p align="center">Catches your coding agent's unfinished work and sends it back
until the job is truly done.</p>
<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Python 3.9 or newer" src="https://img.shields.io/badge/python-3.9%2B-blue">
</p>

When an agent says "done", Coda checks the repository against the plan you
approved. If an item is not actually true, it sends the agent back with the
specific items and what it found. If everything holds, or there is nothing to
check, it says nothing at all.

```
Coda sent the agent back: 3 plan items still unmet.
```

See [docs/DEMO.md](docs/DEMO.md) for a full round trip, and
[AUDIT.md](AUDIT.md) for how Coda does against a corpus of planted failures.

## Install (Claude Code)

Two commands, no `settings.json` editing, nothing on your `PATH`:

```
claude plugin marketplace add rishikeshydv/coda
claude plugin install coda@coda
```

Requires Python 3.9+ on the machine. Coda uses only the standard library.
This exact route (add from GitHub, install at `local` scope, then remove) was
run in a real Claude Code session; see run 6 in
[docs/dogfood/dumbledore.md](docs/dogfood/dumbledore.md).

Check it is wired up:

```
bin/coda doctor      # from the plugin directory; shows plans dir, tracker, and
                     # what it would resolve for the current session
```

Cursor and other hosts: see [docs/ADAPTERS.md](docs/ADAPTERS.md).

## How it works

On every Stop event:

1. **Prefilter.** Does the agent's final message claim to be finished? Code
   blocks, quotes and "not done yet" are ignored. No claim: exit silently, in
   a median of tens of milliseconds.
2. **Plan.** Find the plan the session approved (from the transcript, else the
   newest plan written during the session) or the tickets for the branch. No
   plan: stay silent.
3. **Punchlist.** Turn the plan into checkable items, once per plan. Only
   items phrased as an action on a named file, function or command can block.
4. **Checks**, deterministic and with no model involved, in **Python,
   TypeScript/JavaScript, Go and Rust** (see "Languages" below):
   - *artifact*: does the named file/function/class/export exist? (Names in
     comments and strings never count; skipped or ignored tests don't count
     as tests.)
   - *execution*: run the command the plan named; keep the exit code and
     output tail. Destructive or networked commands are refused.
   - *reachability*: does anything outside tests, demos and its own module
     actually use what was built? This **blocks only when the plan asks for
     use** ("wire X into Y", "use X in Z"). If the plan only said "add X",
     a missing caller is an advisory note and never blocks (library code
     often has no caller yet). Set `strict_reachability` to block on it.
   - *sensitivity* (opt-in): change the changed lines and see whether any test
     notices.
5. **Report.** Unmet items go back to the agent. After 3 rounds or 120 seconds
   of Coda's own checking, Coda lets the agent stop and tells you in one line
   what was still unmet.

Rules that never bend: any error or timeout exits 0; no model in the check
path; nothing below the host adapter reads the agent's words; silent on
success; bounded rounds and time; standard library only on the hook path.

## Languages

| | Existence and exports | Skipped tests | Callers (reachability) | Mutation checks |
|---|---|---|---|---|
| Python | `ast` | `@pytest.mark.skip` | yes | yes (opt-in) |
| TypeScript / JavaScript | lexer | no | yes | no |
| Go | lexer | `t.Skip` (not inside an `if`) | yes | no |
| Rust | lexer | `#[ignore]` | yes | no |

The checkers themselves never change when a language is added, but a new
language touches more than one file; see **Adding a language** below.
The Go, Rust and TypeScript readers are tokenizers, not compilers: they skip
comments and strings but do no type or macro resolution (Rust items generated
by macros are invisible; Go `x.Name()` is matched by name alone). What counts
as "public API" (so that no internal caller is demanded) is per language:
Python `__all__`, a TypeScript `index.*` re-export, a Go exported name outside
`internal/` and `cmd/`, a Rust `pub` item in `lib.rs` or named in a `pub use`
there.

### Adding a language

1. Add `coda/languages/<name>.py` with `NAME`, `EXTENSIONS`, `declarations`,
   `uses` and `is_public_api` (`coda/languages/go.py` is the closest model).
2. Add its name to `_NAMES` in `coda/languages/__init__.py`.
3. Add its extensions to `SOURCE_EXTENSIONS` and its build file to `_MARKERS`
   in `coda/langs.py`.
4. Add the tool its commands start with to `_LANGUAGE_TOOLS` in
   `coda/cli.py`, so `coda doctor` shows its time limits (and to
   `DEFAULT_TOOL_TIMEOUTS` in `coda/config.py` if that tool is slow).
5. Update the two tests that count languages in `tests/test_languages.py`:
   `test_registry_covers_the_four_languages` and
   `test_the_registry_is_never_seen_half_loaded_from_many_threads`.
6. Add tests for the reader, and a row to the table above.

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

## Commands

| Command | What it does |
|---|---|
| `coda doctor` | Show the mode, languages, time limits, plans directory, tracker and what resolves for a session |
| `coda extract PLAN.md` | Print a plan's punchlist as JSON |
| `coda check [--plan PLAN.md] [--sensitivity]` | Run the checks on the working tree, no hook needed |
| `coda log [--home DIR]` | Show, per session, which plan was found, what each "done" claim was checked against, and what Coda did about it |
| `coda eval --corpus tests/gaming --report [--markdown]` | Run the gaming corpus |
| `coda replay --since 30d [--details]` | Measure your own false-done rate on past sessions, locally |
| `coda install` / `uninstall --project DIR` | Register or remove the hook for Cursor |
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
  "mode": "enforce"
}
```

Environment overrides: `CODA_MAX_ROUNDS`, `CODA_BUDGET_SECONDS`,
`CODA_CHECK_TIMEOUT`, `CODA_SENSITIVITY`, `CODA_BLOCK_MODE`, `CODA_MODE`, `CODA_HOME`
(state, default `~/.coda`), `CODA_DEBUG=1` (log what the hook saw and decided
to `$CODA_HOME/debug.log`).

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

## The honest ceiling

Coda is an **advisory control, not a security boundary.** An agent with shell
access can edit or delete its own hooks, change the plan file, or skip the
tool that triggers the check. Coda catches an agent that *forgot, got
distracted or took a shortcut*; it does not stop one that is set on evading
it. Do not use it as the only thing between an agent and production.

What it does not do:

- It does not judge whether the code is *good* or the behavior *correct*. It
  checks that what the plan named exists, runs, is used, and (opt-in) is
  tested by something that would notice a break.
- Plans are prose. Extraction is rule-based and conservative; an item the
  rules cannot tie to a named file, function or command is `uncheckable` and
  never blocks. A model can sit behind the extractor interface, but none is
  wired in.
- Plan binding is a heuristic (see `coda/plan/sources/plan_file.py` for when
  it can be wrong).

## Status

Every milestone in [docs/MILESTONES.md](docs/MILESTONES.md) is implemented and
tested (`python3 scripts/verify.py` passes). Coda has also run in real Claude Code
sessions on a real Rust project, from a checkout and as an installed plugin.
The results, including every false alarm, are in
[docs/dogfood/dumbledore.md](docs/dogfood/dumbledore.md).

What has **not** been done, because it needs a person, another machine or more
real history:

- The recorded launch demo. [docs/DEMO.md](docs/DEMO.md) is a simulated agent
  driving the real hook, not a recording.
- A fresh-VM install, and any run on Windows (a `.cmd` launcher exists but
  has never been executed) or Cursor (the config writer is untested against
  Cursor itself).
- Real-world precision is only partly measured. The extraction and prefilter
  corpora are synthetic, so their perfect scores are optimistic, and the
  Dumbledore runs so far found more false alarms than true catches (see the
  table there). That is why shadow mode exists.
- Codex: deliberately deferred, see [docs/ADAPTERS.md](docs/ADAPTERS.md).

## Documentation

| Read | For |
|---|---|
| [CONTEXT.md](CONTEXT.md) | What each term means (claim, item, verdict, blocker, round, release, shadow mode) |
| [docs/ADAPTERS.md](docs/ADAPTERS.md) | Supported hosts and how blocking works |
| [docs/DEMO.md](docs/DEMO.md) | A full round trip, step by step |
| [docs/adr/](docs/adr/) | Decisions that would surprise a newcomer, and why |
| [docs/dogfood/dumbledore.md](docs/dogfood/dumbledore.md) | Real-project runs and every false alarm |
| [docs/dogfood/first-agent-run.md](docs/dogfood/first-agent-run.md) | A first real agent run on a task, and what it found |
| [AUDIT.md](AUDIT.md) | Results against the gaming corpus |
| [docs/MILESTONES.md](docs/MILESTONES.md) | The original build plan |
| [AGENTS.md](AGENTS.md) and [tasks/](tasks/README.md) | Pointing a coding agent at a task so it can finish it without help |
| [CHANGELOG.md](CHANGELOG.md) | What changed |
| [RELEASING.md](RELEASING.md) | How a release is made (maintainers) |

## Development

Prerequisites: Python 3.9 or newer and `pytest` (the only development
dependency; the hook itself needs nothing beyond the standard library).
Checks on a real project also need that project's own toolchain (for example
`cargo`).

```
git clone https://github.com/rishikeshydv/coda.git
cd coda
python3 -m pip install pytest
python3 -m pytest                  # whole suite, about a minute
python3 scripts/verify.py          # tests, links and plugin validation: the bar for "done"
```

Other commands:

```
python3 tests/gaming/_generate.py  # regenerate the gaming fixtures
python3 tests/e2e_driver.py        # replay the end-to-end demo
bin/coda doctor                    # what Coda would use here
claude --plugin-dir .              # try your checkout in Claude Code
```

Layout: `bin/` holds the launchers, `hooks/hooks.json` registers the Stop hook,
`coda/` is the package (`adapters/` host payloads, `plan/` finding the plan,
`extract/` turning it into items, `checkers/` and `languages/` the checks,
`pipeline.py` the flow), and `tests/` mirrors it.

## Contributing

Bug reports, fixes, new language readers and docs are welcome. Read
[CONTRIBUTING.md](CONTRIBUTING.md) first, then open a
[bug report](https://github.com/rishikeshydv/coda/issues/new?template=bug.yml)
or [feature request](https://github.com/rishikeshydv/coda/issues/new?template=feature.yml).
Report security problems as described in [SECURITY.md](SECURITY.md), never in
a public issue.

## License

[MIT](LICENSE). No directory is under a different license.
