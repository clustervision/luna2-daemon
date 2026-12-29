"""
The fields of an OS image that reach a command on the controller arrive there as one
argument each, whatever they hold: the image path and the grab filters on a grab and a
push, the file names on a cleanup and a torrent. The commands are run for real, against
stand-ins for rsync, transmission-create and systemctl that write down what they were given.
"""
import importlib
import os
import shutil
import subprocess

import pytest

import common.validate_input as validate_input
from common.database_layout import DATABASE_LAYOUT_osimage, DATABASE_LAYOUT_osimagetag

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


def transfer(operation, tmp_path, image_path, filesystems, excludes, nodry=False):
    module = importlib.import_module(f'plugins.osimage.operations.{operation}.default')
    plugin = module.Plugin()
    plugin.output = str(tmp_path / 'transfer.out')
    return (plugin.grab if operation == 'osgrab' else plugin.push)(
        'rocky9', str(image_path), 'node001', filesystems, excludes, nodry)


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
@pytest.mark.parametrize('where', ['path', 'filesystem', 'exclude'])
@pytest.mark.parametrize('filesystems', [[], ['/etc']])
def test_shell_syntax_in_a_path_or_a_filter_runs_nothing(recorded, tmp_path, monkeypatch, operation, where, filesystems):
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / 'marker'
    hostile = f";touch${{IFS}}{marker};"
    image_path = f"{tmp_path}/image{hostile}" if where == 'path' else tmp_path / 'image'
    if where == 'filesystem':
        if not filesystems:
            pytest.skip('no filesystem to name without one')
        filesystems = [f"/etc{hostile}"]
    transfer(operation, tmp_path, image_path, filesystems, [hostile] if where == 'exclude' else [])
    assert not marker.exists(), 'the value was read by a shell'
    assert any(hostile in argument for argument in recorded()), 'the value did not reach rsync'


@pytest.mark.parametrize('operation,expected', [
    ('osgrab', ['node001:/./', '{image}/', 'node001:/./boot', '{image}/']),
    ('ospush', ['{image}/./', 'node001:/', '{image}/./boot', 'node001:/']),
])
def test_the_usual_filters_reach_rsync_as_they_are_written(recorded, tmp_path, operation, expected):
    image = tmp_path / 'image'
    (image / 'boot').mkdir(parents=True)
    excludes = ['/proc/*', 'lost+found/', '/etc/udev/rules.d/*-persistent-*', '/var/lib/rpm/__db.*']
    status, message, *_ = transfer(operation, tmp_path, image, ['/', '/boot'], excludes)
    assert status, message
    arguments = recorded()
    assert [argument for argument in arguments if argument.startswith('--exclude=')] == \
        [f"--exclude={exclude}" for exclude in excludes] * 2
    assert [argument for argument in arguments if 'node001:' in argument or argument.startswith(str(image))] == \
        [item.format(image=image) for item in expected]


def test_a_push_of_the_whole_image_sends_what_a_wildcard_matches(recorded, tmp_path):
    image = tmp_path / 'image'
    for entry in ('etc', 'var', '.hidden'):
        (image / entry).mkdir(parents=True)
    status, message = transfer('ospush', tmp_path, image, [], [])
    assert status, message
    assert [argument for argument in recorded() if argument.startswith(str(image))] == [f"{image}/etc", f"{image}/var"]


def test_a_push_of_an_empty_image_names_the_wildcard_to_rsync(recorded, tmp_path):
    image = tmp_path / 'image'
    image.mkdir()
    transfer('ospush', tmp_path, image, [], [])
    assert f"{image}/*" in recorded()


def test_a_grab_of_the_whole_node_leaves_the_wildcard_to_the_node(recorded, tmp_path):
    """With rsync's own wildcards (-s) a grab would also take the dot files, /root/.ssh among them."""
    transfer('osgrab', tmp_path, tmp_path / 'image', [], [])
    assert recorded()[-2:] == ['node001:/*', f"{tmp_path}/image/"]
    assert not [option for option in recorded() if option.startswith('-') and not option.startswith('--') and 's' in option]


