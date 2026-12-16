"""Shared fixtures: an isolated Coda home and stubbed pipeline stages."""

import json

import pytest

from coda import pipeline
from coda.adapters import claude_code
from coda.model import PunchlistItem, Verdict
from coda.plan import resolver
from coda.plan.sources import plan_file


@pytest.fixture
def coda_env(tmp_path, monkeypatch):
    """Points Coda's state and Claude's config at throwaway directories."""
    monkeypatch.setenv('CODA_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('CODA_CLAUDE_DIR', str(tmp_path / 'claude'))
    for name in ('CODA_MAX_ROUNDS', 'CODA_BUDGET_SECONDS',
                 'CODA_CHECK_TIMEOUT', 'CODA_SENSITIVITY', 'CODA_BLOCK_MODE',
                 'CODA_MODE', 'CODA_STRICT_REACHABILITY',
                 'CODA_DEBUG'):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / 'repo').mkdir()
    return tmp_path


@pytest.fixture
def event(coda_env):
    return claude_code.StopEvent('sess-1', str(coda_env / 'repo'), False,
                                 "I've fixed it. All tests pass.")


def make_items(*texts, confidence='explicit'):
    return [PunchlistItem(id=f'p{i}', text=text, source_ref=f'plan.md:{i}',
                          confidence=confidence)
            for i, text in enumerate(texts, start=1)]


def fake_plan(text='plan'):
    return plan_file.PlanRef('/plans/p.md', 'sha-' + text, 1.0, 'hint', text)


def make_deps(items, engine, extract_calls=None):
    """Builds pipeline Deps around fixed items and a given engine function."""
    resolution = resolver.Resolution(fake_plan(), [], '/plans', 'default',
                                     False)

    def extract(_):
        if extract_calls is not None:
            extract_calls.append(1)
        return items

    return pipeline.Deps(resolve=lambda event, previous: resolution,
                         extract=extract, engine=engine)


def always_unmet(items, context):
    return [Verdict(item.id, 'unmet', 'still missing', 'artifact')
            for item in items]


def all_met(items, context):
    return [Verdict(item.id, 'met', 'ok', 'artifact') for item in items]


def parse_stdout(outcome):
    return json.loads(outcome.stdout) if outcome.stdout else None
