"""Tests for Claude reading the real code, with a fake Claude.

The snapshot, the evidence check and the rules about what Claude may change
all run for real; only the model is replaced.
"""

import json
import os
import subprocess

import pytest

from coda import config as config_module
from coda import judge
from coda import model
from coda import paths
from coda import pipeline
from coda import session
from coda import verifier
from tests import helpers


def _git(root, *args):
    subprocess.run(['git', *args], cwd=root, check=True,
                   capture_output=True,
                   env={**os.environ, 'GIT_AUTHOR_NAME': 't',
                        'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
                        'GIT_COMMITTER_EMAIL': 't@t'})


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'slug.py').write_text(
        'def slugify(text):\n    return text.strip().lower()\n')
    (tmp_path / '.gitignore').write_text('ignored.txt\n')
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'add', '-A')
    _git(tmp_path, 'commit', '-q', '-m', 'Add slugify')
    return tmp_path


def _item(item_id, text, *kinds):
    return model.PunchlistItem(item_id, text, 'p.md:1',
                               checks=[model.Check(k, {}) for k in kinds])


def _context(root):
    return model.CheckContext(root=str(root), config=config_module.Config())


class FakeClaude:
    """Records what it was asked and answers with a fixed reply."""

    def __init__(self, results):
        self.results = results
        self.calls = []

    def __call__(self, system, prompt, model_name, folder, timeout):
        self.calls.append({'system': system, 'prompt': prompt,
                           'model': model_name, 'folder': folder,
                           'timeout': timeout,
                           'files': sorted(
                               os.path.relpath(os.path.join(base, name),
                                               folder)
                               for base, _, names in os.walk(folder)
                               for name in names)})
        return json.dumps({'results': self.results})


def _answer(item_id, status, file='src/slug.py', quote='def slugify(text):',
            evidence='it is defined'):
    return {'id': item_id, 'status': status, 'evidence': evidence,
            'file': file, 'quote': quote}


# --- the snapshot ------------------------------------------------------------

def _snapshot(root, tmp_path):
    folder = tmp_path.parent / (tmp_path.name + '-snapshot')
    folder.mkdir()
    return verifier.make_snapshot(str(root), str(folder)), folder


def _files(folder):
    return sorted(os.path.relpath(os.path.join(base, name), folder)
                  for base, _, names in os.walk(folder) for name in names)


def test_the_snapshot_has_tracked_and_new_files_but_not_ignored_ones(
        project, tmp_path):
    (project / 'new.py').write_text('x = 1\n')
    (project / 'ignored.txt').write_text('nope\n')
    snapshot, folder = _snapshot(project, tmp_path)
    assert _files(folder) == ['.gitignore', 'new.py', 'src/slug.py']
    assert snapshot.files == 3


@pytest.mark.parametrize('name', [
    '.env', '.env.local', 'server.pem', 'id_rsa', 'credentials.json',
    'secrets.yaml', 'prod.tfvars', '.npmrc', 'terraform.tfstate'])
def test_secrets_never_reach_the_snapshot(project, tmp_path, name):
    (project / name).write_text('TOP-SECRET-VALUE\n')
    snapshot, folder = _snapshot(project, tmp_path)
    assert name in snapshot.skipped
    for path in _files(folder):
        assert 'TOP-SECRET-VALUE' not in (folder / path).read_text()


def test_example_env_files_are_fine_to_share(project, tmp_path):
    (project / '.env.example').write_text('KEY=\n')
    _, folder = _snapshot(project, tmp_path)
    assert '.env.example' in _files(folder)


def test_a_private_key_is_caught_even_under_a_harmless_name(project,
                                                            tmp_path):
    (project / 'notes.txt').write_text(
        '-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\n')
    snapshot, folder = _snapshot(project, tmp_path)
    assert 'notes.txt' in snapshot.skipped
    assert 'notes.txt' not in _files(folder)


def test_symlinks_binaries_and_huge_files_are_left_out(project, tmp_path):
    outside = tmp_path.parent / 'outside-secret.txt'
    outside.write_text('OUTSIDE\n')
    os.symlink(outside, project / 'link.txt')
    (project / 'blob.bin').write_bytes(b'\x00\x01\x02' * 100)
    (project / 'huge.txt').write_text('x' * (verifier.MAX_FILE_BYTES + 1))
    snapshot, folder = _snapshot(project, tmp_path)
    assert _files(folder) == ['.gitignore', 'src/slug.py']
    assert 'huge.txt' in snapshot.skipped


