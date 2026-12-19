"""Entry point for the Coda Stop hook.

Pipeline so far: read the payload, normalize it through the host adapter,
run the prefilter. A stop with no completion claim ends here, before any
plan, extraction or check module is imported. A stop with a claim also ends
here for now, because there is nothing to check yet.

Only the standard library may be imported at module level. The `coda`
package is imported inside `main`, after the Python version check.
"""

import sys

if sys.version_info < (3, 9):
    sys.exit(77)  # Tells bin/coda-hook to try the next interpreter.

import json
import os

# Startup time is the budget on a no-claim stop (median < 80 ms), so heavy
# stdlib modules (datetime, pathlib, traceback) are imported only on the
# debug path, and dataclasses are avoided on the hook path altogether.
_MAX_PAYLOAD_BYTES = 1024 * 1024
_BLOCK_VIA_EXIT_CODE = 42  # bin/coda-hook turns this into the host's exit 2.
_DEBUG_ENV = 'CODA_DEBUG'
_HOME_ENV = 'CODA_HOME'
_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def _debug_enabled() -> bool:
    return os.environ.get(_DEBUG_ENV) == '1'


def _log_path() -> str:
    """Returns the debug log location, honoring CODA_HOME."""
    base = (os.environ.get(_HOME_ENV)
            or os.path.join(os.path.expanduser('~'), '.coda'))
    return os.path.join(base, 'debug.log')


def _debug_log(kind: str, **fields: object) -> None:
    """Appends one JSON line to the debug log when CODA_DEBUG=1."""
    if not _debug_enabled():
        return
    import datetime
    path = _log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    entry = {
        'ts': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'kind': kind,
        **fields,
    }
    with open(path, 'a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(entry) + '\n')


def _log_payload(raw_payload: str) -> None:
    try:
        payload = json.loads(raw_payload)
    except ValueError:
        payload = None
    _debug_log('payload', payload=payload,
               raw=raw_payload if payload is None else None)


def _run() -> int:
    """Runs the pipeline; returns the exit code (0, or 2 in exit2 mode)."""
    if os.environ.get('CODA_NESTED'):
        return 0  # Coda's own nested `claude -p`: never check the checker.
    sys.path.insert(0, _PLUGIN_ROOT)
    from coda import prefilter
    from coda.adapters import claude_code

    raw_payload = sys.stdin.read(_MAX_PAYLOAD_BYTES)
    _log_payload(raw_payload)

    event = claude_code.parse_stop_event(raw_payload)
    if event is None:
        _debug_log('adapter', event=None)
        return 0

    decision = prefilter.scan(event.last_message)
    _debug_log('prefilter', session_id=event.session_id,
               claimed=decision.claimed, matches=list(decision.matches))
    if not decision.claimed:
        from coda import telemetry
        if telemetry.wants(telemetry.mode(event.cwd), telemetry.IDLE):
            sys.stdout.write(telemetry.message(telemetry.idle_line()))
            sys.stdout.flush()
        return 0

    from coda import pipeline  # Imported only once there is a claim to check.
    outcome = pipeline.run(event)
    _debug_log('outcome', exit_code=outcome.exit_code,
               stdout=outcome.stdout, stderr=outcome.stderr)
    if outcome.stdout:
        sys.stdout.write(outcome.stdout)
        sys.stdout.flush()
    if outcome.stderr:
        sys.stderr.write(outcome.stderr)
        sys.stderr.flush()
    return _BLOCK_VIA_EXIT_CODE if outcome.exit_code == 2 else 0


def main() -> int:
    """Runs the hook. Exits 0 on any failure so Coda never breaks a session."""
    try:
        return _run()
    except Exception:  # pylint: disable=broad-except
        # Isolation boundary: Coda's own bugs must not reach the host.
        try:
            import traceback
            _debug_log('error', traceback=traceback.format_exc())
            from coda import safety
            safety.log_error(None, 'hook entry point')
        except Exception:  # pylint: disable=broad-except
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
