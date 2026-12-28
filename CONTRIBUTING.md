# Contributing to Coda

Thanks for helping. Code, new language readers, bug reports with a failing
plan, and documentation fixes are all welcome.

## Where to take things

- **A bug, or a false alarm** (Coda blocked an agent that was right): open a
  [bug report](https://github.com/rishikeshydv/coda/issues/new?template=bug.yml).
  False alarms are the most useful reports; include the plan bullet and the
  `coda log` output.
- **A missing feature:** open a
  [feature request](https://github.com/rishikeshydv/coda/issues/new?template=feature.yml).
- **A security problem:** follow [SECURITY.md](SECURITY.md). Do not open a
  public issue.
- **A question:** open an issue and label it as a question.
  <!-- TODO(docs): name a community channel (Discussions, chat) if one exists. -->

## Big and small changes

Small fixes (a wrong message, a missed edge case, a doc typo) can go straight
to a pull request. For anything larger, such as a new checker, a new host or a
change to when Coda blocks, open an issue first so the direction is agreed
before you write it.

Changes that make Coda block more often need extra care. Read
[docs/adr/](docs/adr/) first: the rule that only action-phrased plan items can
block, and that reachability is advisory unless the plan asks for use, exist
because the opposite cost real agent turns. The six rules at the top of
[docs/MILESTONES.md](docs/MILESTONES.md) (fail open, no model in the check
path, no transcript reading below the adapter, silent on success, bounded,
standard library only on the hook path) are not negotiable.

## What you need to know

- Python 3.9+, standard library only in anything the hook runs. `pytest` is the
  only development dependency.
- The vocabulary (claim, item, verdict, blocker, round, release) is in
  [CONTEXT.md](CONTEXT.md). Use those words in code, messages and docs.
- Where things live is in the Layout section of [AGENTS.md](AGENTS.md)
  (and the README's [Development](README.md#development) has the setup).

## Finding work

- Look at open [issues](https://github.com/rishikeshydv/coda/issues).
  <!-- TODO(docs): create a `good first issue` label and link its search. -->
- A new language reader is a self-contained task. It is one new module plus a
  few small edits elsewhere; the
  [Adding a language](docs/LANGUAGES.md#adding-a-language) lists every file, and
  `coda/languages/go.py` is the closest model.
- Documentation fixes are always welcome.

## From fork to merged pull request

1. Fork the repository on GitHub, then clone your fork:

   ```
   git clone https://github.com/<you>/coda.git
   cd coda
   ```

2. Set up as described in the Layout section of [AGENTS.md](AGENTS.md)
   section (`python3 -m pip install pytest`).
3. Create a branch from `main` (naming below).
4. Make your change, with tests. A behaviour change needs a test that fails
   without it.
5. Run the whole suite and make sure it passes:

   ```
   python3 scripts/verify.py
   ```

   (It runs the tests, checks Markdown links and validates the plugin.) If
   you changed anything the gaming corpus covers (extraction, checkers,
   reporting), also run `python3 tests/gaming/_generate.py` and
   `bin/coda eval --corpus tests/gaming --report --markdown > AUDIT.md`, and
   commit `AUDIT.md` if it changes. A test fails when `AUDIT.md` is out of
   date.
6. If the plugin manifests or hook changed, run `claude plugin validate .`
   (one warning about `CLAUDE.md` is expected; see [RELEASING.md](RELEASING.md)).
7. Commit (format below), push your branch, and open a pull request against
   `main`.

There is no continuous integration yet, so the local run in step 5 is the
check; please paste the result in the pull request.
<!-- TODO(docs): update this once a CI workflow exists. -->

## Branch names

`<type>/<short-description>`, for example `fix/rust-enum-variant-callers`,
`feat/java-reader`, `docs/contributing-guide`. Types are the same as for
commits.

## Commit messages

One short imperative sentence of what changed and, if it helps, why. Optional
type prefix, matching the history: `Style: ...`, `Docs: ...`, `Fix: ...`.
Nothing enforces the format.

```
Fix Rust enum variants being reported as having no caller
```

Do not add `Co-Authored-By` lines or tool attribution to commit messages or
pull request descriptions.

## Code style

Python follows the
[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html):
import modules, not classes or functions (`from coda import model`, then
`model.Check`); one import per line, sorted; 80-column lines; type annotations
on public functions; docstrings with `Args:` and `Returns:` where the contract
is not obvious; `except Exception` only where a failure must be isolated (the
hook and the check engine), never to hide a bug.

## Pull requests

- Title: one sentence, same style as a commit.
- Target `main`.
- The template asks for the linked issue, what and why, how you tested it and
  a short checklist. For a false-alarm fix, include the plan bullet that
  triggered it and add it to the corpus or the tests.
- Review is by the maintainer, not an automated service.
  <!-- TODO(docs): state a typical review time. -->
  A rough first pull request is fine; we would rather help you finish it than
  not see it.

## Legal

Coda is [MIT licensed](LICENSE), and every file is under that license. By
sending a pull request you agree your contribution is released under it. There
is no CLA.

## Code of conduct

<!-- TODO(docs): add CODE_OF_CONDUCT.md (Contributor Covenant) with an
     enforcement contact, then link it here. -->
Be kind and assume good intent. A formal code of conduct is not written yet.
