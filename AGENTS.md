# Instructions for coding agents

Coda is a Claude Code Stop-hook plugin that checks an agent's "done" claim
against the approved plan using deterministic checks. The human rules are in
[CONTRIBUTING.md](CONTRIBUTING.md); this file is the short version. If the two
ever disagree, CONTRIBUTING.md wins; please fix this file.

## Taking a task

Work is described in [tasks/](tasks/README.md). To do one completely:

1. Read this file, then the task file, then everything its Context section
   names.
2. Do every line under "Done looks like". Do not do anything under "Do not".
3. Run `python3 scripts/verify.py`. It runs the tests, the link check and the
   plugin validation. It must pass.
4. Before you say you are done, re-read the "Done looks like" list and confirm
   each line is true in the repository, not just that the tests pass. Coda may
   check the same list and send you back.
5. Anything under "Needs a person" is not yours to decide. Say what you assumed,
   or what you need, in your final message.

If a task is not written this way, rewrite it in the form `tasks/TEMPLATE.md`
shows before starting.

## Commands

```
python3 -m pip install pytest      # the only dev dependency
python3 scripts/verify.py          # everything that must pass before you finish
python3 -m pytest                  # just the tests
python3 tests/gaming/_generate.py  # regenerate gaming fixtures (if you changed what they cover)
bin/coda eval --corpus tests/gaming --report --markdown > AUDIT.md   # regenerate it
claude plugin validate .           # after changing .claude-plugin/ or hooks/
```

## Rules that must not break

1. Fail open: any error or timeout exits 0.
2. No model in the check path.
3. Nothing below `coda/adapters/` reads the agent's words.
4. Silent on success.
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
- Do not push to `main` unless the maintainer asked you to; open a pull request.

## Layout

`bin/` launchers, `hooks/hooks.json` hook registration, `coda/` the package
(`adapters/`, `plan/`, `extract/`, `checkers/`, `languages/`, `pipeline.py`),
`tests/` the tests, `docs/` the documentation.

## Do not touch

- `AUDIT.md` by hand: regenerate it with the `eval` command above; a test
  compares it to the corpus.
- `tests/gaming/` fixtures by hand: regenerate them with `_generate.py`.
- `~/.coda` or any real project's repository while testing: use a scratch
  directory and set `CODA_HOME`.
