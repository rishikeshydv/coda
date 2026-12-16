# Dogfooding `coda run`

The first real run of `coda run`: Claude Code, given `tasks/0001-java-reader.md`
(teach Coda to read Java), in a scratch clone, with a $5 cap and 2 attempts.

## What happened

- **The task got done.** The agent wrote `coda/languages/java.py` (declarations,
  uses, public-API rule), registered it, added tests, updated the README table
  and changelog, and reported 693 tests plus `scripts/verify.py` passing. It
  stated the one assumption it made (build-file names), as the task asked.
  After the run Coda's checks showed 9 items met, 0 unmet. The code is on the
  local branch `exp/java-reader` for review; it has not been read line by line
  and is not part of any PR.
- **The run still ended "Incomplete".** The tenth item, `python3
  scripts/verify.py`, was reported undecided: Coda gave it 30 seconds and the
  suite takes longer.
- Two attempts took 859 s and 678 s. The cost was not measured; the cap was
  $5 per attempt.

## Problems it found, and the fixes

| # | What went wrong | Fix |
|---|---|---|
| 1 | The scratch clone was under `~/.claude/`, where Claude Code blocks writes. The agent then did the work in the real repository the clone came from, outside the directory it was given. Attempt 2 started from an unchanged clone and spent 678 s copying the work across. | `coda run` refuses a `--cwd` inside Claude's config folder, and every prompt now says to work only inside the given directory and to stop and say so if it cannot write there. |
| 2 | `python3 scripts/verify.py` got the 30 s default limit, so a check that was fine was reported undecided and the run never counted as complete. | `python` and `python3` commands now get the same 120 s ceiling as `pytest`. |
| 3 | A fresh clone of the repository failed two corpus tests: `.gitignore` had the stock `lib/` rule, which hid the fixture folders `tests/gaming/*/lib/`. The agent noticed because its clone lacked them. | The rule is anchored to the repo root and the fixtures are committed (separate pull request). |

## Limits of this evidence

One task, one agent, one run. The agent's own claims (693 tests) were
partly re-checked: Coda's checks confirmed the items, and `verify.py` passes in
the worktree where the work landed. Nothing here shows `coda run` works on a
task that is hard, vague, or in another language. The agent can still leave its
directory; the prompt asks it not to, and nothing enforces it.
