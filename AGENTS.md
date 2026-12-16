# Instructions for coding agents

Coda is a Claude Code Stop-hook plugin that checks an agent's "done" claim
against the approved plan using deterministic checks. The human rules are in
[CONTRIBUTING.md](CONTRIBUTING.md); this file is the short version. If the two
ever disagree, CONTRIBUTING.md wins; please fix this file.

## Commands

```
python3 -m pip install pytest      # the only dev dependency
python3 -m pytest                  # whole suite; must pass before you finish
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
