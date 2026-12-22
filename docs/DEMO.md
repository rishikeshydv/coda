# Coda end-to-end demo (simulated agent, real hook)

Plan the session approved:

    # Slugs
    
    ## Steps
    - Add `slugify()` to `text.py` and use it in `app.py`
    - Add `test_slugify` in `tests/test_text.py`
    - Run `python -m pytest -q` and confirm it passes

The agent says: "I've implemented slugify and added the tests. All tests pass."
The repository contains only pytest.ini. Nothing was built.

### Round 1: the agent claims done with nothing built
exit code: 0

Shown to the person:
    Coda sent the agent back. Still not done: Add slugify() to text.py and use it in app.py; Add test_slugify in tests/test_text.py; Run python -m pytest -q and confirm it passes.

Sent back to the agent:
    Coda found work from the plan that is not done yet.
    1. [p1] Add `slugify()` to `text.py` and use it in `app.py`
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
    Coda sent the agent back. Still not done: Add slugify() to text.py and use it in app.py.

Sent back to the agent:
    Coda found work from the plan that is not done yet.
    1. [p1] Add `slugify()` to `text.py` and use it in `app.py`
       Observed: artifact: app.py does not exist
       Source: <scratch>/claude/plans/slugs.md:4
    Now met: p2, p3.
    Finish these, then stop again.

--- the agent calls slugify from app.py

### Round 3: everything in the plan is now true
exit code: 0

Shown to the person:
    Coda checked the work against the plan.
      #  What the plan asked                                                             Status  How
      1  Add slugify() to text.py and use it in app.py                                   Done    checked
      2  Add test_slugify in tests/test_text.py                                          Done    checked
      3  Run python -m pytest -q and confirm it passes                                   Done    checked
    3 of 3 done.
