"""Registers Coda's Stop hook in a JSON hooks file.

Claude Code settings, Cursor (which loads them) and Codex's `hooks.json` all
declare a Stop hook the same way: `hooks.Stop` is a list of groups, each with
a `hooks` list of command handlers. This module edits such a file.

Everything is idempotent and conservative: it merges into what is there,
removes only the entries it added, and refuses to touch a file it cannot
parse.
"""

from __future__ import annotations

import json
import os

_MARKER = 'coda-hook'


class SettingsError(Exception):
    """The hooks file exists but cannot be safely edited."""


def install(path: str, hook_path: str, timeout: int,
            status_message: str) -> bool:
    """Registers the Stop hook in the JSON file at `path`.

    Args:
      path: The hooks file (created if missing).
      hook_path: Absolute path of bin/coda-hook.
      timeout: Seconds the host may wait for the hook.
      status_message: The spinner label the host shows while the hook runs.

    Returns:
      True if the file changed, False if the hook was already registered.

    Raises:
      SettingsError: If the existing file is not a valid JSON object.
    """
    settings = _load(path)
    stop = settings.setdefault('hooks', {}).setdefault('Stop', [])
    if any(_is_ours(entry) for entry in stop):
        return False
    stop.append({'hooks': [{'type': 'command', 'command': hook_path,
                            'timeout': timeout,
                            'statusMessage': status_message}]})
    _save(path, settings)
    return True


def uninstall(path: str) -> bool:
    """Removes the Stop hook this module added; leaves everything else.

    Args:
      path: The hooks file.

    Returns:
      True if something was removed.

    Raises:
      SettingsError: If the existing file is not a valid JSON object.
    """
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
