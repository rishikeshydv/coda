"""Codex adapter: registers Coda's Stop hook in Codex's `hooks.json`.

Codex sends its Stop hook the same fields Claude Code does that Coda reads
(`session_id`, `cwd`, `stop_hook_active`, `last_assistant_message`) plus
`permission_mode`, which is `plan` while the session is still planning. So the
payload is parsed by `claude_code.parse_stop_event`, and a block is the same
`{"decision": "block", "reason": ...}` JSON, which Codex turns into a
continuation prompt for the agent.

Where the file goes (from Codex's hooks documentation):

* user:    `$CODEX_HOME/hooks.json`, default `~/.codex/hooks.json`
* project: `<project>/.codex/hooks.json`, loaded only in a trusted project

Codex will not run a hook until the person has reviewed and trusted it:
after `coda install --host codex`, open `/hooks` in Codex and trust the Coda
hook. Coda never bypasses that check.

Not verified against a running Codex: the registration format and payload
fields come from the documentation, and a live run needs the trust step above.
"""

from __future__ import annotations

import os

from coda import telemetry
from coda.adapters import hookfile

SettingsError = hookfile.SettingsError

_TIMEOUT_SECONDS = 1800  # Above Coda's own 1700 s ceiling, like the plugin.


def hooks_path(project_dir: str | None = None) -> str:
    """Returns the hooks file to edit.

    Args:
      project_dir: A project directory for a project-level hook, or None for
        the user-level file.

    Returns:
      `<project>/.codex/hooks.json`, or `$CODEX_HOME/hooks.json`
      (default `~/.codex/hooks.json`).
    """
    if project_dir:
        return os.path.join(project_dir, '.codex', 'hooks.json')
    home = os.environ.get('CODEX_HOME') or os.path.join(
        os.path.expanduser('~'), '.codex')
    return os.path.join(home, 'hooks.json')


def install(path: str, hook_path: str) -> bool:
    """Registers the Stop hook in the Codex hooks file at `path`.

    Returns:
      True if the file changed, False if the hook was already registered.

    Raises:
      SettingsError: If the existing file is not valid JSON.
    """
    return hookfile.install(path, hook_path, _TIMEOUT_SECONDS,
                            telemetry.STATUS_MESSAGE)


def uninstall(path: str) -> bool:
    """Removes the Stop hook this adapter added; leaves everything else.

    Returns:
      True if something was removed.
    """
    return hookfile.uninstall(path)
