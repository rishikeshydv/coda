"""Deterministic checkers.

Each checker module exposes `check(check, item, context) -> (status, observed)`
where status is 'met', 'unmet' or 'uncheckable'. A checker that cannot decide
must say 'uncheckable'; it must never guess. Exceptions are turned into
'error' by the engine, never into 'unmet'.
"""

from __future__ import annotations

import importlib
import types

# Cheapest first. A kind whose module does not exist yet is simply skipped.
COST_ORDER = ('artifact', 'reachability', 'execution', 'sensitivity')
_MODULES = {kind: f'coda.checkers.{kind}' for kind in COST_ORDER}


def load(kind: str) -> types.ModuleType | None:
    """Returns the checker module for `kind`, or None if there is none."""
    name = _MODULES.get(kind)
    if name is None:
        return None
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name == name:
            return None
        raise


def cost_rank(kind: str) -> int:
    """Position of `kind` in the cheapest-first order (unknown kinds last)."""
    return COST_ORDER.index(kind) if kind in COST_ORDER else len(COST_ORDER)
