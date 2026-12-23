"""
TRIX-2196: a new group gets the classic installer's diskless partscript and postscript
only when it will install in legacy mode. lpart mounts the root and writes fstab itself,
and runs whatever part/post a group carries before its own phases.
"""
import pytest

PART = 'bW91bnQgLW8gbXBvbD1pbnRlcmxlYXZlIC10IHRtcGZzIHRtcGZzIC9zeXNyb290Cg=='
POST = 'ZWNobyAndG1wZnMgLyB0bXBmcyBtcG9sPWludGVybGVhdmUgMCAwJyA+PiAvc3lzcm9vdC9ldGMvZnN0YWIK'


@pytest.fixture
def db(tmp_path):
    """A fresh, isolated SQLite database with the tables a group create touches."""
    import common.constant as constant
    from utils import database
    from utils.database import Database
    from utils.dbstructure import DBStructure
    from utils.helper import Helper

    original = constant.CONSTANT['DATABASE']['DATABASE']
    constant.CONSTANT['DATABASE']['DATABASE'] = str(tmp_path / 'unit.db')
    database.local_thread.connection = None
    for table in ['group', 'node', 'cluster', 'osimage', 'osimagetag', 'bmcsetup',
                  'redfishsetup', 'biosconfig', 'network', 'groupinterface', 'nodeinterface',
                  'ipaddress', 'monitor',
                  'queue', 'route', 'routemap', 'groupsecrets', 'switch', 'cloud', 'controller']:
        Database().create(table, DBStructure().get_database_table_structure(table))
    Database().insert('osimage', Helper().make_rows({'name': 'theosimage'}))
    Database().insert('network', Helper().make_rows({'name': 'cluster', 'network': '10.141.0.0', 'subnet': '16'}))
    yield Database()
    constant.CONSTANT['DATABASE']['DATABASE'] = original
    database.local_thread.connection = None


def _cluster(db, mode):
    from utils.helper import Helper
    db.insert('cluster', Helper().make_rows({'name': 'cluster', 'install_mode': mode}))


def _group(db, name, **fields):
    from base.group import Group
    status, response = Group().update_group(
        name=name, request_data={'config': {'group': {name: dict(
            {'osimage': 'theosimage', 'interfaces': [{'interface': 'BOOTIF', 'network': 'cluster'}]}, **fields)}}})
    assert status is True, response
    row = db.get_record(table='group', where=f'name = "{name}"')[0]
    return row['partscript'] or '', row['postscript'] or ''


@pytest.mark.parametrize('cluster_mode, group_mode, scripts', [
    (None, None, (PART, POST)),
    ('legacy', None, (PART, POST)),
    ('memboot', None, ('', '')),
    ('auto', None, ('', '')),
    ('memboot', 'legacy', (PART, POST)),
    ('legacy', 'sanitize', ('', '')),
])
def test_a_new_group_gets_the_diskless_scripts_only_in_legacy(db, cluster_mode, group_mode, scripts):
    _cluster(db, cluster_mode)
    fields = {'install_mode': group_mode} if group_mode else {}
    assert _group(db, 'new', **fields) == scripts


def test_scripts_the_request_supplies_are_kept_in_any_mode(db):
    _cluster(db, 'memboot')
    assert _group(db, 'new', partscript='ZWNobyBwYXJ0Cg==', postscript='ZWNobyBwb3N0Cg==') == \
        ('ZWNobyBwYXJ0Cg==', 'ZWNobyBwb3N0Cg==')


def test_an_existing_group_keeps_its_scripts_on_update(db):
    _cluster(db, None)
    assert _group(db, 'old') == (PART, POST)
    from utils.helper import Helper
    db.update('cluster', Helper().make_rows({'install_mode': 'memboot'}), [])
    assert _group(db, 'old', comment='touched') == (PART, POST)


def _stored_filter(db, name):
    """The group's own osimage_filter as the document an operator edits."""
    from base64 import b64decode
    stored = db.get_record(table='group', where=f'name = "{name}"')[0]['osimage_filter'] or ''
    return b64decode(stored).decode('utf-8') if stored else ''


def test_a_new_group_gets_the_default_osimage_filter(db):
    """TRIX-2277: an empty filter behaves like full -- a sync removes everything the
    image does not carry. A new group starts with the minimum excludes instead."""
    import json
    _cluster(db, 'auto')
    _group(db, 'new')
    document = _stored_filter(db, 'new')
    assert document, 'a new group has no osimage_filter'
    assert sorted(json.loads(document)) == ['no_new_files', 'preserve', 'preserve_empty']
    # RHEL keeps crontabs in var/spool/cron, Ubuntu one level down in crontabs/
    assert 'var/spool/cron/***' in json.loads(document)['preserve']
    from utils.osimagefilter import DEFAULT_B64
    assert db.get_record(table='group', where='name = "new"')[0]['osimage_filter'] == DEFAULT_B64