def test_the_fingerprint_changes_when_any_content_changes(project, tmp_path):
    first, _ = _snapshot(project, tmp_path)
    (project / 'src' / 'slug.py').write_text('def slugify(text): return 1\n')
    other = tmp_path / 'other'
    other.mkdir()
    second = verifier.make_snapshot(str(project), str(other))
    assert first.fingerprint != second.fingerprint


def test_a_folder_that_is_not_a_git_repository_still_works(tmp_path):
    (tmp_path / 'a.py').write_text('x = 1\n')
    (tmp_path / 'node_modules').mkdir()
    (tmp_path / 'node_modules' / 'dep.js').write_text('x\n')
    dest = tmp_path.parent / (tmp_path.name + '-dest')
    dest.mkdir()
    verifier.make_snapshot(str(tmp_path), str(dest))
    assert _files(dest) == ['a.py']


# --- evidence ----------------------------------------------------------------

@pytest.mark.parametrize('file, quote, real', [
    ('src/slug.py', 'def slugify(text):', True),
    ('src/slug.py', 'def   slugify( text ):'.replace('( ', '(').replace(
        ' )', ')'), True),                        # Whitespace is ignored.
    ('src/slug.py', 'def something_else():', False),
    ('src/slug.py', 'x', False),                  # Too short to mean anything.
    ('src/missing.py', 'def slugify(text):', False),
    ('../outside.py', 'def slugify(text):', False),
    ('/etc/passwd', 'root', False),
    ('', 'def slugify(text):', False),
    ('git log', 'Add slugify', True),
    ('git log', 'Delete everything', False),
])
def test_a_quote_counts_only_if_it_is_really_in_the_named_file(
        project, tmp_path, file, quote, real):
    _, folder = _snapshot(project, tmp_path)
    assert verifier.evidence_is_real(file, quote, str(folder),
                                     ['Add slugify']) is real


# --- what Claude may and may not change --------------------------------------

def _run(project, items, verdicts, results, cache=None):
    fake = FakeClaude(results)
    context = _context(project)
    out = verifier.run(items, verdicts, context,
                       {} if cache is None else cache, 'claude-haiku-5-5',
                       fake)
    return out, fake, context


def test_a_verified_done_is_shown_as_done_with_the_quote(project):
    items = [_item('p1', 'Add slugify to src/slug.py')]
    out, _, _ = _run(project, items, [model.Verdict('p1', 'uncheckable')],
                     [_answer('p1', 'done')])
    verdict = out[0]
    assert (verdict.opinion, verdict.evidence_verified) == ('met', True)
    assert verdict.status == 'uncheckable'            # Never becomes a block.
    assert 'src/slug.py: "def slugify(text):"' in verdict.observed


def test_an_answer_whose_quote_is_not_in_the_file_is_not_trusted(project):
    items = [_item('p1', 'Add slugify to src/slug.py')]
    out, _, _ = _run(project, items, [model.Verdict('p1', 'uncheckable')],
                     [_answer('p1', 'done', quote='def invented():')])
    assert (out[0].opinion, out[0].evidence_verified) == ('unclear', False)
    assert 'evidence could not be found' in out[0].observed


def test_a_verified_not_done_is_advisory_and_never_blocks(project):
    items = [_item('p1', 'slugify strips punctuation')]
    out, _, _ = _run(project, items, [model.Verdict('p1', 'uncheckable')],
                     [_answer('p1', 'not_done',
                              evidence='there is no punctuation handling',
                              quote='return text.strip().lower()')])
    assert (out[0].status, out[0].opinion) == ('advisory', 'unmet')
    assert out[0].evidence_verified


def test_unclear_and_not_applicable_are_recorded_as_such(project):
    items = [_item('p1', 'Works on Windows'),
             _item('p2', 'Commit subjects are imperative')]
    verdicts = [model.Verdict('p1', 'uncheckable'),
                model.Verdict('p2', 'uncheckable')]
    out, _, _ = _run(project, items, verdicts,
                     [_answer('p1', 'unclear', file='', quote=''),
                      _answer('p2', 'not_applicable', file='', quote='')])
    assert [v.opinion for v in out] == ['unclear', 'n/a']


