# Claude's read of your plan

How Coda uses the Claude Code you already have to check items nothing else can prove, what it can and cannot change, and what leaves your machine.

Tickets are usually written as behaviour ("reports are named by what they
are"), with no file or command to check, and for anything Coda could not prove
itself. Claude reads the **real code**, not just the diff: Coda copies a cleaned
snapshot of your working tree into a temporary folder and starts the Claude
Code you already use (`claude -p`, your own login, **no API key**) on it with
read and search tools only. Claude never runs anything; Coda has already run
the commands and tells it the results. It answers per item with a file and an
exact line, and **Coda checks that the line is really in the file**. An answer
whose quote is not found is shown as "couldn't tell", whatever Claude said.
It takes roughly 10 to 60 seconds and costs a few cents with the default Haiku
model (`"judge_model": "claude-sonnet-5-5"` is more careful and costs more).

Claude's answer is **never allowed to block the agent**. It can take one thing
back: if Coda only *inferred* an item was missing from the code (a file or
function it could not find) and Claude points to a real line showing it is
there, the block is dropped. It can never create a block, and it can never
overrule a failed command or test. If it cannot ask (not logged in, no
network, a timeout), you get a sentence saying why and nothing else changes.
See [docs/adr/0003](adr/0003-a-model-may-comment-but-never-block.md),
[docs/adr/0006](adr/0006-the-judge-uses-your-own-claude-login-and-is-on-by-default.md)
and [docs/adr/0007](adr/0007-claude-reads-the-code-but-only-coda-can-block.md).

To find out how often Claude is wrong before anything depends on it, run
`coda review`: it lists what Claude said, you mark each `--mark ID right` or
`wrong`, and it reports the mistake rate once about 20 claims are reviewed.

```
{"judge": "auto"}      # in .coda.json: auto (default) | claude | api | off
```

* `auto`: your `claude` command if installed, else the API if a key exists.
* `claude`: only your `claude` login. `api`: only the Anthropic API, with
  `ANTHROPIC_API_KEY` from the environment or a `.env` file in the project (or
  `~/.coda/.env`); make sure `.env` is in your `.gitignore`.
* `off` turns it off. `coda doctor` shows what it will do.

**What leaves your machine:** when the judge runs, the text of the plan items
and the **contents of your project's files** (not only the diff) are sent to
Anthropic through your Claude Code account, because Claude reads the code to
answer. Only files git tracks, or would track (not ignored ones), are copied.
Files that look like secrets (`.env*`, keys, `*.pem`, anything named
credentials or secrets, Terraform state) or contain a private key, symbolic
links, binary files and files over 200 KB are never copied. Commit subjects
are included. The copy lives in a temporary folder that is deleted afterwards;
the nested run has no write or shell tools, hooks are off, and no session file
is left. Turn it all off with `"judge": "off"`. An API key, if you use one, is
never logged or recorded.
