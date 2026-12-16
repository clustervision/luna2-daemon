#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2023  ClusterVision Solutions b.v.

"""
An image tarball carries ACLs, extended attributes and SELinux labels, and the
filesystem plugin has to bring them back when it clones a tree or unpacks a tarball
on the other controller: a plain tar or rsync drops them and still reports success.

The clone and the unpack run the real tar and rsync, because only they decide what
survives. The fallback for an image path that cannot hold the attributes is shown
with recorded commands: the copy as it was before, and a failure that stays a failure.
"""

import os
import shutil
import subprocess

import pytest

import plugins.osimage.filesystem.default as filesystem_module

XATTR = 'user.luna_test'
ACL_ENTRY = 'user:54321:r--'


def a_tree_with_attributes(tmp_path):
    """A small image tree whose one file carries an ACL entry and a user xattr."""
    for tool in ('tar', 'rsync', 'setfacl', 'getfacl'):
        if not shutil.which(tool):
            pytest.skip(f'needs {tool}')
    tree = tmp_path / 'source'
    (tree / 'etc').mkdir(parents=True)
    marked = tree / 'etc' / 'marked'
    marked.write_text('content')
    try:
        os.setxattr(marked, XATTR, b'kept')
    except OSError as error:
        pytest.skip(f'{tmp_path} does not hold extended attributes: {error}')
    if subprocess.run(['setfacl', '-m', ACL_ENTRY, str(marked)], stderr=subprocess.PIPE).returncode:
        pytest.skip(f'{tmp_path} does not hold ACLs')
    assert attributes(tree) == (b'kept', True)
    return tree


def attributes(tree):
    """The xattr value and whether the ACL entry is present, read back from a tree."""
    marked = os.path.join(tree, 'etc', 'marked')
    assert os.path.exists(marked), f'{marked} was not copied at all'
    try:
        value = os.getxattr(marked, XATTR)
    except OSError:
        value = None
    acl = subprocess.run(['getfacl', '-n', '--absolute-names', marked], stdout=subprocess.PIPE, check=True).stdout.decode()
    return value, ACL_ENTRY in acl.splitlines()


def test_a_clone_keeps_acls_and_xattrs(tmp_path):
    source = a_tree_with_attributes(tmp_path)
    destination = tmp_path / 'clone'
    destination.mkdir()
    status, message = filesystem_module.Plugin().clone(str(source), str(destination))
    assert status, message
    assert attributes(destination) == (b'kept', True)


@pytest.mark.parametrize('image_file', ['image.tar', 'image.tar.bz2'])
def test_an_unpack_keeps_acls_and_xattrs(tmp_path, image_file):
    source = a_tree_with_attributes(tmp_path)
    files, image, tmp = tmp_path / 'files', tmp_path / 'image', tmp_path / 'tmp'
    for directory in (files, image, tmp):
        directory.mkdir()
    # packed with the flags the image plugin packs with
    subprocess.run(['tar', '-C', str(source), '--one-file-system', '--xattrs', '--selinux', '--acls',
                    '-a', '-c', '-f', str(files / image_file), '.'], check=True)
    status, message = filesystem_module.Plugin().extract(str(image), str(files), image_file, str(tmp))
    assert status, message
    assert attributes(image) == (b'kept', True)


def unpack_with_rsync_answers(monkeypatch, tmp_path, answers):
    """Run extract() with its commands recorded and each rsync given the next exit code."""
    commands, warnings = [], []
    answers = list(answers)

    def runcommand(self, command, *args):
        commands.append(command)
        return (b'', b''), answers.pop(0) if command.startswith('rsync ') else 0

    monkeypatch.setattr(filesystem_module.Helper, 'runcommand', runcommand)
    plugin = filesystem_module.Plugin()
    monkeypatch.setattr(plugin.logger, 'warning', warnings.append)
    status, _ = plugin.extract('/img/rocky9', '/files', 'image.tar', str(tmp_path))
    return status, [command for command in commands if command.startswith('rsync ')], warnings


def test_an_image_path_without_attributes_is_copied_as_before_with_a_warning(monkeypatch, tmp_path):
    status, rsyncs, warnings = unpack_with_rsync_answers(monkeypatch, tmp_path, [23, 0])
    assert len(rsyncs) == 2
    assert rsyncs[0].split()[1] == '-aHAXv' and rsyncs[1].split()[1] == '-aHv'
    assert rsyncs[0].split()[2:] == rsyncs[1].split()[2:]
    assert status is True
    assert len(warnings) == 1 and '/img/rocky9' in warnings[0]


def test_an_unpack_that_fails_without_attributes_too_still_fails(monkeypatch, tmp_path):
    status, rsyncs, warnings = unpack_with_rsync_answers(monkeypatch, tmp_path, [23, 23])
    assert len(rsyncs) == 2
    assert status is False and not warnings
