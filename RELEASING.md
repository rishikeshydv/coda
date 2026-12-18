# Releasing Coda

For maintainers. There is no release automation yet: no CI, no package
registry. People install Coda straight from GitHub, so a "release" is a commit
on `main` that is safe to install.

## What gets released

The Claude Code plugin in this repository, installed with
`claude plugin marketplace add rishikeshydv/coda` and
`claude plugin install coda@coda`. Claude Code reads
`.claude-plugin/marketplace.json` and `.claude-plugin/plugin.json` from the
default branch.

## Versioning

[Semantic Versioning](https://semver.org/). While the version is 0.x, any
minor release may change behaviour. Count as breaking: a changed `.coda.json`
key or environment variable, a changed `coda` command, or Coda blocking
something it used to let through.

The version is written in three places, and they must match:

- `.claude-plugin/plugin.json` (`version`)
- `pyproject.toml` (`[project] version`)
- `coda/__init__.py` (`__version__`)

Claude Code decides whether an installed plugin is out of date by this
version, so a release that does not bump it is invisible to
`claude plugin update`: it reports "already at the latest version" even
when the code changed. Bump it for every change users should receive.

## Who and when

Only the repository owner can push to `main`. There is no schedule: release
when `main` has changes worth installing. No secrets are needed.

## Steps

All manual.

1. Make sure `main` is what you want to ship and the suite passes:
   `python3 -m pytest`.
2. Run `claude plugin validate .`. It passes with one expected warning, that
   `CLAUDE.md` at the plugin root is not loaded as context. That file exists
   for agents working on this repository, not for plugin users.
3. If extraction or checks changed, regenerate `AUDIT.md`
   (`bin/coda eval --corpus tests/gaming --report --markdown > AUDIT.md`).
4. Move the `[Unreleased]` entries in [CHANGELOG.md](CHANGELOG.md) under a new
   version heading with today's date.
5. Update the version in the three places above.
6. Commit (`Release 0.2.0`), push to `main`.
7. Tag and publish a GitHub release (the tag must match the version):

   ```
   git tag v0.2.0
   git push origin v0.2.0
   ```

   <!-- TODO(docs): the repo has no tags yet; tag 0.1.0 at the commit that
        shipped it. -->

## Verify

In a scratch project, install from GitHub at `local` scope, run a short
session, then remove it:

```
claude plugin marketplace add rishikeshydv/coda --scope local
claude plugin install coda@coda --scope local
# ... run a session, then `coda log` ...
claude plugin uninstall coda --scope local
claude plugin marketplace remove coda --scope local
```

[docs/dogfood/dumbledore.md](docs/dogfood/dumbledore.md) (run 6) records one
such run. Do not install at user scope for testing.

## Hotfixes and rollback

Fix on a branch, open a pull request to `main`, and release as above with a
patch version. To roll back, revert the bad commit on `main` and release again;
there is no registry to yank from, and anyone who already installed keeps the
copy they have until they update.
