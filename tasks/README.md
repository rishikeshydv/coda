# Tasks

A task is one unit of work, written so that a coding agent can finish it
without asking anyone and so that Coda can check it really did.

## Hand work to your agent

Open your own coding agent (Claude Code, Codex, Cursor, Aider, anything that
can read files and run commands) in a copy or branch of this repository and
say one of:

> Read AGENTS.md and do `tasks/0001-java-reader.md`.

> Read AGENTS.md. I want `<what you want, in plain words>`.

The agent follows [AGENTS.md](../AGENTS.md): it writes or reads the task, makes
the checklist checkable, implements it, and runs

```
python3 scripts/verify.py --task tasks/NNNN-short-name.md
```

until the last line says `RESULT: DONE`. Coda starts no agent and needs no
setup beyond the checkout; the check is a script the agent runs on itself.
With Claude Code and the Coda plugin installed, the Stop hook repeats the check
when the agent says it is done.

Use a scratch copy or a branch: the agent will edit files and run commands.

## Writing a task

Copy [TEMPLATE.md](TEMPLATE.md) to `tasks/NNNN-short-name.md` and fill it in
(your agent will do this for you if you describe the work in words). The rules
that make a task finishable:

- **One goal, in a sentence.** If it needs "and also", make two tasks.
- **"Done looks like" lines are actions on named things**, with the file,
  function or command in backticks: "Add `foo()` to `coda/x.py`". Coda can only
  check lines phrased this way. Lines like "make it better" cannot be checked
  and cannot be verified by anyone.
- **Backtick only real names.** Coda treats every backticked name in an action
  line as something that must exist. Put examples and placeholders in plain
  text, not backticks, or the task can never be finished.
- **"Add X to an existing list" proves nothing by itself.** Coda sees that the
  list still exists, which was true before the work. Pair such a line with a
  named test that would fail if the entry were missing.
- **No "run the tests" line.** `scripts/verify.py` always runs the whole suite.
- **Say what not to touch**, so the agent does not wander.
- **Say what needs a person** (credentials, a decision, another machine) and
  stop there. An agent should write the question in its final message rather
  than invent the answer.

## Checking a task before handing it out

```
bin/coda extract tasks/NNNN-short-name.md
```

Every "Done looks like" line should come back with a check attached. A line
with no check is a line nobody can verify: reword it.

## Index

| Task | What |
|---|---|
| [0001-java-reader.md](0001-java-reader.md) | An example task: teach Coda to read Java |
