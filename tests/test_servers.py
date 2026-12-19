"""A command that starts a server must never be run as a check.

A check waits for the command to finish; a server never does, so Coda ran one
until its time limit (108 seconds in a real session) and then reported a
failure. These commands are refused with a plain reason instead.
"""

import pytest

from coda.checkers import execution


@pytest.mark.parametrize('command', [
    'uv run uvicorn todo_api.main:app --reload',
    'uvicorn app.main:app',
    'gunicorn app:app',
    'flask run',
    'python manage.py runserver',
    'python -m http.server 8000',
    'npm start',
    'npm run dev',
    'pnpm dev',
    'yarn start',
    'next dev',
    'vite',
    'vite dev',
    'nodemon server.js',
    'docker compose up',
    'docker-compose up -d',
    'rails server',
    'pytest --watch',
    'jest --watchAll',
])
def test_commands_that_start_a_server_are_refused(command):
    assert execution.blocked_reason(command) is not None


@pytest.mark.parametrize('command', [
    'uvicorn app.main:app',
    'npm run dev',
    'flask run',
    'python -m http.server',
])
def test_the_reason_says_it_keeps_running(command):
    # (Some of these may be refused for another reason first, such as `docker`
    # being networked; the ones listed here are refused only as servers.)
    assert 'keeps running' in execution.blocked_reason(command)


@pytest.mark.parametrize('command', [
    'uv run pytest',
    'pytest -q',
    'npm test',
    'npm run build',
    'npm run lint',
    'vite build',
    'next build',
    'cargo test',
    'go test ./...',
    'make test',
    'python3 -m pytest -q tests',
    'ruff check .',
])
def test_ordinary_commands_are_not_mistaken_for_servers(command):
    assert execution.blocked_reason(command) is None
