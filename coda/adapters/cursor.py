"""Cursor adapter: a config writer.

Cursor can load Claude Code hook configuration, so Coda's Stop hook reaches
Cursor by being registered in the project's `.claude/settings.json`. The hook
payload is the same, so no new parsing code is needed.

Everything here is idempotent and conservative: it merges into existing
settings, removes only the entries it added, and refuses to touch a settings
file it cannot parse.

Not verified against a running Cursor: this milestone had no Cursor install
to test with. The file format written here is Claude Code's documented hooks
format.
"""

from __future__ import annotations

import json
import os

_SETTINGS = os.path.join('.claude', 'settings.json')
_MARKER = 'coda-hook'


class SettingsError(Exception):
    """The settings file exists but cannot be safely edited."""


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
    path = os.path.join(project_dir, _SETTINGS)
    settings = _load(path)
    stop = settings.setdefault('hooks', {}).setdefault('Stop', [])
    if any(_is_ours(entry) for entry in stop):
        return False
    stop.append({'hooks': [{'type': 'command', 'command': hook_path,
                            'timeout': 10}]})
    _save(path, settings)
    return True


def uninstall(project_dir: str) -> bool:
    """Removes the Stop hook this adapter added; leaves everything else.

    Returns:
      True if something was removed.
    """
    path = os.path.join(project_dir, _SETTINGS)
    if not os.path.exists(path):
        return False
    settings = _load(path)
    hooks = settings.get('hooks', {})
    stop = hooks.get('Stop', [])
    kept = []
    for entry in stop:
        remaining = [hook for hook in entry.get('hooks', [])
                     if _MARKER not in str(hook.get('command', ''))]
        if remaining:
            kept.append({**entry, 'hooks': remaining})
        elif not _is_ours(entry):
            kept.append(entry)
    if kept == stop:
        return False
    if kept:
        hooks['Stop'] = kept
    else:
        hooks.pop('Stop', None)
    if not hooks:
        settings.pop('hooks', None)
    if settings:
        _save(path, settings)
    else:
        os.remove(path)
    return True


def _is_ours(entry: object) -> bool:
    return isinstance(entry, dict) and any(
        _MARKER in str(hook.get('command', ''))
        for hook in entry.get('hooks', []) if isinstance(hook, dict))


def _load(path: str) -> dict:
    try:
        with open(path, 'r', encoding='utf-8') as settings_file:
            settings = json.load(settings_file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise SettingsError(f'cannot read {path}: {error}') from error
    if not isinstance(settings, dict):
        raise SettingsError(f'{path} is not a JSON object')
    return settings


def _save(path: str, settings: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f'{path}.coda-tmp'
    with open(temp, 'w', encoding='utf-8') as settings_file:
        json.dump(settings, settings_file, indent=2)
        settings_file.write('\n')
    os.replace(temp, path)
