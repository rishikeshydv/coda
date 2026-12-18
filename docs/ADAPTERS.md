# Hosts and adapters

An adapter is the only code allowed to read a host's raw payloads and
transcripts. Everything past it sees a `StopEvent`.

| Host | Status | How |
|---|---|---|
| Claude Code | Implemented; tested with simulated payloads and in real sessions, including as an installed plugin ([run 6](dogfood/dumbledore.md)) | Plugin: `hooks/hooks.json` registers a Stop hook that runs `bin/coda-hook` |
| Cursor | Config writer implemented, **not tested against Cursor** | `coda install --project DIR` merges the hook into `.claude/settings.json`, which Cursor can load as Claude Code hook configuration |
| Codex | Registration and plan-mode handling implemented from Codex's hooks documentation; **not run against a live Codex** | `coda install --host codex` writes `hooks.json`; you must then trust the hook in `/hooks` |
| Windows | Launcher written, **never run** | `bin/coda-hook.cmd` |

## Codex: what is and is not covered

Codex has a Stop hook that sends the fields Coda needs (`session_id`, `cwd`,
`stop_hook_active`, `last_assistant_message`) plus `permission_mode`, and that
accepts the same `{"decision": "block", "reason": ...}` reply, which Codex
turns into a continuation prompt. So the same launcher and pipeline serve it.

**Covered:** registration (`coda install --host codex`), staying silent while
`permission_mode` is `plan`, and tickets the person named in a message (read
from Codex's session file under `~/.codex/sessions/`).

**Not covered:** Codex keeps an approved plan in the conversation, not in a
file, and Coda does not yet know how to read an approved plan out of Codex's
session file. So a Codex session is checked against tickets it was handed, not
against its plan. Until that is added, Codex users can use the `AGENTS.md`
self-check for plan-style work.

**Not verified:** none of this has run against a live Codex. Codex will not run
a hook until you trust it (`/hooks`), and Coda never bypasses that. To try it:
`coda install --host codex --user`, trust the hook in `/hooks`, then run a
short session with `CODA_DEBUG=1` and read `~/.coda/debug.log`.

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
