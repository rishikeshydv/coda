# Retry with backoff

## Context
The client gives up on the first failure, which breaks flaky networks.

## Steps
- Add `RetryPolicy` to `src/client/retry.py` with exponential backoff
- Wire `RetryPolicy` into `Client.send` in `src/client/client.py`
- Add `test_backoff_doubles` in `tests/test_retry.py`
- Run `pytest tests/test_retry.py` and confirm it passes
- Update the README to explain the new behaviour

## Risks
- `RetryPolicy` may retry non-idempotent calls
