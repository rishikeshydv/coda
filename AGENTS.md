# Instructions for coding agents

You were pointed at this repository and asked to implement something. This file
is the whole procedure, for any agent (Claude Code, Codex, Cursor, Aider or
another). Follow it from top to bottom and you can finish the work without
asking anyone.

Coda checks a coding agent's claim that it is finished against the plan, using
deterministic checks of the repository, and sends the agent back when the plan
is not true yet. In this repository you run that check on yourself.

## The procedure

1. **Get the work.** If the person named a task file under `tasks/`, use it.
   If they described what they want in words, write
   `tasks/NNNN-short-name.md` from [tasks/TEMPLATE.md](tasks/TEMPLATE.md)
   (next free number), capturing their request. Ask a question only if the
   request is ambiguous in a way reading this repository cannot settle; give
   your recommended answer with it. Otherwise proceed and record your
   assumptions in the task's "Needs a person" section.
2. **Make the task checkable.** Under "Done looks like", write each line as an
   action on a named thing, with the file, function or command in backticks:
   "Add `slugify()` to `text.py`". These are the lines Coda can verify. A line
   like "make it better" cannot be verified by anyone, so reword it. Do not put
   a "run the tests" line there: the check in step 4 always runs the full suite.
3. **Implement it.** Do every "Done looks like" line, and nothing listed under
   "Do not". Add a test with every behaviour change.
4. **Check yourself.**

   ```
   python3 scripts/verify.py --task tasks/NNNN-short-name.md
   ```

   It runs the tests, the link check and the plugin validation, then checks
   each task line against the repository. Read the output. Fix every `UNMET`,
   `UNDECIDED`, `BROKEN` or `FAIL` line and run it again. **You may stop only
   when the last line is `RESULT: DONE`.** If the same item still fails after
   three tries, stop and say exactly what is stuck and why, instead of
   claiming success.
5. **Confirm, then report.** `RESULT: DONE` shows the named files, functions
   and commands are right. It does not show the code is correct. Re-read the
   task and check each line is true in the repository, not merely that the
   tests pass. In your final message say what you built, what you assumed, and
   which `NOT CHECKABLE` lines you confirmed by hand.

With Claude Code and the Coda plugin installed, a Stop hook runs the same kind
of check when you say you are done and sends you back if it fails. Other agents
have no such hook, so step 4 is yours to run; nothing else will stop you early.

## Commands

```
python3 -m pip install pytest      # the only dev dependency
python3 scripts/verify.py          # tests, links, plugin validation
python3 scripts/verify.py --task tasks/X.md   # ... plus the task is done
python3 -m pytest                  # just the tests
bin/coda extract tasks/X.md        # what Coda reads from a task, as JSON
python3 tests/gaming/_generate.py  # regenerate gaming fixtures (if you changed what they cover)
bin/coda eval --corpus tests/gaming --report --markdown > AUDIT.md   # regenerate it
claude plugin validate .           # after changing .claude-plugin/ or hooks/ (needs the claude CLI)
```

## Rules that must not break

1. Fail open: any error or timeout exits 0.
2. No model in the *blocking* path. A model may add advisory opinions
   (`coda/judge.py`, on by default) but can never block; see
   `docs/adr/0003` and `docs/adr/0006`.
3. Nothing below `coda/adapters/` reads the agent's words.
4. Quiet toward the agent on success: the person gets one line saying
   what Coda did (`coda/telemetry.py`); the agent gets nothing.
5. Bounded rounds and time.
6. Standard library only, in anything the hook runs. Python 3.9 compatible.

Changes that make Coda block more often need a reason and a test. Read
`docs/adr/` first. Use the words defined in `CONTEXT.md`.

## Style

- Google Python Style: import modules not classes (`from coda import model`),
  one import per line, 80 columns, annotate public functions, docstrings with
  `Args:`/`Returns:` when not obvious.
- Add a test with every behaviour change.

## Git

- Branch from `main`; branch names look like `fix/short-description`.
- Commit messages: one short imperative sentence. Never add `Co-Authored-By`
  lines or any AI attribution.
- Do not push to `main` unless the person asked you to; open a pull request.

## Layout

`bin/` launchers, `hooks/hooks.json` hook registration, `coda/` the package
(`adapters/`, `plan/`, `extract/`, `checkers/`, `languages/`, `pipeline.py`,
`taskcheck.py`), `tests/` the tests, `tasks/` the work, `docs/` the
documentation.

## Do not touch

- `AUDIT.md` by hand: regenerate it with the `eval` command above; a test
  compares it to the corpus.
- `tests/gaming/` fixtures by hand: regenerate them with `_generate.py`.
- `~/.coda` or any real project's repository while testing: use a scratch
  directory and set `CODA_HOME`.
