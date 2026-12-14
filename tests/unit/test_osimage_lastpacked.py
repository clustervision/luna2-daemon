#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-1447: an osimage answers when it was last packed, taken from the checksum row of its
archive and from nowhere else. The list and the show build the record in two separate
blocks, so every case is checked through both.
"""

import os

import pytest

from utils.helper import Helper

DAEMON = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'daemon'))

# name: (imagefile, archive present on this controller, checksum rows as (name, created), expected)
CASES = {
    'packed': ('packed-1700000000.tar.bz2', True, [('packed', '2026-12-01 10:00:00')], '2026-12-01 10:00:00'),
    'missing': ('missing-1700000000.tar.bz2', False, [('missing', '2026-12-02 11:00:00')], '2026-12-02 11:00:00'),
    'plugin': ('plugin.squashfs', True, [('plugin', '2026-12-03 12:00:00')], '2026-12-03 12:00:00'),
    'renamed': ('before-1700000000.tar.bz2', True, [('before', '2026-12-04 13:00:00')], '2026-12-04 13:00:00'),
    'twice': ('twice-1700000000.tar.bz2', True,
              [('twice', '2026-12-06 15:00:00'), ('former', '2026-12-05 14:00:00')], '2026-12-06 15:00:00'),
    'norow': ('norow-1700000000.tar.bz2', True, [], 'incomplete'),
    'unpacked': (None, False, [], 'never'),
    'cleared': ('', False, [], 'never'),
}


@pytest.fixture
def images(sqlite_db, tmp_path, monkeypatch):
    """One osimage per case, with a path so no filesystem plugin is asked."""
    from common import constant
    from utils.database import Database
    monkeypatch.setitem(constant.CONSTANT['PLUGINS'], 'PLUGINS_DIRECTORY', os.path.join(DAEMON, 'plugins'))
    monkeypatch.setitem(constant.CONSTANT['FILES'], 'IMAGE_FILES', str(tmp_path))
    for name, (imagefile, present, rows, _) in CASES.items():
        row = {'name': name, 'path': f'/trinity/images/{name}'}
        if imagefile is not None:
            row['imagefile'] = imagefile
        Database().insert('osimage', Helper().make_rows(row))
        if present:
            (tmp_path / imagefile).write_text('')
        for owner, created in rows:
            Database().insert('hash', Helper().make_rows({
                'object': 'osimage', 'name': owner, 'file': imagefile,
                'hashtype': 'sha256', 'hash': 'abc', 'created': created}))
    # a kernel row of the same image must never stand in for the archive's
    Database().insert('hash', Helper().make_rows({
        'object': 'osimage', 'name': 'norow', 'file': 'norow-vmlinuz',
        'hashtype': 'sha256', 'hash': 'abc', 'created': '2026-12-07 16:00:00'}))


def both(name):
    """The record of one image as the show and as the list answer it."""
    from base.osimage import OSImage
    status, shown = OSImage().get_osimage(name)
    assert status, shown
    status, listed = OSImage().get_all_osimages()
    assert status, listed
    return shown['config']['osimage'][name], listed['config']['osimage'][name]


@pytest.mark.parametrize('name', sorted(CASES))
def test_lastpacked_is_the_checksum_row_of_the_archive_in_the_list_and_the_show(images, name):
    expected = CASES[name][3]
    shown, listed = both(name)
    assert shown.get('lastpacked', 'absent') == expected, shown
    assert listed.get('lastpacked', 'absent') == expected, listed


def test_a_pack_recorded_by_the_daemon_is_what_is_shown(images):
    """The row is written the way build_osimage writes it, and read back as stored."""
    from utils.database import Database
    from utils.hashes import Hashes
    assert Hashes().record('osimage', 'norow', 'norow-1700000000.tar.bz2', hash_value='abc')
    stored = Database().get_record(table='hash', where="file='norow-1700000000.tar.bz2'")
    assert len(stored) == 1 and stored[0]['created']
    shown, listed = both('norow')
    assert shown.get('lastpacked') == stored[0]['created']
    assert listed.get('lastpacked') == stored[0]['created']


def test_a_missing_archive_still_has_a_pack_time(images):
    """The !! marking of a file absent here must not hide when the image was packed."""
    shown, listed = both('missing')
    assert shown['imagefile'] == listed['imagefile'] == '!!missing-1700000000.tar.bz2!!'
    assert shown.get('lastpacked') == listed.get('lastpacked') == '2026-12-02 11:00:00'


def test_an_update_that_carries_lastpacked_is_accepted(images):
    """A client that sends back what it read must not be refused for a key that is no column."""
    from base.osimage import OSImage
    from utils.database import Database
    shown, _ = both('packed')
    body = {'comment': 'kept', 'lastpacked': shown.get('lastpacked', 'absent')}
    status, response = OSImage().update_osimage('packed', {'config': {'osimage': {'packed': body}}})
    assert status, response
    assert Database().get_record(table='osimage', where="name='packed'")[0]['comment'] == 'kept'


@pytest.mark.parametrize('kept', [1, len(CASES)])
def test_the_list_asks_the_hash_table_once_whatever_the_number_of_images(images, monkeypatch, kept):
    from base.osimage import OSImage
    from utils.database import Database
    for name in sorted(CASES)[kept:]:
        Database().delete_row('osimage', [{"column": "name", "value": name}])
    asked = []
    real = Database.get_record

    def counted(self, select=None, table=None, where=None, orderby=None):
        asked.append(table)
        return real(self, select, table, where, orderby)
    monkeypatch.setattr(Database, 'get_record', counted)
    status, listed = OSImage().get_all_osimages()
    assert status, listed
    assert len(listed['config']['osimage']) == kept
    assert asked.count('hash') == 1, asked