def test_claude_can_withdraw_a_block_that_coda_only_inferred(project):
    items = [_item('p1', 'Add slugify to src/slug.py', 'artifact')]
    verdicts = [model.Verdict('p1', 'unmet', 'artifact: no definition of '
                              'slugify in main.py', 'artifact')]
    out, _, _ = _run(project, items, verdicts, [_answer('p1', 'done')])
    assert out[0].status == 'advisory'
    assert (out[0].opinion, out[0].evidence_verified) == ('met', True)


def test_a_withdrawal_needs_evidence_that_is_really_in_the_code(project):
    items = [_item('p1', 'Add slugify', 'artifact')]
    verdicts = [model.Verdict('p1', 'unmet', 'artifact: no definition',
                              'artifact')]
    out, _, _ = _run(project, items, verdicts,
                     [_answer('p1', 'done', quote='def made_up():')])
    assert out[0] == verdicts[0]                      # Still blocks.


@pytest.mark.parametrize('kind', ['execution', 'sensitivity'])
def test_a_failed_run_or_test_is_never_overruled_and_not_even_asked(project,
                                                                    kind):
    items = [_item('p1', 'Run the tests', kind)]
    verdicts = [model.Verdict('p1', 'unmet', 'exit=1', kind)]
    out, fake, _ = _run(project, items, verdicts, [_answer('p1', 'done')])
    assert out == verdicts and fake.calls == []


def test_claude_agreeing_with_a_block_leaves_it_in_place(project):
    items = [_item('p1', 'Add parse()', 'artifact')]
    verdicts = [model.Verdict('p1', 'unmet', 'artifact: no definition',
                              'artifact')]
    out, _, _ = _run(project, items, verdicts,
                     [_answer('p1', 'not_done',
                              quote='return text.strip().lower()')])
    assert out[0] == verdicts[0]


def test_items_coda_already_proved_are_not_sent_and_cannot_change(project):
    items = [_item('p1', 'Add slugify', 'artifact'),
             _item('p2', 'Behaviour')]
    verdicts = [model.Verdict('p1', 'met', 'ok', 'artifact'),
                model.Verdict('p2', 'uncheckable')]
    out, fake, _ = _run(project, items, verdicts,
                        [_answer('p1', 'not_done'), _answer('p2', 'done')])
    assert out[0] == verdicts[0]
    prompt = fake.calls[0]['prompt']
    assert 'p2: Behaviour' in prompt and 'p1: Add slugify' not in prompt
    assert prompt.index('p2: Behaviour') < prompt.index('Already proven')
    assert '- Add slugify' in prompt


def test_an_answer_about_an_item_nobody_asked_about_is_ignored(project):
    items = [_item('p1', 'Behaviour')]
    out, _, _ = _run(project, items, [model.Verdict('p1', 'uncheckable')],
                     [_answer('ghost', 'done'), _answer('p1', 'done')])
    assert len(out) == 1 and out[0].opinion == 'met'


def test_nothing_unproven_means_claude_is_not_asked_at_all(project):
    items = [_item('p1', 'Add slugify', 'artifact')]
    out, fake, _ = _run(project, items,
                        [model.Verdict('p1', 'met', 'ok', 'artifact')], [])
    assert fake.calls == [] and out[0].status == 'met'


# --- what Claude is given ----------------------------------------------------

def test_claude_gets_facts_commits_and_a_clean_copy_not_the_real_folder(
        project):
    (project / '.env').write_text('KEY=SECRET\n')
    items = [_item('p1', 'Add slugify to src/slug.py', 'artifact')]
    verdicts = [model.Verdict('p1', 'uncheckable',
                              'refused to run: starts a server', 'execution')]
    _, fake, context = _run(project, items, verdicts, [_answer('p1', 'done')])
    call = fake.calls[0]
    assert call['folder'] != str(project)
    assert '.env' not in call['files']
    assert call['files'] == ['.gitignore', 'src/slug.py']
    assert 'refused to run: starts a server' in call['prompt']
    assert '- Add slugify' in call['prompt']          # A commit subject.
    assert 'never' in call['system'].lower() and 'run' in call['system']
    assert call['timeout'] == verifier.VERIFY_SECONDS
    assert any('.env' in note and 'did not see' in note
               for note in context.notes)


