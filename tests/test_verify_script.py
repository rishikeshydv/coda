"""Tests for scripts/verify.py, the one command that defines "done"."""

from scripts import verify


def test_a_link_to_a_missing_file_is_reported(tmp_path):
    (tmp_path / 'a.md').write_text('See [b](b.md) and [c](c.md#top).\n')
    (tmp_path / 'b.md').write_text('hello\n')
    assert verify.broken_links(str(tmp_path)) == ['a.md: c.md#top']


def test_web_links_anchors_and_code_blocks_are_not_checked(tmp_path):
    (tmp_path / 'a.md').write_text(
        '[w](https://example.com/x) [h](#here)\n'
        '```\n[ignored](nowhere.md)\n```\n')
    assert verify.broken_links(str(tmp_path)) == []


def test_links_resolve_relative_to_the_file_that_holds_them(tmp_path):
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'README.md').write_text('x\n')
    (tmp_path / 'docs' / 'a.md').write_text('[up](../README.md) [bad](a2.md)\n')
    assert verify.broken_links(str(tmp_path)) == ['docs/a.md: a2.md']


def test_the_repository_has_no_broken_links():
    assert verify.broken_links(verify._ROOT) == []
