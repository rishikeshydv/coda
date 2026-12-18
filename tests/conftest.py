"""Shared fixtures: an isolated Coda home and a ready-made Stop event."""

import pytest

from coda.adapters import claude_code


@pytest.fixture
def coda_env(tmp_path, monkeypatch):
    """Points Coda's state and Claude's config at throwaway directories."""
    monkeypatch.setenv('CODA_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    for name in ('CODA_MAX_ROUNDS', 'CODA_BUDGET_SECONDS',
                 'CODA_CHECK_TIMEOUT', 'CODA_SENSITIVITY', 'CODA_BLOCK_MODE',
                 'CODA_MODE', 'CODA_STRICT_REACHABILITY', 'CODA_DEBUG',
                 'CODA_JUDGE', 'CODA_JUDGE_MODEL', 'ANTHROPIC_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / 'repo').mkdir()
    return tmp_path


@pytest.fixture
def event(coda_env):
    """A completion-claim Stop event for session 'sess-1'."""
    return claude_code.StopEvent('sess-1', str(coda_env / 'repo'), False,
                                 "I've fixed it. All tests pass.")
