# Reachability is advisory unless the plan asks for use

The "does anything call this?" check blocked correct work in three real runs (a new function with only test callers; a Rust enum variant and a method used only by tests), because library code often has no caller yet and a plan that says "add X" does not ask for one. We decided the check blocks only when the item says to wire or use the thing ("wire X into Y", "use X in Z"); for a plain "add X" a missing caller is an advisory note that never blocks. The `strict_reachability` setting restores blocking.

**Considered options.** Always block: rejected, because each false block cost an agent most of a turn budget. Never check: rejected, because it throws away the one signal that catches code built only to satisfy its own tests.

**Consequences.** Dead code that the plan never asked to be used is now only warned about; seven corpus fixtures moved from "must block" to "must warn". Anyone who wants the old behaviour must opt in.
