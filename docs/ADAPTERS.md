# Hosts and adapters

An adapter is the only code allowed to read a host's raw payloads and
transcripts. Everything past it sees a `StopEvent`.

| Host | Status | How |
|---|---|---|
| Claude Code | Implemented; tested with simulated payloads and in real sessions, including as an installed plugin ([run 6](dogfood/dumbledore.md)) | Plugin: `hooks/hooks.json` registers a Stop hook that runs `bin/coda-hook` |
| Cursor | Config writer implemented, **not tested against Cursor** | `coda install --project DIR` merges the hook into `.claude/settings.json`, which Cursor can load as Claude Code hook configuration |
| Codex | **Deferred** | See below |
| Windows | Launcher written, **never run** | `bin/coda-hook.cmd` |

## Codex: deferred, and why

Coda's central move is checking the repository against an *approved plan
artifact*. Codex's `/plan` keeps the plan in the conversation rather than on
disk, so there is no approved file to read, and reading the conversation is
exactly what Coda's design forbids below the adapter. Until Codex persists
approved plans (or the user keeps them in a tracker Coda can read), there is
nothing for a Codex adapter to resolve. Tickets in a local tracker would work
on any host, so a Codex setup that records plans there needs no new adapter.

## How blocking is done

The default (`block_mode: "json"`) prints `{"decision": "block", "reason":
..., "systemMessage": ...}` on stdout and exits 0: `reason` goes to the agent,
`systemMessage` is the one sentence shown to the person. The fallback
(`CODA_BLOCK_MODE=exit2`) writes the reason to stderr and exits 2, the host's
older blocking convention; the person sees no sentence in this mode.

The build plan refers to a `continueOnBlock` mechanism. That is not something
this implementation could verify against any host documentation available
while building it, so it is not used: the two mechanisms above are. If a host
offers a better one, it belongs in that host's adapter.

Exit 2 is never produced by Python itself (the interpreter uses 2 for its own
errors). The entry point exits with a private code, 42, and only the launcher
turns that into exit 2, so an interpreter failure can never block a session.

**Shadow mode** (`mode: "shadow"`) produces none of this. The host sees an
ordinary silent stop, whatever Coda found; neither mechanism above is used.

## Releasing the turn

After `max_rounds` blocks or `budget_seconds` of Coda's own checking, Coda
marks the session released, prints one `systemMessage` line naming what was
still unmet, and exits 0 on every later stop in that session. Round counting
lives in Coda's own record (`$CODA_HOME/sessions/`), not in the host's
`stop_hook_active` flag, which resets when the agent calls a tool.

Shadow mode never advances `rounds` or `spent_seconds` and never sets the
released flag, so there is no shadow release: the audit trail records
`shadow-block` or `silent` per claim and nothing else. A session can be moved
from shadow to enforce (or back) between claims; enforce then starts from
round zero.