@pytest.mark.parametrize('cluster_mode', [None, 'legacy', 'auto', 'sync'])
def test_the_default_filter_does_not_depend_on_the_install_mode(db, cluster_mode):
    """It is inert under the classic installer, and a group moved to an lpart mode
    later must not be the one group in the cluster without it."""
    _cluster(db, cluster_mode)
    _group(db, 'new')
    assert _stored_filter(db, 'new')


def test_a_filter_the_request_supplies_is_kept(db):
    _cluster(db, 'auto')
    _group(db, 'new', osimage_filter='eyJwcmVzZXJ2ZSI6IFsicm9vdCJdfQo=')
    assert _stored_filter(db, 'new') == '{"preserve": ["root"]}\n'


def test_an_existing_group_keeps_its_empty_filter_on_update(db):
    """The default is for a create. An operator who cleared the filter, or a group
    that predates this, is left as it is."""
    from utils.helper import Helper
    _cluster(db, 'auto')
    _group(db, 'old')
    db.update('group', Helper().make_rows({'osimage_filter': ''}), [{'column': 'name', 'value': 'old'}])
    _group(db, 'old', comment='touched')
    assert _stored_filter(db, 'old') == ''


def test_an_operator_can_clear_the_filter_on_a_group(db):
    """The create default must not take the choice away: an explicit empty value
    clears the group's filter, and a later change does not seed it again."""
    _cluster(db, 'auto')
    _group(db, 'new')
    assert _stored_filter(db, 'new'), 'a new group has no osimage_filter to clear'
    _group(db, 'new', osimage_filter='')
    stored = db.get_record(table='group', where='name = "new"')[0]['osimage_filter']
    assert stored in (None, ''), f'the explicit clear left {stored!r} on the group'
    _group(db, 'new', comment='touched')
    stored = db.get_record(table='group', where='name = "new"')[0]['osimage_filter']
    assert stored in (None, ''), f'a later change put {stored!r} back on the group'


def test_a_node_in_the_group_inherits_the_default(db):
    """The filter is stored on the group only: the node resolves it at read time, so
    an operator editing the group's filter still reaches every node in it."""
    from base.node import Node
    _cluster(db, 'auto')
    _group(db, 'new')
    status, response = Node().update_node(
        name='node001', request_data={'config': {'node': {'node001': {'group': 'new'}}}})
    assert status is True, response
    status, response = Node().get_node(name='node001')
    assert status is True, response
    node = response['config']['node']['node001']
    assert node['_osimage_filter_source'] == 'group'
    from utils.osimagefilter import DEFAULT_B64
    assert node['osimage_filter'] == DEFAULT_B64
    assert db.get_record(table='node', where='name = "node001"')[0]['osimage_filter'] in (None, '')


def test_an_operator_can_clear_the_filter_on_a_node(db):
    """A node with a filter of its own is back to inheriting the group's once the
    operator clears it; nothing seeds the node's own column in its place."""
    from base.node import Node
    from utils.osimagefilter import DEFAULT_B64
    own = 'eyJwcmVzZXJ2ZSI6IFsicm9vdCJdfQo='
    _cluster(db, 'auto')
    _group(db, 'new')
    status, response = Node().update_node(name='node001', request_data={'config': {'node': {
        'node001': {'group': 'new', 'osimage_filter': own}}}})
    assert status is True, response
    assert db.get_record(table='node', where='name = "node001"')[0]['osimage_filter'] == own
    status, response = Node().update_node(
        name='node001', request_data={'config': {'node': {'node001': {'osimage_filter': ''}}}})
    assert status is True, response
    stored = db.get_record(table='node', where='name = "node001"')[0]['osimage_filter']
    assert stored in (None, ''), f'the explicit clear left {stored!r} on the node'
    status, response = Node().get_node(name='node001')
    assert status is True, response
    node = response['config']['node']['node001']
    assert node.get('_osimage_filter_source') == 'group', node.get('_osimage_filter_source')
    assert node.get('osimage_filter') == DEFAULT_B64


def test_the_default_is_a_filter_the_node_accepts(db):
    """lpart refuses an unknown key outright (internal/osimage/config.go, DisallowUnknownFields)
    and refuses a glob in preserve_empty (internal/osimage/filter.go, ValidateFilterPaths), so a
    default that grew a typo would fail every sync install rather than widen one."""
    import json
    accepted = {'preserve', 'preserve_empty', 'no_new_files', 'keep_extra', 'image_wins', 'verify'}
    _cluster(db, 'auto')
    _group(db, 'new')
    stored = _stored_filter(db, 'new')
    assert stored, 'a new group has no osimage_filter'
    document = json.loads(stored)
    assert set(document) <= accepted
    for path in document.get('preserve_empty', []):
        assert '*' not in path and '?' not in path
    for paths in document.values():
        for path in paths if isinstance(paths, list) else []:
            assert not set(path) & set('[]\\')
            assert not set(path.split('/')[0]) & set('*?')