@pytest.mark.parametrize('nodry', [False, True])
@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
def test_only_a_real_run_goes_without_the_dry_run_flag(recorded, tmp_path, operation, nodry):
    transfer(operation, tmp_path, tmp_path / 'image', ['/etc'], [], nodry)
    options = [argument for argument in recorded() if argument.startswith('-') and not argument.startswith('--')]
    assert any('n' in option for option in options) is not nodry


def test_a_failing_rsync_fails_the_transfer_with_what_it_said(tmp_path, monkeypatch):
    tools = tmp_path / 'tools'
    tools.mkdir()
    (tools / 'rsync').write_text("#!/bin/sh\necho 'no route to node' >&2\nexit 12\n")
    (tools / 'rsync').chmod(0o755)
    monkeypatch.setenv('PATH', f"{tools}{os.pathsep}{os.environ['PATH']}")
    status, message, *_ = transfer('osgrab', tmp_path, tmp_path / 'image', ['/etc'], [])
    assert status is False and 'no route to node' in message


def no_tools(tmp_path, monkeypatch, *kept):
    """A PATH that holds only the named tools, so any other command is missing."""
    tools = tmp_path / 'few-tools'
    tools.mkdir()
    for tool in kept:
        (tools / tool).symlink_to(shutil.which(tool))
    monkeypatch.setenv('PATH', str(tools))


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
@pytest.mark.parametrize('filesystems', [[], ['/etc']])
def test_a_missing_rsync_is_a_failed_transfer_not_an_exception(tmp_path, monkeypatch, operation, filesystems):
    """A group push drops what a node raises, so the node would go unreported."""
    no_tools(tmp_path, monkeypatch, 'mkdir', 'truncate')
    returned = outcome(lambda: transfer(operation, tmp_path, tmp_path / 'image', filesystems, []))
    assert returned[0] is False, returned
    assert 'rsync' in returned[1] and 'transfer.out for details' in returned[1]


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
def test_an_output_file_that_cannot_be_written_is_a_failed_transfer(recorded, tmp_path, operation):
    (tmp_path / 'transfer.out').mkdir()
    returned = outcome(lambda: transfer(operation, tmp_path, tmp_path / 'image', [], []))
    assert returned[0] is False, returned


def outcome(call):
    """What a plugin returned, or the exception it let out where a caller expects a tuple."""
    try:
        return call()
    except Exception as error:
        return 'raised', repr(error)


@pytest.mark.parametrize('cause', ['no directory', 'no command', 'timeout'])
def test_a_cleanup_that_cannot_run_is_a_failure_not_an_exception(tmp_path, monkeypatch, cause):
    """The housekeeper leaves a task behind when a plugin raises."""
    from plugins.osimage.other import cleanup
    files = tmp_path / 'files'
    if cause != 'no directory':
        files.mkdir()
    if cause == 'no command':
        no_tools(tmp_path, monkeypatch)
    if cause == 'timeout':
        slow(tmp_path, monkeypatch, 'rm')
    returned = outcome(lambda: cleanup.Plugin().cleanup(files_path=str(files), file_to_remove='old.tar.bz2'))
    assert returned[0] is False, returned
    assert returned[1]


@pytest.mark.parametrize('cause', ['no command', 'timeout'])
def test_a_torrent_that_cannot_be_made_is_a_failure_and_leaves_the_working_directory(tmp_path, monkeypatch, cause):
    """An exception would skip the fallback method of the cluster as well."""
    from plugins.boot.provision.torrent import Plugin
    monkeypatch.chdir(tmp_path)
    files = tmp_path / 'files'
    files.mkdir()
    (files / 'image.tar.bz2').write_text('')
    if cause == 'no command':
        no_tools(tmp_path, monkeypatch)
    else:
        slow(tmp_path, monkeypatch, 'transmission-create')
    returned = outcome(lambda: Plugin().create(image_file='image.tar.bz2', files_path=str(files),
                                               server_ipaddress='10.141.255.254', server_port=7050))
    assert os.getcwd() == str(tmp_path)
    assert returned[0] is False, returned


