#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
Who gets a file below /files, on both ways in: the web server asking /filesauth with the
raw request target, and the daemon's own /files/<name>. One function decides for both.
An OS image is what the database names as one, whatever its extension, and goes to a
node and to the configuration-file account only. Any other file with an image-like
extension needs a token of any kind; the rest is open, as a booting node has none yet.
"""

import glob
import json
import os
import re
from urllib.parse import quote

import pytest
from jwt import encode

from cases.route_requirements_cases import app as routes_app
from test_tpm_node_account import DAEMON, audit, bare  # noqa: F401 - fixtures

pytest.importorskip('base.authentication')

IMAGE, TAGGED, SITE = 'compute.tar.bz2', 'compute-1700000000.tar.bz2', 'site-data.tar.gz'
# as a site's own osimage plugin may name them
ODD, ODD_TAGGED = 'custom-1766000000.sqfs', 'custom 1700000000.image'
IMAGES = (IMAGE, f'{IMAGE}.torrent', TAGGED, f'{TAGGED}.torrent', ODD, f'{ODD}.torrent', ODD_TAGGED, f'{ODD_TAGGED}.torrent')
# what the pack plugins and the firmware catalogue write, per distribution, and a site's own
BOOT_FILES = ('compute-1766000000-vmlinuz-5.14.0-611.30.1.el9_7.x86_64',
              'compute-1766000000-initramfs-5.14.0-611.30.1.el9_7.x86_64',
              'compute-1766000000-vmlinuz-5.14.0-611.30.1.el9_7.x86_64+debug',
              'compute-1766000000-vmlinuz-4.18.0-553.el8_10.aarch64',
              'ubuntu-1766000000-vmlinuz-6.8.0-45-generic',
              'ubuntu-1766000000-initramfs-6.8.0-45-generic',
              'debian-1766000000-vmlinuz-6.9.7+bpo-amd64',
              'sles-1766000000-vmlinuz-5.14.21-150500.55.52-default',
              'my image-1766000000-vmlinuz-6.1.0-18-amd64',
              'bmc-7.10.bin', 'vmlinuz', 'ipxe.efi',
              'custom-vmlinuz-6.8.0~rc1(site)', 'custom-initrd@6.8.0,site.img', "custom's kernel")


def template_files():
    """every fixed name a boot template fetches from /files"""
    names = set()
    for template in glob.glob(os.path.join(DAEMON, 'templates', '*.cfg')):
        with open(template, encoding='utf-8') as handle:
            names.update(re.findall(r'/files/([^\s{}|]+)', handle.read()))
    return sorted(names)


def tokens():
    return {'none': None,
            'post-boot': encode({'node': 'node001', 'aud': 'luna-post-boot'}, 'test', 'HS256'),
            'person': encode({'id': 7}, 'test', 'HS256'),
            'administrator': encode({'id': 8}, 'test', 'HS256'),
            'node': encode({'node': 'node001', 'scope': 'provision'}, 'test', 'HS256'),
            'rootus': encode({'id': 0}, 'test', 'HS256')}


@pytest.fixture
def files(bare, tmp_path, monkeypatch):
    """The image of bare, one with an unusual name, a tag of each, their torrents and a site's own tarball."""
    import common.constant as constant
    monkeypatch.setitem(constant.CONSTANT['FILES'], 'IMAGE_FILES', str(tmp_path))
    bare('osimagetag', name='old', osimageid=1, imagefile=TAGGED)
    custom = bare('osimage', name='custom', kernelfile='custom-vmlinuz', initrdfile='custom-initrd', imagefile=ODD)
    bare('osimagetag', name='old', osimageid=custom, imagefile=ODD_TAGGED)
    bare('osimage', name='unpacked')
    bare('user', username='alice', source='local', enabled='1', admin='0', delegate='0')
    bare('user', username='bob', source='local', enabled='1', admin='1', delegate='0')
    for name in IMAGES + (SITE,) + BOOT_FILES + tuple(template_files()):
        (tmp_path / name).write_bytes(b'content')
    return tmp_path


def web(uri, token=None):
    """the answer the web server gets for a raw request target"""
    headers = {'X-Original-URI': uri}
    if token:
        headers['x-access-tokens'] = token
    response = routes_app().test_client().get('/filesauth', headers=headers)
    return response.status_code, json.loads(response.data)['message'] if response.is_json else None


def direct(name, token=None):
    """the answer of the daemon's own route"""
    response = routes_app().test_client().get('/files/' + quote(name), headers={'x-access-tokens': token} if token else {})
    return response.status_code, '' if response.status_code == 200 else json.loads(response.data)['message']


