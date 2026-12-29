"""
The database holds passwords and password hashes, and its wal holds the newest of them:
a start of the daemon leaves all three files to root alone.
"""
import os
import sqlite3
import stat

import pytest

from common import bootstrap

FILES = ('luna.db', 'luna.db-shm', 'luna.db-wal')
STEPS = ('verify_and_set_beacon', 'legacy_and_forward_fixes', 'migrate_switch_interfaces',
         'cleanup_queue_and_status', 'cleanup_and_init_ping')


def modes(directory):
    return {name: stat.S_IMODE(os.stat(directory / name).st_mode)
            for name in sorted(os.listdir(directory))}


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Start the daemon on a database in tmp_path that is already bootstrapped."""
    monkeypatch.setitem(bootstrap.CONSTANT['DATABASE'], 'DATABASE', str(tmp_path / 'luna.db'))
    monkeypatch.setattr(bootstrap, 'check_db', lambda: True)
    monkeypatch.setattr(bootstrap.DBStructure, 'check_db_tables', lambda self: True)
    monkeypatch.setattr(bootstrap.Helper, 'check_path_state', lambda self, path: False)
    for step in STEPS:
        monkeypatch.setattr(bootstrap, step, lambda: None)
    return bootstrap.validate_bootstrap


def test_a_start_closes_the_database_its_wal_and_its_shm(start, tmp_path):
    connection = sqlite3.connect(tmp_path / 'luna.db')
    connection.execute('pragma journal_mode=wal')
    connection.execute('create table kept (id int)')
    for name in FILES:
        os.chmod(tmp_path / name, 0o644)
    assert start()
    assert modes(tmp_path) == dict.fromkeys(FILES, 0o600)
    connection.execute('insert into kept values (1)')
    connection.close()


def test_a_start_without_a_wal_and_shm_closes_the_database(start, tmp_path):
    (tmp_path / 'luna.db').write_text('')
    os.chmod(tmp_path / 'luna.db', 0o644)
    assert start()
    assert modes(tmp_path) == {'luna.db': 0o600}


def test_a_start_without_any_database_file_makes_none(start, tmp_path):
    assert start()
    assert os.listdir(tmp_path) == []


def test_a_database_that_is_not_sqlite_is_left_alone(start, tmp_path, monkeypatch):
    monkeypatch.setitem(bootstrap.CONSTANT['DATABASE'], 'DRIVER', 'MySQL')
    (tmp_path / 'luna.db').write_text('')
    os.chmod(tmp_path / 'luna.db', 0o644)
    assert start()
    assert modes(tmp_path) == {'luna.db': 0o644}
