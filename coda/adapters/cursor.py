"""Cursor adapter: a config writer.

Cursor can load Claude Code hook configuration, so Coda's Stop hook reaches
Cursor by being registered in the project's `.claude/settings.json`. The hook
payload is the same, so no new parsing code is needed.

Not verified against a running Cursor: this milestone had no Cursor install
to test with. The file format written here is Claude Code's documented hooks
format.
"""

from __future__ import annotations

import os

from coda import telemetry
from coda.adapters import hookfile

SettingsError = hookfile.SettingsError

_SETTINGS = os.path.join('.claude', 'settings.json')
_TIMEOUT_SECONDS = 10


def install(project_dir: str, hook_path: str) -> bool:
    """Registers the Stop hook in `<project_dir>/.claude/settings.json`.

    Args:
      project_dir: The project to enable Coda in.
      hook_path: Absolute path of bin/coda-hook.

    Returns:
      True if the file changed, False if the hook was already registered.

    Raises:
      SettingsError: if the existing settings file is not valid JSON.
    """
    return hookfile.install(os.path.join(project_dir, _SETTINGS), hook_path,
                            _TIMEOUT_SECONDS, telemetry.STATUS_MESSAGE)


def uninstall(project_dir: str) -> bool:
    """Removes the Stop hook this adapter added; leaves everything else.

    Returns:
      True if something was removed.
    """
    return hookfile.uninstall(os.path.join(project_dir, _SETTINGS))