@pytest.mark.parametrize('target', [
    '/files/compute.tar.bz2?x', '/files/compute.tar.bz2?x=1', '/files/compute.tar.bz2?a.png',
    '/files/compute.tar.bz2#x', '/files/compute.tar.bz%32', '/files/compute.tar.b%7A2',
    '/files/compute.tar.b%7a2', '/files/compute%2Etar%2Ebz2', '/files/compute.tar.bz2?x#y',
    '/files/boot.img/../compute.tar.bz2?x', '//files//compute.tar.bz2?x', '/x/../files/compute.tar.bz2?x',
    '/files/%2e/compute.tar.bz2?x', '/files%2Fcompute.tar.bz2?x',
    '/files/custom-1766000000.sqfs?x', '/files/custom-1766000000%2Esqfs', '/files/x/../custom%201700000000.image',
])
def test_an_image_asked_for_in_disguise_needs_a_token(files, target):
    """the decision is taken on the file the web server serves, not on the text of the target"""
    assert web(target) == (401, 'A valid token is missing')
    assert web(target, tokens()['node']) == (200, 'Go'), 'a node still fetches it'


@pytest.mark.parametrize('target', [
    'http://controller:7051/files/vmlinuz', 'files/vmlinuz', '/boot/vmlinuz', '/files', '/files/',
    '/files/../vmlinuz', '/files/../../etc/passwd', '/files/vmlinuz%zz', '/files/vmlinuz%2', '/files/vmlinuz%00',
])
def test_a_target_that_is_no_file_below_files_is_refused(files, target):
    """also with the best token there is: nothing can be said about what would be served"""
    assert web(target, tokens()['rootus']) == (401, 'Invalid request uri')


@pytest.mark.parametrize('name', BOOT_FILES + tuple(template_files()))
def test_what_a_node_fetches_before_it_has_a_token_stays_open(files, name):
    """whatever the name: a site's own plugin names kernel and ramdisk as it likes"""
    for target in (f'/files/{quote(name)}', f'/files/{quote(name)}?x=1', f'/files/{quote(name)}?a.tar.bz2',
                   f'//files/./{quote(name)}'):
        assert web(target) == (200, 'Go'), target
    assert direct(name)[0] == 200


def test_the_boot_templates_were_read():
    assert {'systemrescue.iso', 'grub2_efi_autofind.img'} <= set(template_files())


@pytest.mark.parametrize('kind', ['none', 'post-boot', 'person', 'administrator', 'node', 'rootus'])
@pytest.mark.parametrize('name', IMAGES + (SITE,))
def test_who_downloads_which_file(files, audit, kind, name):
    """an OS image and its torrent go to a node and to the configuration-file account only"""
    token = tokens()[kind]
    if kind == 'none':
        reason = 'A valid token is missing'
    elif kind == 'post-boot':
        reason = 'Token is invalid'
    elif kind in ('person', 'administrator') and name != SITE:
        reason = f'{name} is an OS image: only a node and the configuration-file account download it'
    else:
        reason = None
    assert web('/files/' + quote(name), token) == ((401, reason) if reason else (200, 'Go'))
    assert direct(name, token) == ((401, f'Authentication error: {reason}') if reason else (200, ''))
    refused = [(record['userid'], record['path'], record['outcome'], record['code']) for record in audit]
    user_id = {'person': 7, 'administrator': 8}.get(kind)
    assert refused == ([(user_id, f'/files/{name}', 'refused', 401)] * 2 if user_id and reason else [])


@pytest.fixture
def queries(monkeypatch):
    """every statement that reaches the database"""
    from utils import database
    seen = []

    class Cursor:
        def __init__(self, real):
            self.real = real

        def execute(self, query, *args):
            seen.append(query)
            return self.real.execute(query, *args)

        def __getattr__(self, name):
            return getattr(self.real, name)
    database.Database()
    monkeypatch.setattr(database.local_thread, 'cursor', Cursor(database.local_thread.cursor))
    return seen


def test_a_node_and_rootus_cost_no_query_and_anybody_else_one(files, queries):
    """nodes fetch their image all at once; kernel and ramdisk, asked without a token, cost one"""
    for kind in ('node', 'rootus'):
        for name in IMAGES + (SITE, 'vmlinuz'):
            assert web('/files/' + quote(name), tokens()[kind]) == (200, 'Go')
            assert direct(name, tokens()[kind])[0] == 200
    assert web(f'/files/{IMAGE}')[0] == 401 and direct(SITE)[0] == 401, 'refused on the extension alone'
    assert queries == []
    assert web('/files/vmlinuz') == (200, 'Go')
    assert len(queries) == 1, queries
    assert web(f'/files/{ODD}', tokens()['person'])[0] == 401
    assert len(queries) == 2, queries


@pytest.mark.parametrize('name', ["custom-1766000000.sqfs' OR '1'='1", "x' UNION SELECT password FROM user --",
                                  'vmlinuz"; DROP TABLE osimage; --'])
