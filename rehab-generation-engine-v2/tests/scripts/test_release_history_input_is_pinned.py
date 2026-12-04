"""Repository checks require the declared real source, never fake archive metadata."""
import shutil
import subprocess

import pytest

from tests import _git_history as history


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def declared_source(tmp_path, monkeypatch):
    source = tmp_path / 'engine'
    source.mkdir()
    git(source, 'init', '-q')
    git(source, 'config', 'user.name', 'Synthetic source audit')
    git(source, 'config', 'user.email', 'source-audit@example.test')
    git(source, 'config', 'core.autocrlf', 'false')
    (source / 'owned.txt').write_text('source bytes\n', encoding='utf-8')
    git(source, 'add', 'owned.txt')
    git(source, 'commit', '-q', '-m', 'source')
    commit = git(source, 'rev-parse', 'HEAD')
    assembled = tmp_path / 'assembled'
    assembled.mkdir()
    (assembled / 'owned.txt').write_text('assembled hybrid bytes\n', encoding='utf-8')
    monkeypatch.setenv('RUN_RELEASE_GATES', '1')
    monkeypatch.setenv('UZCURE_ENGINE_SOURCE_ROOT', str(source))
    monkeypatch.setenv('UZCURE_ENGINE_SOURCE_COMMIT', commit)
    return source, assembled, commit


def test_declared_source_supplies_history_to_archive_checks(declared_source):
    source, assembled, commit = declared_source
    assert not (assembled / '.git').exists()
    assert history.missing_history(assembled) is None
    assert history.has_commit(assembled, commit)
    assert (assembled / 'owned.txt').read_text(encoding='utf-8') == 'assembled hybrid bytes\n'
    assert git(source, 'status', '--porcelain') == ''


@pytest.mark.parametrize('failure', ['missing', 'wrong_commit', 'missing_pin', 'dirty', 'shallow'])
def test_declared_source_cannot_silently_skip_when_invalid(declared_source, monkeypatch, failure):
    source, assembled, _ = declared_source
    if failure == 'missing':
        monkeypatch.setenv('UZCURE_ENGINE_SOURCE_ROOT', str(source / 'missing'))
    elif failure == 'wrong_commit':
        monkeypatch.setenv('UZCURE_ENGINE_SOURCE_COMMIT', '0' * 40)
    elif failure == 'missing_pin':
        monkeypatch.delenv('UZCURE_ENGINE_SOURCE_COMMIT')
    elif failure == 'dirty':
        (source / 'owned.txt').write_text('changed\n', encoding='utf-8')
    else:
        (source / '.git' / 'shallow').write_text(git(source, 'rev-parse', 'HEAD') + '\n', encoding='utf-8')
    with pytest.raises(RuntimeError):
        history.missing_history(assembled)


def test_required_historical_commit_cannot_turn_into_skip(declared_source):
    _, assembled, _ = declared_source
    with pytest.raises(RuntimeError):
        history.has_commit(assembled, '0' * 40)


def test_release_source_cannot_be_an_undeclared_checkout(declared_source, monkeypatch):
    source, _, _ = declared_source
    monkeypatch.delenv('UZCURE_ENGINE_SOURCE_ROOT')
    with pytest.raises(RuntimeError, match='declare'):
        history.missing_history(source)


def test_missing_git_is_a_required_capability_failure(declared_source, monkeypatch):
    _, assembled, _ = declared_source
    monkeypatch.setattr(shutil, 'which', lambda _: None)
    with pytest.raises(RuntimeError):
        history.missing_history(assembled)


def test_developer_archive_can_report_optional_missing_history(tmp_path, monkeypatch):
    monkeypatch.delenv('RUN_RELEASE_GATES', raising=False)
    monkeypatch.delenv('UZCURE_ENGINE_SOURCE_ROOT', raising=False)
    monkeypatch.delenv('UZCURE_ENGINE_SOURCE_COMMIT', raising=False)
    assert history.missing_history(tmp_path) is not None
