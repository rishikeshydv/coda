"""Shared fixtures: an isolated Coda home and a ready-made Stop event."""

import pytest

from coda.adapters import claude_code


@pytest.fixture(autouse=True)
def _never_touch_the_real_coda_home(tmp_path_factory, monkeypatch):
    """Gives every test its own Coda state folder.

    A test that exercised a refusal once wrote `~/.coda/safety.log` on the
    developer's machine, which made "is Coda running here?" misleading. Tests
    that want a particular home (`coda_env`) override this.
    """
    monkeypatch.setenv('CODA_HOME',
                       str(tmp_path_factory.mktemp('coda-home-guard')))
    # The real plans folder must never be read either: a test that ran the
    # real hook once bound to the developer's own plan and ran its commands.
    monkeypatch.setenv('CODA_CLAUDE_DIR',
                       str(tmp_path_factory.mktemp('claude-dir-guard')))
    # Most tests assert on exactly what a block or release prints, so they run
    # with the extra "what Coda did" lines off; telemetry tests turn them on.
    monkeypatch.setenv('CODA_TELEMETRY', 'off')
    # The judge would run the real `claude` command; tests that want it
    # turn it on and inject a fake transport.
    monkeypatch.setenv('CODA_JUDGE', 'off')


@pytest.fixture
def coda_env(tmp_path, monkeypatch):
    """Points Coda's state and Claude's config at throwaway directories."""
    monkeypatch.setenv('CODA_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    for name in ('CODA_MAX_ROUNDS', 'CODA_BUDGET_SECONDS',
                 'CODA_CHECK_TIMEOUT', 'CODA_SENSITIVITY', 'CODA_BLOCK_MODE',
                 'CODA_MODE', 'CODA_STRICT_REACHABILITY', 'CODA_DEBUG',
                 'CODA_JUDGE_MODEL', 'ANTHROPIC_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    # Never the real `claude`: a test that wants the judge turns it on.
    monkeypatch.setenv('CODA_JUDGE', 'off')
    (tmp_path / 'repo').mkdir()
    return tmp_path


@pytest.fixture
def event(coda_env):
    """A completion-claim Stop event for session 'sess-1'."""
    return claude_code.StopEvent('sess-1', str(coda_env / 'repo'), False,
                                 "I've fixed it. All tests pass.")