def test_a_quote_in_the_name_stays_out_of_the_query(files, queries, name):
    assert web('/files/' + quote(name)) == (200, 'Go'), 'no OS image, no extension that asks a token'
    assert web('/files/' + quote(name) + '.tar', tokens()['person']) == (200, 'Go')
    assert len(set(queries)) == 1, 'the same statement whatever is asked'
    assert not [word for word in ("'1'", 'password', 'DROP', 'vmlinuz') if word in queries[0]]
    assert web(f'/files/{ODD}')[0] == 401, 'the images are still there and still closed'


def test_a_database_that_does_not_answer_opens_nothing(files, monkeypatch):
    """whether a name is an OS image is unknown then, and unknown is not open"""
    from utils.database import Database
    monkeypatch.setattr(Database, 'get_record_query', lambda self, query=None: None)
    for name in (ODD, 'vmlinuz'):
        assert web(f'/files/{name}') == (401, 'The OS images could not be read')
        assert direct(name) == (401, 'Authentication error: The OS images could not be read')
        assert web(f'/files/{name}', tokens()['person'])[0] == 401
        assert web(f'/files/{name}', tokens()['node']) == (200, 'Go'), 'a node asks no lookup'
    assert web(f'/files/{IMAGE}') == (401, 'A valid token is missing')


def test_a_file_waiting_for_its_clean_up_is_still_an_image(files):
    """after a new pack or a removed image or tag the old file stays for a while, named by the queue only"""
    for status, name in (('queued', 'old-1600000000.sqfs'), ('in progress', 'older-1500000000.sqfs')):
        (files / name).write_bytes(b'content')
        row = dict(task='cleanup_old_provisioning', param=name, subsystem='housekeeper', status=status)
        from utils.database import Database
        from utils.helper import Helper
        Database().insert('queue', Helper().make_rows(row))
        assert web(f'/files/{name}') == (401, 'A valid token is missing')
        assert direct(name, tokens()['person'])[0] == 401
        assert web(f'/files/{name}.torrent', tokens()['person'])[0] == 401
        assert web(f'/files/{name}', tokens()['node']) == (200, 'Go')


def test_a_name_in_raw_bytes_is_the_name_in_the_database(files):
    """the web server hands the target on as bytes; they are the same file as their percent-encoding"""
    name = 'imag\u00e9-1766000000.sqfs'
    from utils.database import Database
    from utils.helper import Helper
    Database().insert('osimage', Helper().make_rows({'name': 'accent', 'imagefile': name}))
    as_header = name.encode('utf-8').decode('latin-1')
    assert web('/files/' + quote(name)) == (401, 'A valid token is missing')
    assert web('/files/' + as_header) == (401, 'A valid token is missing')
    assert web('/files/' + as_header, tokens()['person'])[1].startswith(name + ' is an OS image'), 'shown as it is'
    for broken in ('/files/x\xff.sqfs', '/files/x%FF.sqfs', '/files/x\xc3.sqfs'):
        assert web(broken) == (200, 'Go'), 'no valid name, no image, and no error'


@pytest.mark.parametrize('name', [IMAGE, ODD, ODD_TAGGED])
def test_a_half_synced_image_is_the_image(files, name):
    """the other controller downloads beside the target, under the name of the image and a suffix"""
    partial = f'{name}.part-4711-0a1b2c3d'
    (files / partial).write_bytes(b'content')
    assert web('/files/' + quote(partial)) == (401, 'A valid token is missing')
    assert direct(partial)[0] == 401
    assert web('/files/' + quote(partial), tokens()['person'])[0] == 401
    assert web('/files/' + quote(partial), tokens()['rootus']) == (200, 'Go')
    assert web('/files/vmlinuz.part-4711-0a1b2c3d') == (200, 'Go'), 'a kernel on its way stays as open as the kernel'


def test_a_line_break_in_the_name_reaches_no_log_as_one(files, audit, caplog):
    from utils.database import Database
    from utils.helper import Helper
    name = 'x\nAUDIT user=root outcome=login.sqfs'
    Database().insert('osimage', Helper().make_rows({'name': 'forged', 'imagefile': name}))
    assert web('/files/' + quote(name), 'no-token-at-all')[0] == 401
    assert web('/files/' + quote(name), tokens()['person'])[0] == 401
    assert len(audit) == 1, 'the person was refused on the record'
    assert audit[0]['path'] == '/files/x\\nAUDIT user=root outcome=login.sqfs'
    written = [record.getMessage() for record in caplog.records] + [audit[0]['path'], audit[0]['detail']]
    assert len(written) > 3 and not [line for line in written if '\n' in line]


def test_the_shipped_web_server_file_serves_nothing_outside_files():
    """a root for the whole server and an empty location / hand out every file without asking the daemon"""
    with open(os.path.join(DAEMON, 'config', 'third-party', 'nginx-luna2.conf'), encoding='utf-8') as handle:
        active = [line.strip() for line in handle if line.strip() and not line.strip().startswith('#')]
    assert 'auth_request /filesauth;' in active, 'the file was read'
    assert not [line for line in active if line.startswith('root ')]
    assert active[active.index('location / {') + 1] == 'return 404;'
