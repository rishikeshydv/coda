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

An agent says "done". Was it? Coda checks the repository against the plan you
approved, and if something is missing it sends the agent back with exactly
what. If everything holds, the agent hears nothing, and you get a table of what
was checked.

```
Coda checked the work against the plan (47s).
  #  What the plan asked                                    Status         How
  1  Write config.py, database.py, models.py                Done           checked
  2  Tables created at startup via Base.metadata.create_all Couldn't tell  -
     -> looks missing (Base.metadata.create_all isn't defined in main.py);
        not confirmed
  3  TodoCreate: title is 1-200 characters                  Done           Claude
     -> schemas.py:12 has Field(min_length=1, max_length=200)
2 of 3 done, 1 couldn't be told.
```

- **`checked`** means Coda proved it: the file exists, the test passed, the
  command ran. Coda runs the plan's commands and local servers itself, for a
  plan you approved.
- **`Claude`** means your own Claude Code read the code and quoted the line
  that shows it. Coda confirms the quote is really in the file.
- **Only Coda's own checks can block the agent.** Claude can take back a block
  Coda only guessed at, but never create one.

## Install

```
claude plugin marketplace add rishikeshydv/coda
claude plugin install coda@coda
```

Needs Python 3.9+ and nothing else. Restart Claude Code, approve a plan, and let
the agent work. After it says it is done, the table appears after "Stop says:".

Not on Claude Code? Codex: `bin/coda install --host codex --user`, then trust
the hook in `/hooks`. Cursor and others: [docs/ADAPTERS.md](docs/ADAPTERS.md).

## Try it safely first

Add `{"mode": "shadow"}` to `.coda.json`. Coda checks every claim but prints
nothing and blocks nothing; run `coda log` later to see what it would have
done.

## Good to know

- **Claude reads your files.** To verify items, a cleaned copy of your project
  (no secrets, binaries or large files) goes to Anthropic through your Claude
  login. Turn it off with `{"judge": "off"}`. Details in
  [docs/JUDGE.md](docs/JUDGE.md).
- **It is a safety net, not a lock.** An agent set on dodging it can. See
  [docs/LIMITS.md](docs/LIMITS.md) for what is and is not tested.
- **It never fails your session.** Any error or timeout lets the agent stop.

## Read next

| To | Read |
|---|---|
| Understand the table, commands and settings | [docs/USAGE.md](docs/USAGE.md) |
| See how a claim is checked | [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md) |
| Know how far Claude can be trusted, and what it sees | [docs/JUDGE.md](docs/JUDGE.md) |
| Check your language is supported, or add one | [docs/LANGUAGES.md](docs/LANGUAGES.md) |
| Watch a full round trip | [docs/DEMO.md](docs/DEMO.md) |
| Point a coding agent at a task | [AGENTS.md](AGENTS.md) |
| Learn why it works this way | [docs/adr/](docs/adr/) and [CONTEXT.md](CONTEXT.md) |
| Contribute | [CONTRIBUTING.md](CONTRIBUTING.md) |
| See what changed | [CHANGELOG.md](CHANGELOG.md) |

Real runs, including every false alarm, are in
[docs/dogfood/](docs/dogfood/dumbledore.md). Results on planted failures are in
[AUDIT.md](AUDIT.md).

## Development

```
git clone https://github.com/rishikeshydv/coda.git
cd coda
python3 -m pip install pytest
python3 scripts/verify.py          # tests, links, plugin validation
```

More in [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems as in
[SECURITY.md](SECURITY.md), never in a public issue.

## License

[MIT](LICENSE).
