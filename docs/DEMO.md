# Coda end-to-end demo (simulated agent, real hook)

Plan the session approved:

    # Slugs
    
    ## Steps
    - Add `slugify()` to `text.py`
    - Add `test_slugify` in `tests/test_text.py`
    - Run `python -m pytest -q` and confirm it passes

The agent says: "I've implemented slugify and added the tests. All tests pass."
The repository contains only pytest.ini. Nothing was built.

### Round 1: the agent claims done with nothing built
exit code: 0

Shown to the person:
    Coda sent the agent back: 3 plan items still unmet.

Sent back to the agent:
    Coda found work from the plan that is not done yet.
    1. [p1] Add `slugify()` to `text.py`
       Observed: artifact: text.py does not exist
       Source: <scratch>/claude/plans/slugs.md:4
    2. [p2] Add `test_slugify` in `tests/test_text.py`
       Observed: artifact: tests/test_text.py does not exist
       Source: <scratch>/claude/plans/slugs.md:5
    3. [p3] Run `python -m pytest -q` and confirm it passes
       Observed: execution: exit=5; output tail: no tests ran in 0.00s
       Source: <scratch>/claude/plans/slugs.md:6
    Finish these, then stop again.

--- the agent writes text.py and the test, but wires nothing in

### Round 2: the work exists, but slugify has no caller
exit code: 0

Shown to the person:
    Coda sent the agent back: 1 plan item still unmet.

Sent back to the agent:
    Coda found work from the plan that is not done yet.
    1. [p1] Add `slugify()` to `text.py`
       Observed: reachability: no caller of slugify outside its own module, tests and demo directories (0 files scanned)
       Source: <scratch>/claude/plans/slugs.md:4
    Now met: p2, p3.
    Finish these, then stop again.

--- the agent calls slugify from app.py

### Round 3: everything in the plan is now true
exit code: 0
(no output at all)
