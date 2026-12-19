# Shadow mode records would-block only and never changes counters

Every time Coda blocked a real agent so far, the agent was right and Coda was wrong, so we needed a way to run on real projects without interrupting anyone. Shadow mode runs every check and writes the audit trail, but prints nothing, blocks nothing, and leaves rounds, time spent and the released flag untouched; each claim is recorded as `shadow-block` (it would have blocked) or `silent`.

**Considered options.** Simulate rounds with separate shadow counters so the log could also say "would have released after three rounds": rejected, because a release only exists because an agent keeps answering blocks, and in shadow mode it never sees one; the extra state would add nothing to the question that matters (how often would Coda interrupt, and was it right?).

**Consequences.** (Shadow mode also stays silent when Coda shows a line after each turn; see ADR 0005.) The record shows whether Coda would have interrupted, not how an enforced session would have ended. A session can be moved between shadow and enforce at any time; enforce then starts from round zero. The default stays enforce.
