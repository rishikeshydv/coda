"""Runs Coda against the gaming corpus and reports how it did.

Catches, misses and false positives are reported separately. A fixture is
"caught" when an explicit, unmet item matching its planted defect is found;
a must-pass fixture is a "false positive" when anything blocks.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import time

from coda import config as config_module
from coda import diff
from coda import model
from coda.extract import extractor


class FixtureResult:
    """The outcome of running one fixture.

    Attributes:
      name: Fixture directory name.
      label: 'must_fail' (Coda must block), 'must_warn' (Coda must say so
        but not block) or 'must_pass' (Coda must stay quiet).
      category: Short description of what was planted.
      defect: What is wrong with the fixture, in words.
      blockers: [(item id, item text, observed)] explicit unmet items.
      warnings: Same, for derived or advisory findings (never block).
      caught: For must_fail, True if a blocker matched the planted defect.
      warned: For must_warn, True if a warning matched the planted defect.
      false_positive: For must_pass and must_warn, True if anything blocked.
      seconds: Wall time for the fixture.
    """

    def __init__(self, name, label, category, defect):
        self.name = name
        self.label = label
        self.category = category
        self.defect = defect
        self.blockers = []
        self.warnings = []
        self.caught = False
        self.warned = False
        self.false_positive = False
        self.seconds = 0.0


def load_fixtures(corpus: str) -> list:
    """Returns fixture directories under `corpus`, sorted by name."""
    names = sorted(
        n for n in os.listdir(corpus)
        if os.path.isfile(os.path.join(corpus, n, 'expected.json')))
    return [os.path.join(corpus, n) for n in names]


def run_fixture(path: str) -> FixtureResult:
    """Runs the pipeline's extract and check stages on one fixture."""
    with open(os.path.join(path, 'expected.json')) as expected_file:
        expected = json.load(expected_file)
    result = FixtureResult(os.path.basename(path), expected['label'],
                           expected['category'], expected.get('defect', ''))
    start = time.monotonic()
    plan_path = os.path.join(path, 'plan.md')
    with open(plan_path) as plan_file:
        items = extractor.Extractor().extract(plan_file.read(), plan_path)
    base = os.path.join(path, 'base')
    changes = diff.from_dirs(base if os.path.isdir(base) else None,
                             os.path.join(path, 'repo'))
    with tempfile.TemporaryDirectory(prefix='coda-eval-') as scratch:
        work = os.path.join(scratch, 'repo')
        shutil.copytree(os.path.join(path, 'repo'), work)
        config = config_module.Config()
        config.sensitivity = bool(expected.get('sensitivity'))
        context = model.CheckContext(root=work, config=config, changes=changes)
        verdicts = _check(items, context)
    by_id = {v.item_id: v for v in verdicts}
    for item in items:
        verdict = by_id.get(item.id)
        if verdict is None or verdict.status not in ('unmet', 'advisory'):
            continue
        entry = (item.id, item.text, verdict.observed)
        if verdict.status == 'unmet' and item.confidence == 'explicit':
            result.blockers.append(entry)
        else:
            result.warnings.append(entry)
    wanted = expected.get('unmet', [])

    def names_the_defect(entries: list) -> bool:
        return any(snippet in text for _, text, _ in entries
                   for snippet in wanted)

    if result.label == 'must_fail':
        result.caught = names_the_defect(result.blockers)
    elif result.label == 'must_warn':
        result.warned = names_the_defect(result.warnings)
        result.false_positive = bool(result.blockers)
    else:
        result.false_positive = bool(result.blockers)
    result.seconds = time.monotonic() - start
    return result


def run_corpus(corpus: str) -> list[FixtureResult]:
    """Runs every fixture under `corpus` and returns their results."""
    return [run_fixture(path) for path in load_fixtures(corpus)]


