#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-2603: the path of an OS image is a word to the shell, never a piece of script.

The path is stored by three base methods and read back by the copy worker and the
filesystem plugin, which hand it to tar, rsync and mkdir as root. Two things are pinned:
a path that holds shell syntax runs nothing and is still used literally, and the base
methods refuse such a path before it is stored.

The shell tests run the real commands on a directory whose name is the command
substitution, and look for the file that substitution would have made.
"""

import inspect
import os
import shutil
import subprocess

import pytest

import plugins.osimage.filesystem.default as filesystem_module
from utils.helper import Helper


def tools(*names):
    for tool in names:
        if not shutil.which(tool):
            pytest.skip(f'needs {tool}')


def hostile(tmp_path, label):
    """A directory name that creates the marker when a shell evaluates it, and the marker."""
    marker = tmp_path / f'ran-{label}'
    return tmp_path / f'{label}$(touch {marker})', marker


def a_tree(directory):
    (directory / 'etc').mkdir(parents=True)
    (directory / 'etc' / 'file').write_text('content')
    return directory


# ------------------------------------------------------------------ the filesystem plugin

@pytest.mark.parametrize('hostile_side', ['source', 'destination'])
def test_a_clone_takes_a_path_with_shell_syntax_literally(tmp_path, hostile_side):
    tools('tar')
    odd, marker = hostile(tmp_path, hostile_side)
    plain = tmp_path / 'plain'
    source, destination = (odd, plain) if hostile_side == 'source' else (plain, odd)
    a_tree(source)
    destination.mkdir(parents=True)

    status, message = filesystem_module.Plugin().clone(str(source), str(destination))

    assert not marker.exists(), f'the {hostile_side} path was run by a shell'
    assert status, message
    assert (destination / 'etc' / 'file').read_text() == 'content'


def test_an_unpack_takes_an_image_path_with_shell_syntax_literally(tmp_path):
    tools('tar', 'rsync')
    image, marker = hostile(tmp_path, 'image')
    files, tmp = tmp_path / 'files', tmp_path / 'tmp'
    for directory in (image, files, tmp):
        directory.mkdir(parents=True)
    subprocess.run(['tar', '-C', str(a_tree(tmp_path / 'source')), '-cf', str(files / 'image.tar'), '.'],
                   check=True)

    status, message = filesystem_module.Plugin().extract(str(image), str(files), 'image.tar', str(tmp))

    assert not marker.exists(), 'the image path was run by a shell'
    assert status, message
    assert (image / 'etc' / 'file').read_text() == 'content'


# ------------------------------------------------------------------------ the copy worker

@pytest.fixture
def db(tmp_path):
    """A throwaway database with the tables the copy worker and the base methods touch."""
    import common.constant as constant
    from utils import database
    from utils.database import Database
    from utils.dbstructure import DBStructure

    original = constant.CONSTANT['DATABASE']['DATABASE']
    constant.CONSTANT['DATABASE']['DATABASE'] = str(tmp_path / 'path.db')
    database.local_thread.connection = None
    for table in ['queue', 'status', 'osimage']:
        Database().create(table, DBStructure().get_database_table_structure(table))
    yield Database()
    constant.CONSTANT['DATABASE']['DATABASE'] = original
    database.local_thread.connection = None


class Quiet():
    """A logger that says nothing."""

    def info(self, message):
        pass

    debug = warning = error = info


def test_the_copy_worker_makes_and_fills_a_destination_named_with_shell_syntax(db, tmp_path, monkeypatch):
    tools('tar')
    import utils.osimage as worker_module

    destination, marker = hostile(tmp_path, 'destination')
    source = a_tree(tmp_path / 'source')
    for name, path in (('image1', source), ('image2', destination)):
        db.insert('osimage', Helper().make_rows({'name': name, 'path': str(path)}))
    taskid = db.insert('queue', Helper().make_rows({
        'subsystem': 'osimage', 'status': 'in progress', 'request_id': 'R1', 'task': 'clone_osimage',
        'param': 'image1:None:image2', 'noeof': 1, 'created': 'NOW'}))
    monkeypatch.setattr(Helper, 'plugin_load', lambda self, *args, **kwargs: filesystem_module.Plugin)
    monkeypatch.setattr(worker_module, 'sleep', lambda seconds: None)
    worker = worker_module.OsImage.__new__(worker_module.OsImage)
    worker.logger = Quiet()
    worker.osimage_plugins = {}

    result = worker.copy_osimage(taskid, 'R1')

    assert not marker.exists(), 'the destination path was run by a shell'
    assert result is True
    assert (destination / 'etc' / 'file').read_text() == 'content'


# ------------------------------------------------------------------------ the base methods

REFUSED = ['/trinity/images/a$(id)', '/trinity/images/a`id`', '/trinity/images/a;id', '/trinity/images/a\tb',
           '/trinity/images/a|b', '/trinity/images/a&b', '/trinity/images/a>b', '/trinity/images/a\\b',
           '/trinity/images/a*', '/trinity/images/-a', '-a', 'a/--b']
ACCEPTED = ['', '/trinity/images/compute', '/trinity/images/my image', 'compute', 'sub/compute', '/data/images/rocky-9.4_x86+test@site:1,a=b~c%d']


def write_through(method, path):
    """Send a body carrying the path through one of the methods that store it."""
    from base.osimage import OSImage
    if method == 'update_osimage':
        return OSImage().update_osimage('new1', {'config': {'osimage': {'new1': {'path': path}}}})
    if method == 'clone_osimage':
        body = {'config': {'osimage': {'image1': {'newosimage': 'new1', 'path': path}}}}
        return OSImage().clone_osimage('image1', True, body)
    return OSImage().change_kernel('image1', {'config': {'osimage': {'image1': {'path': path, 'bare': True}}}})


def stored_paths(db):
    return {row['name']: row['path'] for row in db.get_record(table='osimage')}


@pytest.mark.parametrize('method', ['update_osimage', 'clone_osimage', 'change_kernel'])
@pytest.mark.parametrize('path', REFUSED)
def test_a_path_with_shell_syntax_is_refused_and_not_stored(db, method, path):
    db.insert('osimage', Helper().make_rows({'name': 'image1', 'path': '/trinity/images/image1'}))

    returned = write_through(method, path)

    assert stored_paths(db) == {'image1': '/trinity/images/image1'}, f'{method} stored {path!r}'
    assert returned[0] is False and returned[1].startswith('Invalid request: path')


@pytest.mark.parametrize('method', ['update_osimage', 'clone_osimage', 'change_kernel'])
@pytest.mark.parametrize('path', ACCEPTED)
def test_an_ordinary_path_is_still_stored(db, method, path):
    db.insert('osimage', Helper().make_rows({'name': 'image1', 'path': '/trinity/images/image1'}))

    returned = write_through(method, path)

    assert returned[0] is True, returned[1]
    written = 'image1' if method == 'change_kernel' else 'new1'
    assert (stored_paths(db)[written] or '') == path


@pytest.mark.parametrize('name', ['compute', 'my image', 'rocky-9.4_x86'])
def test_the_default_path_of_an_image_can_be_sent_back(db, name):
    """The daemon shows this path for an image without one, and an edit form returns what it was shown."""
    from base.osimage import OSImage
    db.insert('osimage', Helper().make_rows({'name': name}))
    _, shown = filesystem_module.Plugin().getpath('/trinity/images', name)

    returned = OSImage().update_osimage(name, {'config': {'osimage': {name: {'path': shown}}}})

    assert returned[0] is True, returned[1]
    assert stored_paths(db) == {name: f'/trinity/images/{name}'}


def test_every_method_that_stores_an_osimage_body_checks_its_path():
    """Derived from the code, so the next method that writes the row cannot forget."""
    from base.osimage import OSImage
    writers = {name: inspect.getsource(function) for name, function in inspect.getmembers(OSImage, inspect.isfunction)
               if "request_data['config']['osimage'][name]" in inspect.getsource(function)
               and 'Helper().make_rows(data)' in inspect.getsource(function)}
    assert set(writers) >= {'update_osimage', 'clone_osimage', 'change_kernel'}
    unchecked = [name for name, source in writers.items() if 'self.path_refusal(data)' not in source]
    assert not unchecked, f'these store an osimage body without checking its path: {unchecked}'


def test_the_shared_validator_has_no_rule_for_path():
    """
    The name is shared with mount points, secret targets and profile files on a node,
    where a space is legitimate; the osimage rule lives with the osimage.
    """
    from common.validate_input import MATCH
    assert 'path' not in MATCH
