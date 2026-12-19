# Coda

Coda checks a coding agent's claim that it is finished against the plan the
agent was given, using only deterministic checks of the repository, and sends
the agent back when the plan is not actually true yet.

## Language

### The work being checked

**Claim**:
A moment when the agent says its work is finished. A claim is what triggers Coda; everything else the agent says is ignored.
_Avoid_: completion message, done signal

**Plan**:
The approved description of what the agent is meant to deliver, written before the work: a plan-mode file or the tickets for a branch.
_Avoid_: spec, requirements, prompt

**Task**:
A written unit of work handed to an agent: a goal, the context it needs, a "Done looks like" list, what not to do, and what needs a person. Coda reads the "Done looks like" list as a plan, so a task is checked the same way a plan is.
_Avoid_: ticket (a ticket is a plan source kept in a tracker), issue

**Plan binding**:
How Coda decides which plan belongs to a session: *approved* (the user approved a plan in plan mode, so its approved text is used), *hint* (the session itself wrote that plan file) or *recency* (the newest plan written during the session, which is a guess). While a session is still in plan mode nothing binds: a plan is only a proposal until it is approved.
_Avoid_: plan matching, plan lookup

**Punchlist**:
The list of items Coda extracts from a plan, once per plan.
_Avoid_: checklist, todo list

**Referenced ticket**:
A ticket the session was actually handed: one the person named in a message, one the session wrote, or one whose text the session displayed. Coda checks referenced tickets in preference to guessing from the branch name.
_Avoid_: attached ticket, linked ticket

**Item**:
One thing the plan says must be true, quoted from the plan, together with the checks (if any) that can verify it. An item with no checks is uncheckable.
_Avoid_: requirement, step

**Confidence**:
Whether an item is *explicit* (the plan itself names the file, name or command to check) or *derived* (Coda inferred it). Only explicit items can block.
_Avoid_: certainty, strictness

### The checking

**Check**:
One deterministic test of an item against the repository. Four kinds: *artifact* (does the named thing exist), *execution* (does the named command pass), *reachability* (is it used), *sensitivity* (would a test notice if it were broken).
_Avoid_: test, validation, rule

**Verdict**:
Coda's finding for one item: *met*, *unmet*, *error* (the check itself failed, which says nothing about the work), *uncheckable* (cannot be judged), or *advisory* (worth saying, but the plan did not ask for it).
_Avoid_: result, status

**Blocker**:
An unmet item that the plan stated outright. Blockers are the only thing that sends an agent back.
_Avoid_: failure, error

**Warning**:
A finding that is reported but never blocks: an unmet derived item, or an advisory verdict.
_Avoid_: soft failure, minor issue

**Public API**:
A name meant for callers outside the project, such as one exported from a package's entry point. Coda does not demand an internal caller for it.
_Avoid_: exported symbol

### What Coda does about it

**Round**:
One time Coda sent the agent back. Coda counts rounds itself, up to a cap.
_Avoid_: retry, iteration, attempt

**Release**:
Coda giving up after the round cap or the time budget and letting the agent stop, with one line to the person naming what was still unmet.
_Avoid_: timeout, bail-out

**Budget**:
The total time Coda's own checking may take across all rounds of a session. The agent's working time does not count.
_Avoid_: timeout (that is per check)

**Self-check**:
The check an agent runs on its own work, before it says it is done, against its task. It lists what is unmet with the evidence, and ends in DONE or NOT DONE. It is how an agent without a Coda hook gets the same gate as one with it.
_Avoid_: verification step, final test

**Turn line**:
The few plain sentences Coda shows the person after every agent turn saying what it did and how it came out. It is shown to the person only; the agent never sees it, and only a block or a release is ever sent to the agent.
_Avoid_: log line, notification, status

**Judge**:
A model (the person's own Claude Code, run headless) that gives an advisory opinion on criteria nothing else can check. Its opinion is shown as such and can never block.
_Avoid_: reviewer, grader

**Enforce mode**:
The default: Coda blocks, reports and releases as described above.
_Avoid_: strict mode, live mode

**Shadow mode**:
Coda runs every check and records what it *would have* blocked, but blocks nothing, prints nothing and changes no counters. The record is read afterwards.
_Avoid_: dry run, observe mode, audit mode

### Measuring Coda

**Gaming corpus**:
The set of small fixture repositories, each with one planted outcome, used to measure Coda: *must-fail* (Coda should block), *must-warn* (Coda should say so but not block), *must-pass* (Coda should stay silent).
_Avoid_: benchmark, test suite
