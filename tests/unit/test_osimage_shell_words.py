"""
The path and the file names of an OS image are each one word to the commands that carry
them, whatever they hold: shell syntax in one runs nothing, and a space, which an image
name may hold, does not split it. The grab filters are judged where they come in.

The commands run for real. The filesystem plugin and the clean-up use the real tar, rsync
and rm; a grab, a push and a torrent get stand-ins that write down what they were given.
"""
import importlib
import inspect
import os
import shutil
import subprocess

import pytest

import plugins.osimage.filesystem.default as filesystem_module

RECORDER = """#!/bin/sh
for argument in "$@"; do printf '%s\\n' "$argument"; done >> "$RECORDED"
previous=''
for argument in "$@"; do [ "$previous" = '-o' ] && : > "$argument"; previous="$argument"; done
exit 0
"""


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """Stand-ins first on PATH; returns a function giving the arguments they received."""
    tools = tmp_path / 'tools'
    tools.mkdir()
    for tool in ('rsync', 'transmission-create', 'systemctl'):
        (tools / tool).write_text(RECORDER)
        (tools / tool).chmod(0o755)
    log = tmp_path / 'recorded'
    monkeypatch.setenv('PATH', f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv('RECORDED', str(log))
    return lambda: log.read_text().splitlines() if log.exists() else []


@pytest.fixture
def hostile(tmp_path, monkeypatch):
    """Gives a name with a space that makes a file when a shell evaluates it, and whether one did."""
    monkeypatch.chdir(tmp_path)
    return lambda label: (f'my {label}$(touch${{IFS}}ran-{label})', lambda: bool(list(tmp_path.rglob(f'ran-{label}'))))


def a_tree(directory):
    for tool in ('tar', 'rsync'):
        if not shutil.which(tool):
            pytest.skip(f'needs {tool}')
    (directory / 'etc').mkdir(parents=True)
    (directory / 'etc' / 'file').write_text('content')
    return directory


# ------------------------------------------------------------------------ grab and push

def transfer(operation, tmp_path, image_path, filesystems, excludes):
    module = importlib.import_module(f'plugins.osimage.operations.{operation}.default')
    plugin = module.Plugin()
    plugin.output = str(tmp_path / 'transfer.out')
    return (plugin.grab if operation == 'osgrab' else plugin.push)(
        'rocky9', str(image_path), 'node001', filesystems, excludes)


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
@pytest.mark.parametrize('filesystems', [[], ['/etc']])
def test_an_image_path_reaches_rsync_whole_and_runs_nothing(recorded, hostile, tmp_path, operation, filesystems):
    odd, ran = hostile('path')
    status, message, *_ = transfer(operation, tmp_path, tmp_path / odd, filesystems, ['/proc/*'])
    assert not ran(), 'the path was run by a shell'
    assert status, message
    assert [argument for argument in recorded() if argument.startswith(f'{tmp_path}/{odd}/')], \
        'the path did not reach rsync as one argument'


def test_a_wildcard_keeps_its_meaning(recorded, tmp_path):
    """Below the image a push names what the wildcard matches; in an exclude it is rsync's own."""
    image = tmp_path / 'my image'
    for entry in ('boot/vmlinuz', 'boot/initrd', 'etc'):
        (image / entry).mkdir(parents=True)
    status, message = transfer('ospush', tmp_path, image, ['/boot/*'], ['/var/lib/rpm/__db.*'])
    assert status, message
    assert [argument for argument in recorded() if argument.startswith(str(image))] == \
        [f'{image}/./boot/initrd', f'{image}/./boot/vmlinuz']
    assert '--exclude=/var/lib/rpm/__db.*' in recorded()
    transfer('ospush', tmp_path, image, [], [])
    assert recorded()[-3:] == [f'{image}/boot', f'{image}/etc', 'node001:/']


# ------------------------------------------------------- the filesystem plugin and the copy

@pytest.mark.parametrize('odd_side', ['source', 'destination'])
def test_a_clone_takes_its_paths_whole_and_runs_nothing(hostile, tmp_path, odd_side):
    odd, ran = hostile(odd_side)
    source, destination = [tmp_path / (odd if side == odd_side else side) for side in ('source', 'destination')]
    a_tree(source)
    destination.mkdir()
    status, message = filesystem_module.Plugin().clone(str(source), str(destination))
    assert not ran(), f'the {odd_side} path was run by a shell'
    assert status, message
    assert (destination / 'etc' / 'file').read_text() == 'content'


@pytest.mark.parametrize('odd_one', ['image', 'archive'])
def test_an_unpack_takes_its_path_and_file_whole_and_runs_nothing(hostile, tmp_path, monkeypatch, odd_one):
    # the plugin's rsync output goes to a fixed file in /tmp, which may be another user's
    real = filesystem_module.Helper.runcommand
    monkeypatch.setattr(filesystem_module.Helper, 'runcommand', lambda self, command, *args: real(
        self, command.replace('> /tmp/extract.out', f"> '{tmp_path}/extract.out'"), *args))
    odd, ran = hostile(odd_one)
    image = tmp_path / (odd if odd_one == 'image' else 'my image')
    image_file = f'{odd}.tar' if odd_one == 'archive' else 'my image-1.tar'
    files, tmp = tmp_path / 'files', tmp_path / 'tmp'
    for directory in (image, files, tmp):
        directory.mkdir()
    subprocess.run(['tar', '-C', str(a_tree(tmp_path / 'source')), '-cf', str(files / image_file), '.'], check=True)
    status, message = filesystem_module.Plugin().extract(str(image), str(files), image_file, str(tmp))
    assert not ran(), f'the {odd_one} was run by a shell'
    assert status, message
    assert (image / 'etc' / 'file').read_text() == 'content'
    assert os.listdir(tmp) == [] and (tmp_path / 'extract.out').exists()


def test_the_copy_makes_and_fills_a_destination_whole_and_runs_nothing(sqlite_db, hostile, tmp_path, monkeypatch):
    import utils.osimage
    from utils.database import Database
    from utils.helper import Helper
    odd, ran = hostile('destination')
    source, destination = a_tree(tmp_path / 'source'), tmp_path / odd
    for name, path in (('image1', source), ('image2', destination)):
        Database().insert('osimage', Helper().make_rows({'name': name, 'path': str(path)}))
    task = Database().insert('queue', Helper().make_rows({
        'subsystem': 'osimage', 'status': 'in progress', 'request_id': 'r1', 'task': 'clone_osimage',
        'param': 'image1:None:image2', 'noeof': 1, 'created': 'NOW'}))
    monkeypatch.setattr(utils.osimage, 'sleep', lambda seconds: None)
    monkeypatch.setattr(Helper, 'plugin_load', lambda self, *args, **kwargs: filesystem_module.Plugin)
    result = utils.osimage.OsImage().copy_osimage(task, 'r1')
    assert not ran(), 'the destination path was run by a shell'
    assert result is True
    assert (destination / 'etc' / 'file').read_text() == 'content'


# --------------------------------------------------------------- clean-up and the torrent

def test_a_cleanup_removes_the_named_file_only_and_runs_nothing(hostile, tmp_path):
    from plugins.osimage.other.cleanup import Plugin
    odd, ran = hostile('file')
    kept = ['my', 'image-1.tar', 'file']
    for name in kept + ['my image-1.tar', odd, '-r']:
        (tmp_path / name).write_text('')
    for name in ('my image-1.tar', odd, '-r'):
        status, _ = Plugin().cleanup(files_path=str(tmp_path), file_to_remove=name)
        assert status is True
    assert not ran(), 'the file name was run by a shell'
    assert sorted(os.listdir(tmp_path)) == sorted(kept)


def test_a_torrent_is_made_and_removed_by_name_and_runs_nothing(recorded, hostile, tmp_path):
    from plugins.boot.provision.torrent import Plugin
    odd, ran = hostile('image')
    files = tmp_path / 'files'
    files.mkdir()
    image_file = f'{odd}.tar.bz2'
    (files / image_file).write_text('')
    try:
        status, message = Plugin().create(image_file=image_file, files_path=str(files),
                                          server_ipaddress='10.141.255.254', server_port=7050)
    except FileNotFoundError as error:
        status, message = False, str(error)
    assert not ran(), 'the file name was run by a shell'
    assert status, message
    assert recorded()[:5] == ['-t', 'http://10.141.255.254:7050/announce', '-o', f'{image_file}.torrent', image_file]
    Plugin().cleanup(files_path=str(files), image_file=image_file)
    assert not ran(), 'the file name was run by a shell'
    assert os.listdir(files) == [image_file]


# ------------------------------------------------------------------- what a site relies on

SIGNATURES = {
    'osimage.operations.osgrab.default': {'grab': '(self, osimage, image_path, node, grab_filesystems=[], grab_exclude=[], nodry=False)'},
    'osimage.operations.ospush.default': {'push': '(self, osimage, image_path, node, grab_filesystems=[], grab_exclude=[], nodry=False)'},
    'osimage.filesystem.default': {'clone': '(self, source=None, destination=None)',
                                   'getpath': '(self, image_directory=None, osimage=None, tag=None)',
                                   'extract': '(self, image_path=None, files_path=None, image_file=None, tmp_directory=None)'},
    'osimage.other.cleanup': {'cleanup': '(self, files_path=None, file_to_remove=None)'},
    'boot.provision.torrent': {'create': '(self, image_file=None, files_path=None, server_ipaddress=None, server_port=None, server_protocol=None)',
                               'cleanup': '(self, files_path=None, image_file=None)'},
}


def test_the_plugins_are_called_as_a_site_calls_them():
    """A site has its own plugins and its own callers: names, order and defaults are the contract."""
    found = {module: {method: str(inspect.signature(getattr(importlib.import_module(f'plugins.{module}').Plugin, method)))
                      for method in methods} for module, methods in SIGNATURES.items()}
    assert found == SIGNATURES
