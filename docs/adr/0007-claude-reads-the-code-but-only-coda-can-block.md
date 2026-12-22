# Claude reads the code, but only Coda can block

Status: accepted, 2026-12-21. Extends ADR 0003 and ADR 0006.

## Context

The judge read only the working-tree diff, so it could say little about an
item whose evidence was somewhere else in the project, and Coda's own checks
left many items as "couldn't verify". The person asked for the coding agent
itself to read the code, for Coda to run chained commands and local servers
instead of leaving them to people, and for a readable table instead of
sentences.

## Decision

- **Claude reads a snapshot of the project, read-only.** Coda copies tracked
  and unignored files, minus secrets, symbolic links, binaries and large
  files, into a temporary folder and runs `claude -p` there with only read and
  search tools. Claude is never given a shell: Coda runs commands and passes
  the results as facts.
- **Evidence must be real.** An answer of "done" or "not done" counts only if
  the quoted line is in the named file (or a commit subject). Otherwise it is
  shown as "couldn't tell".
- **Claude can only take a block away.** An inferred "missing" about a file or
  function may be dropped when Claude's quote is found. Claude never creates a
  block, and never overrules a command or test result.
- **Coda runs chains and servers for approved plans only.** Every step goes
  through the same deny-list before any step runs; servers get their own
  process group, are probed on loopback only, and are always stopped.
- **Measure before trusting.** `coda review` records each read and the
  person's verdict. Enough claims (about 20) must be reviewed before anyone
  considers more, and any model-driven blocking would sit behind a setting.

## Consequences

- More of the project leaves the machine than before (file contents, not just
  the diff). The README states this plainly and `"judge": "off"` removes it.
- A check takes tens of seconds and a few cents instead of a few seconds.
- The one place Claude affects blocking is removing a block Coda could not
  prove. If that is ever wrong, the effect is a missed block, never a false
  one.