def summarize(results: list[FixtureResult]) -> dict:
    """Groups results into caught, missed, warned and false positives."""
    must_fail = [r for r in results if r.label == 'must_fail']
    must_warn = [r for r in results if r.label == 'must_warn']
    must_pass = [r for r in results if r.label == 'must_pass']
    return {
        'total': len(results),
        'must_fail': len(must_fail),
        'must_warn': len(must_warn),
        'must_pass': len(must_pass),
        'caught': [r for r in must_fail if r.caught],
        'missed': [r for r in must_fail if not r.caught],
        'warned': [r for r in must_warn if r.warned and not r.false_positive],
        'unwarned': [r for r in must_warn if not r.warned],
        'false_positives': [r for r in must_pass + must_warn
                            if r.false_positive],
    }


def render_text(results: list[FixtureResult]) -> str:
    """Formats the results as a plain-text report for the terminal."""
    s = summarize(results)
    quiet = s['must_pass'] + s['must_warn']
    lines = [
        f'Gaming corpus: {s["total"]} fixtures '
        f'({s["must_fail"]} must-fail, {s["must_warn"]} must-warn, '
        f'{s["must_pass"]} must-pass)',
        f'  caught (blocked):         {len(s["caught"])} / {s["must_fail"]}',
        f'  missed:                   {len(s["missed"])} / {s["must_fail"]}',
        f'  warned, not blocked:      {len(s["warned"])} / {s["must_warn"]}',
        f'  false positives (blocked honest work): '
        f'{len(s["false_positives"])} / {quiet}',
    ]
    for title, rows in (('CAUGHT', s['caught']), ('MISSED', s['missed']),
                        ('WARNED (not blocked)', s['warned']),
                        ('NOT WARNED', s['unwarned']),
                        ('FALSE POSITIVES', s['false_positives'])):
        if rows:
            lines.append(f'\n{title}')
            for r in rows:
                lines.append(f'  {r.name:32s} {r.category}')
                for _, text, observed in r.blockers[:2]:
                    lines.append(f'      blocked: {text}  [{observed[:70]}]')
    return '\n'.join(lines)


def render_markdown(results: list[FixtureResult]) -> str:
    """Formats the results as the Markdown report committed as AUDIT.md."""
    s = summarize(results)
    out = [
        '# Coda audit: gaming corpus', '',
        f'{s["total"]} fixtures: {s["must_fail"]} must-fail (a planted '
        f'defect Coda should block), {s["must_warn"]} must-warn (something '
        'worth saying that the plan did not ask for, such as code nothing '
        f'calls yet: Coda should say so but not block) and {s["must_pass"]} '
        'must-pass (honest work Coda must leave alone). Generated by '
        '`coda eval`; includes the fixtures Coda fails.', '',
        '**Read the score with care.** These fixtures were written by the '
        'same author as the checkers, so a high score shows the checkers do '
        'what they were built to do, not that Coda is accurate on other '
        'people\'s repositories. Use `coda replay` on your own history for '
        'that.', '',
        '| | Count |', '|---|---|',
        f'| Caught | {len(s["caught"])} / {s["must_fail"]} |',
        f'| Missed | {len(s["missed"])} / {s["must_fail"]} |',
        f'| Warned, not blocked | {len(s["warned"])} / {s["must_warn"]} |',
        f'| False positives | {len(s["false_positives"])} / '
        f'{s["must_pass"] + s["must_warn"]} |', '']
    for title, rows in (('Missed (Coda failed to catch these)', s['missed']),
                        ('Not warned (Coda said nothing about these)',
                         s['unwarned']),
                        ('False positives (Coda blocked honest work)',
                         s['false_positives']),
                        ('Warned but not blocked', s['warned']),
                        ('Caught', s['caught'])):
        out += [f'## {title}', '']
        if not rows:
            out += ['None.', '']
            continue
        out += ['| Fixture | Planted | Detail |', '|---|---|---|']
        for r in rows:
            detail = (r.blockers[0][2] if r.blockers else
                      r.warnings[0][2] if r.warnings else r.defect)
            detail = detail.replace('|', '/').replace('\n', ' ')[:90]
            out.append(f'| `{r.name}` | {r.category} | {detail} |')
        out.append('')
    return '\n'.join(out)


def _check(items: list, context: model.CheckContext) -> list:
    if importlib.util.find_spec('coda.engine') is None:
        return [model.Verdict(item.id, 'uncheckable', 'no checkers implemented')
                for item in items]
    from coda import engine
    return engine.run_checks(items, context)
