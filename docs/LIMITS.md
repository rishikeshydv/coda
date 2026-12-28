# Limits and status

What Coda cannot do, and what has and has not been tested.

## What Coda is not

Coda is an **advisory control, not a security boundary.** An agent with shell
access can edit or delete its own hooks, change the plan file, or skip the
tool that triggers the check. Coda catches an agent that *forgot, got
distracted or took a shortcut*; it does not stop one that is set on evading
it. Do not use it as the only thing between an agent and production.

What it does not do:

- It does not judge whether the code is *good* or the behavior *correct*. It
  checks that what the plan named exists, runs, is used, and (opt-in) is
  tested by something that would notice a break.
- Plans are prose. Extraction is rule-based and conservative; an item the
  rules cannot tie to a named file, function or command is `uncheckable` and
  never blocks. A model can sit behind the extractor interface, but none is
  wired in.
- Plan binding is a heuristic (see `coda/plan/sources/plan_file.py` for when
  it can be wrong).

## Status

Every milestone in [docs/MILESTONES.md](MILESTONES.md) is implemented and
tested (`python3 scripts/verify.py` passes). Coda has also run in real Claude Code
sessions on a real Rust project, from a checkout and as an installed plugin.
The results, including every false alarm, are in
[docs/dogfood/dumbledore.md](dogfood/dumbledore.md).

What has **not** been done, because it needs a person, another machine or more
real history:

- The recorded launch demo. [docs/DEMO.md](DEMO.md) is a simulated agent
  driving the real hook, not a recording.
- A fresh-VM install, and any run on Windows (a `.cmd` launcher exists but
  has never been executed) or Cursor (the config writer is untested against
  Cursor itself).
- Real-world precision is only partly measured. The extraction and prefilter
  corpora are synthetic, so their perfect scores are optimistic, and the
  Dumbledore runs so far found more false alarms than true catches (see the
  table there). That is why shadow mode exists.
- Codex: registration and plan-mode handling are built from its
  documentation but have not run against a live Codex, and an approved
  Codex plan is not read yet; see [docs/ADAPTERS.md](ADAPTERS.md).
- The model judge has run once against the real API, on a small scratch
  repository with three criteria (one clearly met, one clearly unmet, one
  undecidable from the diff); it answered all three correctly. It has not
  yet been tried on real tickets, so its false-opinion rate is unknown.
