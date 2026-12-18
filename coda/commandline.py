"""Splits a command line the way a shell would, including its comments.

Plans often write a command with a trailing note, such as
`python3 scripts/verify.py --task t.md   # must end RESULT: DONE`. A shell
ignores everything from a `#` that starts a word; `shlex.split` does not, so
the note was passed to the program as arguments and a correct command failed.
"""

from __future__ import annotations

import shlex


def split(command: str) -> list[str]:
    """Splits `command` into arguments, dropping a trailing shell comment.

    A comment starts at the first argument that begins with `#`, as in a
    shell. A `#` inside a word (`file#1`) is not a comment.

    Args:
      command: The command line.

    Returns:
      The arguments before any comment.

    Raises:
      ValueError: If the command has unbalanced quotes.
    """
    tokens = shlex.split(command)
    for position, token in enumerate(tokens):
        if token.startswith('#'):
            return tokens[:position]
    return tokens
