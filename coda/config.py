"""Coda settings: conservative defaults, overridable per repository or env."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from coda import commandline
from coda import paths
from coda import telemetry

if TYPE_CHECKING:  # model imports config for its own annotations.
    from coda import model

JUDGE_SETTINGS = ('auto', 'claude', 'api', 'off')
JUDGE_DEFAULT = 'auto'
_DEFAULT_DEMO_DIRS = ('demo', 'demos', 'example', 'examples', 'playground',
                      'scratch', 'sandbox')

# Seconds a single check may run, by the tool the plan's command starts with.
# A compiler-driven build or test run is routinely minutes, not seconds, so a
# single fixed limit would turn every `cargo test` into a timeout. These are
# caps, not expectations: a fast run still finishes fast. Override any of them
# with {"timeouts": {"cargo": 900}} in .coda.json.
DEFAULT_TOOL_TIMEOUTS = {
    'cargo': 600, 'rustc': 600, 'maturin': 600,
    'go': 300, 'golangci-lint': 300, 'staticcheck': 120, 'gofmt': 60,
    'npm': 180, 'pnpm': 180, 'yarn': 180, 'npx': 180, 'tsc': 180,
    'jest': 180, 'vitest': 180, 'deno': 180, 'bun': 120, 'node': 120,
    'make': 300, 'tox': 300, 'nox': 300, 'mvn': 600, 'gradle': 600,
    'pytest': 120, 'mypy': 120, 'ruff': 60, 'uv': 120, 'poetry': 120,
    'python': 120, 'python3': 120,
}
# A hook invocation never runs longer than this, whatever the budget says;
# hooks/hooks.json gives the host a timeout just above it.
MAX_RUN_SECONDS = 1700.0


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
      allow_execution: Whether plan-named commands may run at all.
      timeouts: Per-tool limits in seconds that override the built-in profile
        (e.g. {"cargo": 900}); see DEFAULT_TOOL_TIMEOUTS.
      budget_explicit: True if the budget was set by the user; an unset
        budget scales with the slowest tool the plan names.
      strict_reachability: If True, "nothing calls this" blocks even when the
        plan only asked for the thing to exist. Off by default: it is then
        an advisory note.
      mode: 'enforce' (the default: block and report) or 'shadow' (run every
        check and record what would have happened, but never block, print or
        change any counter).
      block_mode: 'json' (decision:block on stdout) or 'exit2' (stderr).
      test_command: argv used to run tests for mutation checks, and for a
        "the suite is green" criterion.
      judge: Whether a model gives an advisory opinion on criteria nothing
        else can check: 'auto' (the default: ask Claude Code, using the
        person's own login, if it is installed, else the API if a key
        exists), 'claude', 'api' or 'off'. Never blocks. The working-tree
        diff is sent to the model when it runs.
      judge_model: The model used for those opinions.
      telemetry: What Coda says about itself to the person: 'all' (a line
        after every turn, the default), 'claims' (only when a claim is
        checked) or 'off'. See `coda.telemetry`.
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
        self.timeouts = {}           # Per-tool overrides from .coda.json.
        self.budget_explicit = False
        self.block_mode = 'json'
        self.mode = 'enforce'
        self.strict_reachability = False
        self.test_command = None
        self.judge = JUDGE_DEFAULT
        self.judge_model = 'claude-haiku-5-5'
        self.telemetry = telemetry.DEFAULT_MODE

    def timeout_for_command(self, command: str) -> float:
        """Seconds a plan command may run, chosen by the tool it starts with.

        An explicit entry in `timeouts` wins outright. Otherwise the tool's
        built-in profile applies, but never below `check_timeout`, so raising
        the general limit also raises every tool's.
        """
        tool = tool_name(command)
        if tool in self.timeouts:
            return self.timeouts[tool]
        return max(self.check_timeout, DEFAULT_TOOL_TIMEOUTS.get(tool, 0))

    def timeout_for_check(self, check: model.Check) -> float:
        """Seconds one check may run (execution depends on its command)."""
        if check.kind == 'execution':
            return self.timeout_for_command(check.params.get('command', ''))
        if check.kind == 'sensitivity':
            return max(self.check_timeout, self.sensitivity_seconds + 5)
        return self.check_timeout

    def effective_budget(self, items: list[model.PunchlistItem]) -> float:
        """Total seconds Coda's own checking may take across all rounds.

        An explicitly configured budget is used as given. Otherwise the
        default scales with the slowest tool the plan itself names, so a plan
        that says `cargo test` is not cut off after one round.
        """
        if self.budget_explicit:
            return self.budget_seconds
        slowest = max((self.timeout_for_check(check)
                       for item in items for check in item.checks),
                      default=0.0)
        return max(self.budget_seconds, self.max_rounds * slowest)


_FILE_KEYS = {
    'max_rounds': int, 'budget_seconds': float, 'check_timeout': float,
    'sensitivity': bool, 'sensitivity_max_mutants': int,
    'sensitivity_seconds': float, 'block_mode': str, 'mode': str,
    'strict_reachability': bool, 'judge': str, 'judge_model': str,
}
_ENV_KEYS = {
    'CODA_MAX_ROUNDS': 'max_rounds', 'CODA_BUDGET_SECONDS': 'budget_seconds',
    'CODA_CHECK_TIMEOUT': 'check_timeout', 'CODA_SENSITIVITY': 'sensitivity',
    'CODA_BLOCK_MODE': 'block_mode',
    'CODA_MODE': 'mode',
    'CODA_STRICT_REACHABILITY': 'strict_reachability',
    'CODA_JUDGE': 'judge', 'CODA_JUDGE_MODEL': 'judge_model',
}


def load(cwd: str) -> Config:
    """Builds a Config from defaults, <cwd>/.coda.json, then CODA_* env.

    Bad values are ignored rather than raised: a typo in a settings file must
    not break a session.
    """
    config = Config()
    settings_path = paths.find_up(cwd, '.coda.json') if cwd else None
    data = _read_json(settings_path) if settings_path else {}
    for key, kind in _FILE_KEYS.items():
        if key in data:
            _assign(config, key, kind, data[key])
    demo_dirs = data.get('demo_dirs')
    if isinstance(demo_dirs, list) and all(
            isinstance(d, str) for d in demo_dirs):
        config.demo_dirs = tuple(demo_dirs)
    timeouts = data.get('timeouts')
    if isinstance(timeouts, dict):
        config.timeouts = {
            str(tool): float(seconds) for tool, seconds in timeouts.items()
            if isinstance(seconds, (int, float)) and seconds > 0
            and not isinstance(seconds, bool)}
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
    config.telemetry = telemetry.mode(cwd)
    config.judge = judge_setting(config.judge)
    config.budget_explicit = ('budget_seconds' in data
                              or 'CODA_BUDGET_SECONDS' in os.environ)
    return config


def judge_setting(value: object) -> str:
    """Normalises the `judge` setting to auto, claude, api or off.

    Args:
      value: What the settings file or environment gave: a boolean (true is
        `auto`, false is `off`), or one of the words above.

    Returns:
      One of JUDGE_SETTINGS. Anything unrecognised is `auto`, the default.
    """
    text = str(value).strip().lower()
    if text in JUDGE_SETTINGS:
        return text
    return 'off' if text in ('0', 'false', 'no', 'none', '') else JUDGE_DEFAULT


def tool_name(command: str) -> str:
    """The tool a command runs, e.g. 'cargo' or, for `python -m x`, 'x'."""
    try:
        tokens = commandline.split(command)
    except ValueError:
        tokens = command.split()
    if not tokens:
        return ''
    program = os.path.basename(tokens[0])
    if program in ('python', 'python3', 'py') and '-m' in tokens:
        position = tokens.index('-m') + 1
        if position < len(tokens):
            return tokens[position]
    return program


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
    if key == 'mode' and value not in ('enforce', 'shadow'):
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
