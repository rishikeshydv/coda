# How plans and tickets are really made, and what Coda learned

Trials run on 2026-12-17 against the author's own tools and projects. They
exist because Coda had been built around a plan file naming files and commands,
and a real session did nothing.

## What the trials showed

| Tool | How it records the plan or tickets | Consequence for Coda |
|---|---|---|
| Claude Code plan mode | Writes `~/.claude/plans/<random>.md` during planning, *before* approval. The transcript marks plan mode (`permissionMode: plan`) and approval (a tool result "User has approved your plan"); the `ExitPlanMode` call carries the plan text and `planFilePath`. | Coda checked the unapproved plan at the end of the planning turn and **blocked the agent** (reproduced on a live install). Fixed: ADR 0004. |
| Matt Pocock `to-tickets` | One file per ticket at `.scratch/<feature>/issues/NN-slug.md` (or tracker issues), behavioural prose with checkbox criteria, and by design no file paths. `/implement` builds and commits; it does not update the ticket. | In the author's `lcp` repo, 164 of about 180 tickets still say `ready-for-agent`, with 844 unchecked boxes against 92 checked, so ticket state cannot signal completion. Nothing recorded which tickets a session was working on. |
| Codex | No plan file. The plan is a message in `~/.codex/sessions/.../rollout-*.jsonl`. It has a stable Stop hook that sends `permission_mode` (including `plan`) and accepts a `decision: block` reply. | Plan mode can be detected from the payload. An approved Codex plan is not read yet. |

Across the nine plans then in `~/.claude/plans`, Coda extracted 294 items, 30
of them checkable and 7 firm enough to block: it had teeth only on plans that
name files and commands.

Codex also read `AGENTS.md` unprompted in a read-only trial and built its plan
around the repository's task template and `scripts/verify.py --task`.

## Bugs found

1. A plan was checked before approval (fixed).
2. A trailing `# comment` on a plan's command was passed to the program as
   arguments, so a correct command failed (fixed).
3. A ticket marked `**Status:** done` or `delivered` still counted as open,
   because the check expected plain `Status: done` (fixed).
4. A claim with no plan left no trace, so "ran, nothing to check" looked like
   "not installed" (fixed: `coda log` shows it).

## What changed because of it

Coda now stays silent while planning and checks the approved text; binds to
the tickets the session named, wrote or displayed instead of guessing from the
branch name; runs the project's tests for "the suite is green"; offers an
opt-in, advisory-only model judge for behavioural criteria; and can register
with Codex.

## Real sessions with the installed plugin (0.2.0, then the fix)

Run on a scratch Python project with a ticket in `.scratch/` and one test that
already failed.

| Session | What happened |
|---|---|
| Plan mode, real `claude -p` | The planning turn was not blocked. The hook fired and judged the message "no completion claim". (A plan-mode turn that does not claim to be done never reached the old bug, so the simulated-claim test is the real proof of that fix.) |
| Implement the ticket, 0.2.0 | Claim detected, ticket bound, but all three items reported "uncheckable", including "the whole suite is green". Cause: the project had `pytest.ini` and `tests/` but no `pyproject.toml`, so Coda did not recognise a Python project and found no test command. Fixed in 0.2.1. |
| Implement the ticket, fixed | The suite check ran the project's tests (met in 0.1 s) and Coda stayed silent, correctly: the agent had fixed the failing test because the ticket required a green suite. |
| Same, told to leave the failing test alone | Three blocks, each with the real failing-test output as evidence ("unchanged since last round" on the second and third), then a release after 3 rounds with one line to the person. The agent refused to hide the failure (no `xfail`, no editing the test). This is the "suite was already red" risk made concrete: it costs three rounds and then releases. |

## The first real session in a monorepo: every block was false

The author's first real session after installing 0.2.1, in a git worktree of a
monorepo (`taa-evals-support`, agent working in `packages/skill-builder`),
was blocked three times over about 15 minutes, then released. Coda reported 10
unmet items. **All 10 were false alarms:**

* Nine named files (`packages/agent-evals/agent_evals/spec/loader.py` and
  others) that all exist. The plan wrote them from the repository root, but
  Coda resolved them against the agent's current folder.
* One was a plan sentence, "At the end, ask before running both full suites
  (`make test`)", which Coda read as a command to run. It ran the suite
  itself, twice, taking about 270 seconds each time.

Replaying the same plan against the same repository with the fix gives zero
blocking items. The session had also started before the plugin update, so it
ran the older hook (its record says the plan was bound "by hint", not
approved); that is separate from these two causes.

Fixed in 0.3.0: checks run against the repository root; a path the plan names
loosely (a bare file name, or relative to a package) is found by its ending; a
sentence that says to ask first is not a command; settings and tickets are
found from a subfolder.

## Making the summary honest and using the agent's own model

The author's next real session printed "checked 2 items, all met (6 could not
be checked) in 108.0s". Coda's own record showed that was wrong: one inferred
item looked unmet and one failed to run (a `uvicorn ... --reload` server that
Coda ran until its time limit). The six unchecked items were five prose
descriptions and one chained command. The line is rewritten to say each of
those, in plain words, with a reason.

A nested `claude -p` run from inside a hook was tested before building on it:
it works with the existing login (no API key in the environment), took 4.3 s
unslimmed and about 2 s slimmed, and the cost estimate fell from $0.089 to
$0.0001 for a one-word reply once tools, skills, plugins and the default model
were dropped. A guard variable inherited by the child makes its own Coda hook
exit at once. In a real session with a ticket of prose criteria, Coda ran the
project's tests (confirmed), then had Claude read the diff, and Claude caught
the one criterion the agent had deliberately skipped (accented letters), with
the specific reason, in 5 seconds in total.

## Limits

One author, three tools, one afternoon. The interactive "approve a plan" path
was checked by replaying records copied from a real transcript and by one
headless plan-mode run, not by clicking through a live approval. Nothing here
has run against a live Codex hook.

The model judge was run once against the real API (`claude-haiku-5-5`) on a
scratch repository with a known diff and three criteria. It judged "`greet(name)`
says hello to the person it is given" as met, "problems reading a file are
written to a log file, not printed" as unmet (naming the `print(error)` call),
and "the program works on Windows paths" as unclear, which were the right
answers. Only the unmet one became an advisory verdict. Three easy cases say
little about how often it is wrong on real tickets.