def test_a_torrent_cleanup_without_its_directory_still_restarts_the_seeder(recorded, tmp_path):
    from plugins.boot.provision.torrent import Plugin
    returned = outcome(lambda: Plugin().cleanup(files_path=str(tmp_path / 'gone'), image_file='image.tar.bz2'))
    assert returned[0] is True, returned
    assert recorded() == ['restart', 'aria2c.service']


def slow(tmp_path, monkeypatch, tool):
    """The tool outlives a limit that is cut to a moment for both ways of running it."""
    from utils.helper import Helper
    tools = tmp_path / 'slow-tools'
    tools.mkdir()
    (tools / tool).write_text('#!/bin/sh\nexec sleep 1\n')
    (tools / tool).chmod(0o755)
    monkeypatch.setenv('PATH', f"{tools}{os.pathsep}{os.environ['PATH']}")
    real_run, real_command = subprocess.run, Helper.runcommand
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: real_run(*args, **{**kwargs, **({'timeout': 0.2} if 'timeout' in kwargs else {})}))
    monkeypatch.setattr(Helper, 'runcommand', lambda self, command, code=False, limit=7200: real_command(self, command, code, 0.2))


def test_a_cleanup_removes_the_file_and_runs_nothing_else(tmp_path):
    from plugins.osimage.other.cleanup import Plugin
    marker = tmp_path / 'marker'
    hostile = f"old.tar.bz2;touch${{IFS}}{marker.name}"
    for name in ('old.tar.bz2', hostile, '-r'):
        (tmp_path / name).write_text('')
    for name in ('old.tar.bz2', hostile, '-r'):
        status, _ = Plugin().cleanup(files_path=str(tmp_path), file_to_remove=name)
        assert status is True
    assert not marker.exists(), 'the file name was read by a shell'
    assert sorted(os.listdir(tmp_path)) == []


def test_a_torrent_is_made_and_removed_by_name_and_runs_nothing_else(recorded, tmp_path):
    from plugins.boot.provision.torrent import Plugin
    files = tmp_path / 'files'
    files.mkdir()
    hostile = 'image.tar.bz2;touch${IFS}marker'
    (files / hostile).write_text('')
    try:
        status, message = Plugin().create(image_file=hostile, files_path=str(files),
                                          server_ipaddress='10.141.255.254', server_port=7050)
    except FileNotFoundError as error:
        status, message = False, str(error)
    assert not (files / 'marker').exists(), 'the file name was read by a shell'
    assert status, message
    assert recorded()[:5] == ['-t', 'http://10.141.255.254:7050/announce', '-o', f"{hostile}.torrent", hostile]
    Plugin().cleanup(files_path=str(files), image_file=hostile)
    assert sorted(os.listdir(files)) == [hostile]


@pytest.fixture
def lenient():
    state = validate_input._st()
    state.strict_name, state.strict_match, state.error, state.skip_list = False, None, None, []
    yield state
    state.error = None


FILE_FIELDS = sorted({column['column'] for column in DATABASE_LAYOUT_osimage + DATABASE_LAYOUT_osimagetag
                      if column['column'].endswith('file')})


def test_every_file_column_of_an_image_is_a_file_field_here():
    assert FILE_FIELDS == ['imagefile', 'initrdfile', 'kernelfile']


@pytest.mark.parametrize('field', FILE_FIELDS)
@pytest.mark.parametrize('value', [
    'compute-1792764835.tar.bz2', 'compute-1792764789-vmlinuz-5.14.0-687.60.1.el9_8.x86_64',
    'my image-1792764835.tar.bz2', 'debian-1792764789-initramfs-6.12.38+deb13-amd64', 'kickstart', ''])
def test_a_file_field_takes_what_a_pack_names_and_an_empty_one(lenient, field, value):
    assert validate_input.filter_data(value, field) == value
    assert lenient.error is None


@pytest.mark.parametrize('field', FILE_FIELDS)
@pytest.mark.parametrize('value', ['a;id', 'a$(id)', 'a`id`', 'a|id', 'a&id', 'a>b', '../a', 'a/b', 'a${IFS}b', 'a\\', 'a*'])
def test_a_file_field_refuses_shell_syntax_and_a_path(lenient, field, value):
    validate_input.filter_data(value, field)
    assert lenient.error and field in lenient.error


