# Security

## What Coda is, and is not

Coda is an advisory control, not a security boundary (see "The honest ceiling"
in the [README](README.md)). An agent with shell access can edit its own hooks
or plan. A report that an agent can evade Coda on purpose is therefore a known
limit, not a vulnerability. Open it as an ordinary issue if you have an idea
for a cheap improvement.

What *is* in scope:

- Coda running something it should refuse. The execution checker runs commands
  that a plan names, and refuses destructive or networked ones; a way around
  that deny-list is a vulnerability.
- Coda reading, writing or deleting files outside the repository and its own
  state directory (`$CODA_HOME`, default `~/.coda`).
- Coda breaking a session when it should fail open (any error must exit 0).
- Secrets or private paths ending up in Coda's logs or audit trail.

## Supported versions

Only the latest commit on `main` (currently 0.1.0). There are no older
supported releases.

## Reporting a vulnerability

Do not open a public issue.

<!-- TODO(docs): enable GitHub private vulnerability reporting for the
     repository (Settings, Code security) and say so here, or give a security
     contact address. -->
Until a private channel is listed here, ask for one in a public issue that
contains no details, and the maintainer will reply with a way to send them.

Please include: what you did, what you expected, what happened, the Coda
version (`.claude-plugin/plugin.json`), your OS and Python version, and, if
you can, the smallest plan that reproduces it.

No response time is promised yet.
<!-- TODO(docs): state an expected response time. -->
