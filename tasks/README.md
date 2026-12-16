# Tasks

A task is one unit of work written so that a coding agent can finish it
without asking anyone, and so that Coda can check the agent really did.

## Point an agent at a task

One command does it, and checks the result itself:

```
bin/coda run tasks/0001-java-reader.md --cwd /path/to/a/scratch/copy
```

Coda starts Claude Code on the task, checks the repository when it stops, and
starts it again with only the items still unmet, up to `--max-attempts`
(default 3). It stops when every item is met. For another agent, pass its
command with `--agent-cmd "my-agent --flag"`; the prompt is added as the last
argument. `--dry-run` prints the command and starts nothing.

**Safety:** the agent runs headless, with edits and shell commands allowed
without prompting, because nobody is there to answer. Point `--cwd` at a
scratch copy or a branch, and not under `~/.claude/`: Claude Code blocks
writes there, and an agent that cannot write to its directory may go and work
in another one (this happened in the first real run; see
[docs/dogfood/coda-run.md](../docs/dogfood/coda-run.md)). Nothing stops an
agent leaving `--cwd` except the prompt asking it not to. Use `--budget-usd` to cap spend per attempt (Claude
Code only). Each attempt's output is saved under `$CODA_HOME/runs/`.

By hand, the same thing is: start any coding agent in this repository and give it:

> Read AGENTS.md, then do `tasks/<file>.md` completely. Stop only when
> `python3 scripts/verify.py` passes and every "Done looks like" line is true.

With Claude Code and Coda installed, Coda reads the task's checklist and sends
the agent back if it says "done" while a line is still untrue. Tasks are
written in the form Coda reads (see below), so this repository checks itself.

## Writing a task

Copy [TEMPLATE.md](TEMPLATE.md) to `tasks/NNNN-short-name.md` and fill it in.
The rules that make a task finishable:

- **One goal, in a sentence.** If it needs "and also", make two tasks.
- **"Done looks like" lines are actions on named things**, with the file,
  function or command in backticks: "Add `foo()` to `coda/x.py`", "Run
  `python3 -m pytest -q` and confirm it passes". Coda can only check lines
  phrased this way. Lines like "make it better" cannot be checked and cannot
  be verified by anyone.
- **Backtick only real names.** Coda treats every backticked name in an action
  line as something that must exist. Put examples and placeholders in plain
  text, not backticks, or the task can never be finished.
- **Every task ends with `python3 scripts/verify.py`.** It runs the tests, the
  link check and the plugin validation, so "done" means one thing.
- **Say what not to touch**, so the agent does not wander.
- **Say what needs a person** (credentials, a decision, another machine) and
  stop there. An agent should leave a `TODO(docs):` or write the question in
  its final message rather than invent the answer.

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