def sent(body):
    """The body as the route receives it, or None where the filter refuses it."""
    data = validate_input.parse_item(body)
    return None if validate_input._st().error else data


@pytest.mark.parametrize('field', FILE_FIELDS)
@pytest.mark.parametrize('shown,name', [('!!my image.tar.bz2!!', 'my image.tar.bz2'), ('!!!!', ''), ('!!!!a.img!!!!', 'a.img')])
def test_the_mark_of_a_missing_file_does_not_block_an_edit_or_an_import(lenient, field, shown, name):
    assert sent({'config': {'osimage': {'img': {field: shown}}}}) == {'config': {'osimage': {'img': {field: name}}}}
    assert sent({'osimage': [{field: shown}], 'osimagetag': [{field: shown}]}) == {
        'osimage': [{field: name}], 'osimagetag': [{field: name}]}


@pytest.mark.parametrize('field', FILE_FIELDS)
@pytest.mark.parametrize('value', ['!!a;id!!', '!!$(id)!!', '!!a', 'a!!', '!a!', '!!a!!;id', '!!../a!!', '!!!!!'])
def test_the_mark_of_a_missing_file_hides_nothing_from_the_rule(lenient, field, value):
    assert sent({'config': {'osimage': {'img': {field: value}}}}) is None


def test_a_firmware_entry_takes_no_marks(lenient):
    assert sent({'config': {'firmwarecatalog': {'fw': {'imagefile': '!!a.bin!!'}}}}) is None


def test_a_node_and_a_group_that_name_their_image_are_left_as_they_are(lenient):
    body = {'config': {'node': {'node001': {'osimage': 'my image'}}}}
    assert sent(body) == {'config': {'node': {'node001': {'osimage': 'my image'}}}}


QUOTED = [('"/var/log/*"', '/var/log/*'), ("'/var/log/*'", '/var/log/*'), ('/var/"log"/*', '/var/log/*'),
          ('/var/log/\\*', '/var/log/*'), ("'/var/log/\\*'", '/var/log/\\*'), ('/var/log/*', '/var/log/*'),
          ('"--delete"', '--delete'), ('"a\tb"', 'a\tb'), ('$(id)', '$(id)'), ('""', '')]


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
@pytest.mark.parametrize('written,meant', QUOTED)
def test_a_quoted_filter_means_what_it_meant_to_a_shell(recorded, tmp_path, operation, written, meant):
    """One filter stays one argument, without the quotes and backslashes a shell removed."""
    status, *_ = transfer(operation, tmp_path, tmp_path / 'image', [], ['/proc/*', written])
    assert status is True
    assert [argument for argument in recorded() if argument.startswith('--exclude=')] == \
        ['--exclude=/proc/*', f"--exclude={meant}"]
    assert not [argument for argument in recorded() if argument.startswith('-') and
                not argument.startswith(('--exclude=', '-aH', '-n', '--numeric-ids', '--delete-after'))]


@pytest.mark.parametrize('operation', ['osgrab', 'ospush'])
@pytest.mark.parametrize('where', ['exclude', 'filesystem'])
@pytest.mark.parametrize('written', ['"/home/my', "it's", 'ends\\'])
def test_a_filter_with_an_open_quote_stops_the_transfer(recorded, tmp_path, operation, where, written):
    """A filter that cannot be read must not become a pattern that protects nothing."""
    filesystems, excludes = (['/etc'], [written]) if where == 'exclude' else ([written], [])
    status, message, *_ = transfer(operation, tmp_path, tmp_path / 'image', filesystems, excludes, True)
    assert status is False and written in message
    assert recorded() == []


@pytest.mark.parametrize('operation,expected', [('osgrab', 'node001:/./boot'), ('ospush', '{image}/./boot')])
def test_a_quoted_filesystem_means_what_it_meant_to_a_shell(recorded, tmp_path, operation, expected):
    image = tmp_path / 'image'
    (image / 'boot').mkdir(parents=True)
    status, *_ = transfer(operation, tmp_path, image, ['"/boot"'], [])
    assert status is True and expected.format(image=image) in recorded()
