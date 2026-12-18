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
