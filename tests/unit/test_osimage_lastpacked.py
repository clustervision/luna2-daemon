#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-1447: an osimage answers when it was last packed, read from the epoch the image
plugins put in the archive name, in the controller's local time. The list and the show build the record in two
separate blocks, so every case is checked through both.
"""

import os
import time

import pytest

from utils.helper import Helper

DAEMON = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'daemon'))

# 1700000000 is 2023-11-14 22:13:20 UTC; in November Amsterdam is UTC+1 and New York UTC-5.
# name: (imagefile, archive present on this controller, expected lastpacked under Europe/Amsterdam)
CASES = {
    'packed': ('packed-1700000000.tar.bz2', True, '2023-11-14 23:13:20'),
    'missing': ('missing-1700000000.tar.bz2', False, '2023-11-14 23:13:20'),
    'rocky-9': ('rocky-9-1700000000.tar.bz2', True, '2023-11-14 23:13:20'),
    'unpacked': (None, False, 'Never'),
    'cleared': ('', False, 'Never'),
    'handset': ('handset-1.tar.bz2', True, None),
}


@pytest.fixture
def images(sqlite_db, tmp_path, monkeypatch):
    """One osimage per case, with a path so no filesystem plugin is asked, and a zone that is not UTC."""
    from common import constant
    from utils.database import Database
    monkeypatch.setitem(constant.CONSTANT['PLUGINS'], 'PLUGINS_DIRECTORY', os.path.join(DAEMON, 'plugins'))
    monkeypatch.setitem(constant.CONSTANT['FILES'], 'IMAGE_FILES', str(tmp_path))
    monkeypatch.setenv('TZ', 'Europe/Amsterdam')
    time.tzset()
    for name, (imagefile, present, _) in CASES.items():
        row = {'name': name, 'path': f'/trinity/images/{name}'}
        if imagefile is not None:
            row['imagefile'] = imagefile
        Database().insert('osimage', Helper().make_rows(row))
        if present:
            (tmp_path / imagefile).write_text('')
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize('name', sorted(CASES))
def test_lastpacked_is_the_local_pack_time_in_the_list_and_the_show(images, name):
    from base.osimage import OSImage
    expected = CASES[name][2]
    status, shown = OSImage().get_osimage(name)
    assert status, shown
    status, listed = OSImage().get_all_osimages()
    assert status, listed
    shown = shown['config']['osimage'][name]
    listed = listed['config']['osimage'][name]
    assert shown.get('lastpacked', 'absent') == expected, shown
    assert listed.get('lastpacked', 'absent') == expected, listed


def test_a_missing_archive_still_has_a_pack_time(images):
    """The !! marking of a file absent here must not hide when the image was packed."""
    from base.osimage import OSImage
    _, shown = OSImage().get_osimage('missing')
    record = shown['config']['osimage']['missing']
    assert record['imagefile'] == '!!missing-1700000000.tar.bz2!!'
    assert record.get('lastpacked') == '2023-11-14 23:13:20'


@pytest.mark.parametrize('zone, expected', [
    ('UTC', '2023-11-14 22:13:20'),
    ('Europe/Amsterdam', '2023-11-14 23:13:20'),
    ('America/New_York', '2023-11-14 17:13:20'),
])
def test_lastpacked_follows_the_controller_zone(images, monkeypatch, zone, expected):
    from base.osimage import OSImage
    monkeypatch.setenv('TZ', zone)
    time.tzset()
    _, shown = OSImage().get_osimage('packed')
    assert shown['config']['osimage']['packed'].get('lastpacked') == expected