def test_the_temporary_copy_is_always_removed(project):
    items = [_item('p1', 'Behaviour')]
    seen = []

    def ask(system, prompt, model_name, folder, timeout):
        seen.append(folder)
        raise RuntimeError('claude timed out')

    with pytest.raises(RuntimeError):
        verifier.run(items, [model.Verdict('p1', 'uncheckable')],
                     _context(project), {}, 'm', ask)
    assert seen and not os.path.exists(seen[0])


def test_the_same_code_and_items_are_not_asked_twice(project):
    items = [_item('p1', 'Behaviour')]
    verdicts = [model.Verdict('p1', 'uncheckable')]
    cache = {}
    _, first, _ = _run(project, items, verdicts, [_answer('p1', 'done')],
                       cache)
    _, second, _ = _run(project, items, verdicts, [_answer('p1', 'done')],
                        cache)
    assert len(first.calls) == 1 and second.calls == []
    (project / 'src' / 'slug.py').write_text('def slugify(text): pass\n')
    _, third, _ = _run(project, items, verdicts, [_answer('p1', 'done')],
                       cache)
    assert len(third.calls) == 1                      # The code changed.


def test_at_most_thirty_items_are_sent(project):
    items = [_item(f'p{n}', f'Behaviour {n}') for n in range(45)]
    verdicts = [model.Verdict(item.id, 'uncheckable') for item in items]
    _, fake, _ = _run(project, items, verdicts, [])
    assert fake.calls[0]['prompt'].count('\np') + 1 >= 30
    assert 'p30:' not in fake.calls[0]['prompt']


@pytest.mark.parametrize('reply', [
    '', 'not json', '{"results": "no"}', '{"results":[{"id":"p1"}]}',
    '{"results":[{"id":"p1","status":"bogus"}]}'])
def test_a_garbled_reply_changes_nothing(project, reply):
    items = [_item('p1', 'Behaviour')]
    verdicts = [model.Verdict('p1', 'uncheckable')]
    out = verifier.run(items, verdicts, _context(project), {}, 'm',
                       lambda *args: reply)
    assert out == verdicts


# --- through the judge -------------------------------------------------------

def test_the_claude_backend_reads_the_code_not_just_the_diff(project):
    items = [_item('p1', 'Behaviour')]
    context = _context(project)
    context.config.judge = 'claude'
    fake = FakeClaude([_answer('p1', 'done')])
    out = judge.run(items, [model.Verdict('p1', 'uncheckable')], context, {},
                    ask=fake)
    assert out[0].opinion == 'met' and len(fake.calls) == 1


def test_a_failure_becomes_a_plain_note_and_leaves_verdicts_alone(project):
    items = [_item('p1', 'Behaviour')]
    context = _context(project)
    context.config.judge = 'claude'
    verdicts = [model.Verdict('p1', 'uncheckable')]

    def broken(*args):
        raise RuntimeError('claude timed out')

    assert judge.run(items, verdicts, context, {}, ask=broken) == verdicts
    assert context.notes == [
        "Coda couldn't ask Claude to read the code (it timed out)."]


def test_the_model_never_gets_to_start_anything_in_the_command_it_runs():
    # The real command: read and search tools only, anything else refused.
    source = open(verifier.__file__, encoding='utf-8').read()
    assert "'--tools', 'Read,Grep,Glob'" in source
    assert "'--permission-mode', 'dontAsk'" in source
    assert 'Bash' not in source.split('def _claude')[1].split('try:')[0]


def test_what_claude_said_is_recorded_in_the_session_history(coda_env, event,
                                                             monkeypatch):
    items = helpers.make_items('Behaviour one', 'Behaviour two')

    def reviewer(items, verdicts, context, cache):
        return [model.Verdict('p1', 'uncheckable', 'model opinion: ok',
                              'judge', 'met', True),
                model.Verdict('p2', 'uncheckable')]

    deps = helpers.make_deps(items, lambda i, c: [
        model.Verdict('p1', 'uncheckable'),
        model.Verdict('p2', 'uncheckable')])
    deps.judge = reviewer
    pipeline.run(event, deps)
    record = session.SessionStore(paths.coda_home()).load(
        event.session_id)
    reviews = record['history'][-1]['reviews']
    assert [(r['opinion'], r['verified']) for r in reviews] == [('met', True)]
