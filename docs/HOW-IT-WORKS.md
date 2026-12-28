# How Coda works

What happens on every Stop event, from "I'm done" to a verdict.

On every Stop event:

1. **Prefilter.** Does the agent's final message claim to be finished? Code
   blocks, quotes and "not done yet" are ignored. No claim: exit silently, in
   a median of tens of milliseconds.
2. **Plan.** While a session is still in plan mode there is nothing to check:
   a plan is only a proposal until you approve it. After approval, Coda uses
   the approved plan text. It also uses the tickets the session was actually
   handed (a `.scratch/` ticket file you named or the session wrote, or an
   issue shown with `gh issue view`), falling back to the newest plan or the
   branch's tickets. Nothing found: stay silent, but `coda log` records "claim
   seen, nothing to check" so you can tell it ran.
3. **Punchlist.** Turn the plan into checkable items, once per plan. Only
   items phrased as an action on a named file, function or command can block.
4. **Checks**, deterministic, in **Python,
   TypeScript/JavaScript, Go and Rust** (see "Languages" below):
   - *artifact*: does the named file/function/class/export exist? (Names in
     comments and strings never count; skipped or ignored tests don't count
     as tests.)
   - *execution*: run the command the plan named; keep the exit code and
     output tail. Destructive or networked commands are refused.
   - *reachability*: does anything outside tests, demos and its own module
     actually use what was built? This **blocks only when the plan asks for
     use** ("wire X into Y", "use X in Z"). If the plan only said "add X",
     a missing caller is an advisory note and never blocks (library code
     often has no caller yet). Set `strict_reachability` to block on it.
   - *sensitivity* (opt-in): change the changed lines and see whether any test
     notices.
   - *suite*: a criterion such as "the whole suite is green" runs the
     project's own tests (your `test_command`, else `make test`, else the
     language's runner). If the tests cannot even start, that is "could not
     check", never a block.
   - *judge* (opt-in, advisory only): see "Model judge" below.
5. **Report.** Unmet items go back to the agent. After 3 rounds or 120 seconds
   of Coda's own checking, Coda lets the agent stop and tells you in one line
   what was still unmet.

Rules that never bend: any error or timeout exits 0; no model in the
blocking path; nothing below the host adapter reads the agent's words; quiet
toward the agent on success (the person gets one line, the agent gets
nothing); bounded rounds and time; standard library only on the hook path.
