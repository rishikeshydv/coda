"""Stubs and builders shared by the pipeline tests."""

from __future__ import annotations

import json

from coda import model
from coda import pipeline
from coda.plan import resolver
from coda.plan.sources import plan_file


def make_items(*texts: str, confidence: str = 'explicit') -> list:
    """Builds one explicit item (no checks) per text: p1, p2, ..."""
    return [model.PunchlistItem(id=f'p{i}', text=text,
                                source_ref=f'plan.md:{i}',
                                confidence=confidence)
            for i, text in enumerate(texts, start=1)]


def fake_plan(text: str = 'plan') -> plan_file.PlanRef:
    """Returns a plan bound by transcript hint, with a hash derived from text."""
    return plan_file.PlanRef('/plans/p.md', 'sha-' + text, 1.0, 'hint', text)


def make_deps(items: list, engine, extract_calls: list | None = None
              ) -> pipeline.Deps:
    """Builds pipeline Deps around fixed items and a given engine function.

    Args:
      items: The punchlist the stubbed extractor returns.
      engine: A function (items, context) -> verdicts.
      extract_calls: If given, one entry is appended per extraction, so a
        test can count how often extraction ran.

    Returns:
      Deps whose resolver always finds one plan and whose extractor is `items`.
    """
    resolution = resolver.Resolution(fake_plan(), [], '/plans', 'default',
                                     False)

    def extract(_):
        if extract_calls is not None:
            extract_calls.append(1)
        return items

    return pipeline.Deps(resolve=lambda event, previous: resolution,
                         extract=extract, engine=engine)


def always_unmet(items: list, context) -> list:
    """An engine that finds every item unmet."""
    return [model.Verdict(item.id, 'unmet', 'still missing', 'artifact')
            for item in items]


def all_met(items: list, context) -> list:
    """An engine that finds every item met."""
    return [model.Verdict(item.id, 'met', 'ok', 'artifact') for item in items]


def parse_stdout(outcome: pipeline.Outcome) -> dict | None:
    """Parses a pipeline outcome's stdout as JSON, or None if it is empty."""
    return json.loads(outcome.stdout) if outcome.stdout else None
