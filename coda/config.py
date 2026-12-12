"""Coda settings: conservative defaults, overridable per repository or env."""

from __future__ import annotations

import json
import os

_DEFAULT_DEMO_DIRS = ('demo', 'demos', 'example', 'examples', 'playground',
                      'scratch', 'sandbox')


class Config:
    """Settings for one run.

    Attributes:
      max_rounds: How many times Coda may send the agent back (default 3).
      budget_seconds: Total time Coda's own checks may use across all rounds
        of a session (default 120).
      check_timeout: Seconds one check may run (default 30).
      sensitivity: Whether the (slow) mutation checker runs. Off by default.
      sensitivity_max_mutants: Mutants tried per item.
      sensitivity_seconds: Wall-clock cap per sensitivity item.
      demo_dirs: Directory names whose code never counts as a caller.
      public_api: Symbol names intended for external consumers; reachability
        reports them `uncheckable` rather than demanding an internal caller.
      block_mode: 'json' (decision:block on stdout) or 'exit2' (stderr).
      test_command: argv used to run tests for mutation checks.
    """

    def __init__(self):
        self.max_rounds = 3
        self.budget_seconds = 120.0
        self.check_timeout = 30.0
        self.sensitivity = False
        self.sensitivity_max_mutants = 8
        self.sensitivity_seconds = 60.0
        self.demo_dirs = _DEFAULT_DEMO_DIRS
        self.public_api = ()
        self.allow_execution = True  # `coda replay` turns this off.
        self.block_mode = 'json'
        self.test_command = None


_FILE_KEYS = {
    'max_rounds': int, 'budget_seconds': float, 'check_timeout': float,
    'sensitivity': bool, 'sensitivity_max_mutants': int,
    'sensitivity_seconds': float, 'block_mode': str,
}
_ENV_KEYS = {
    'CODA_MAX_ROUNDS': 'max_rounds', 'CODA_BUDGET_SECONDS': 'budget_seconds',
    'CODA_CHECK_TIMEOUT': 'check_timeout', 'CODA_SENSITIVITY': 'sensitivity',
    'CODA_BLOCK_MODE': 'block_mode',
}


def load(cwd: str) -> Config:
    """Builds a Config from defaults, <cwd>/.coda.json, then CODA_* env.

    Bad values are ignored rather than raised: a typo in a settings file must
    not break a session.
    """
    config = Config()
    data = _read_json(os.path.join(cwd, '.coda.json')) if cwd else {}
    for key, kind in _FILE_KEYS.items():
        if key in data:
            _assign(config, key, kind, data[key])
    demo_dirs = data.get('demo_dirs')
    if isinstance(demo_dirs, list) and all(
            isinstance(d, str) for d in demo_dirs):
        config.demo_dirs = tuple(demo_dirs)
    public_api = data.get('public_api')
    if isinstance(public_api, list) and all(
            isinstance(n, str) for n in public_api):
        config.public_api = tuple(public_api)
    command = data.get('test_command')
    if isinstance(command, list) and all(isinstance(c, str) for c in command):
        config.test_command = command
    for env_name, key in _ENV_KEYS.items():
        if env_name in os.environ:
            _assign(config, key, _FILE_KEYS[key], os.environ[env_name])
    return config


def _assign(config: Config, key: str, kind: type, value: object) -> None:
    try:
        if kind is bool:
            if isinstance(value, str):
                value = value.strip().lower() in ('1', 'true', 'yes', 'on')
            value = bool(value)
        else:
            value = kind(value)
    except (TypeError, ValueError):
        return
    if key == 'block_mode' and value not in ('json', 'exit2'):
        return
    if kind in (int, float) and value <= 0:
        return
    setattr(config, key, value)


def _read_json(path: str) -> dict:
    try:
        with open(path, 'r', encoding='utf-8') as settings:
            data = json.load(settings)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
