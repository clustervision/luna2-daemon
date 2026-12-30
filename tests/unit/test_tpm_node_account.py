#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
The node account: a local Luna user carrying the nodeaccount flag. Nodes sign in with it
on /tpm and get a provision token for a node Luna knows. It is good for that alone: no
/token, no renewal, no delegation, no route. Without one everything is as before, with
the configuration-file account. The install script names no account either way: post-boot
reports install.booted with a token no other route and no other daemon takes.
"""

import json
import os

import pytest
from jwt import decode, encode

from cases.route_requirements_cases import app as routes_app

pytest.importorskip('base.authentication')

DAEMON = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'daemon'))
NODE_PASSWORD = 'N0deAccountPassw0rd'
ADMIN_PASSWORD = 'Adm1nAccountPassw0rd'


@pytest.fixture
def bare(sqlite_db, monkeypatch):
    """A full schema with node001 in a group, security off, and no node account."""
    import common.constant as constant
    from utils.database import Database
    from utils.helper import Helper
    monkeypatch.setitem(constant.CONSTANT['API'], 'EXPIRY', '3600')
    monkeypatch.setitem(constant.CONSTANT['API'], 'PASSWORD', ADMIN_PASSWORD)
    monkeypatch.setitem(constant.CONSTANT['PLUGINS'], 'PLUGINS_DIRECTORY', os.path.join(DAEMON, 'plugins'))
    monkeypatch.setitem(constant.CONSTANT['TEMPLATES'], 'TEMPLATE_FILES', os.path.join(DAEMON, 'templates'))
    db = Database()

    def insert(table, **row):
        return db.insert(table, Helper().make_rows(row))
    insert('cluster', name='trinity', security=0, provision_method='http', provision_fallback='http')
    network = insert('network', name='cluster', network='10.141.0.0', subnet='16')
    controller = insert('controller', hostname='controller1', serverport=7050, beacon=1)
    insert('ipaddress', tableref='controller', tablerefid=controller, ipaddress='10.141.255.254', networkid=network)
    osimage = insert('osimage', name='compute', kernelfile='vmlinuz', initrdfile='initrd',
                     imagefile='compute.tar.bz2', distribution='redhat', osrelease='9')
    group = insert('group', name='compute', osimageid=osimage, provision_interface='BOOTIF')
    node = insert('node', name='node001', groupid=group)
    interface = insert('nodeinterface', nodeid=node, interface='BOOTIF', macaddress='aa:bb:cc:dd:ee:ff')
    insert('ipaddress', tableref='nodeinterface', tablerefid=interface, ipaddress='10.141.0.1', networkid=network)
    return insert


def user(name, **fields):
    """Create or change a user the way the route's base method does."""
    from base.user import User
    return User().update_user(name, {'config': {'user': {name: fields}}})


def admin_token():
    import common.constant as constant
    return encode({'id': 0}, constant.CONSTANT['API']['SECRET_KEY'], 'HS256')


@pytest.fixture
def cluster(bare):
    """as bare, with the node account luna-node"""
    status, message = user('luna-node', password=NODE_PASSWORD, nodeaccount=True)
    assert status is True, message
    return bare


@pytest.fixture
def chain_calls(monkeypatch):
    """Record every walk of the authentication chain; a node sign-in must make none."""
    from base.authentication import Authentication
    real, calls = Authentication.login, []

    def login(self, username=None, password=None):
        calls.append(username)
        return real(self, username, password)
    monkeypatch.setattr(Authentication, 'login', login)
    return calls


@pytest.fixture
def audit(monkeypatch):
    from utils.audit import Audit
    records = []
    monkeypatch.setattr(Audit, 'record', lambda self, **fields: records.append(fields))
    return records


def post(path, **body):
    response = routes_app().test_client().post(path, data=json.dumps(body), content_type='application/json')
    return response.status_code, json.loads(response.data)


def install_script():
    import common.constant as constant
    token = encode({'node': 'node001', 'scope': 'provision'}, constant.CONSTANT['API']['SECRET_KEY'], 'HS256')
    response = routes_app().test_client().get('/boot/install/node001', headers={'x-access-tokens': token})
    assert response.status_code == 200, response.data[:300]
    return response.data.decode()


def test_the_node_account_gets_a_provision_token_for_its_node(cluster, chain_calls):
    code, answer = post('/tpm/node001', username='luna-node', password=NODE_PASSWORD, tpm_sha256='')
    assert code == 200, answer
    claims = decode(answer['token'], 'test', algorithms=['HS256'])
    assert claims['node'] == 'node001' and claims['scope'] == 'provision' and 'id' not in claims
    assert chain_calls == [], 'a node sign-in never walks the authentication chain'


def test_its_token_is_refused_where_a_users_is_asked(cluster):
    code, answer = post('/tpm/node001', username='luna-node', password=NODE_PASSWORD)
    assert code == 200, answer
    client = routes_app().test_client()
    for path in ('/config/node', '/config/node/node001', '/config/cluster'):
        response = client.get(path, headers={'x-access-tokens': answer['token']})
        assert response.status_code == 403, (path, response.data)


def test_a_wrong_password_is_refused_and_audited_without_the_password(cluster, audit, monkeypatch):
    from base.authentication import Authentication
    logged = []
    auth = Authentication()
    for level in ('info', 'warning', 'error'):
        monkeypatch.setattr(auth.logger, level, lambda message, *args, **kwargs: logged.append(str(message)))
    status, message = auth.node_token({'username': 'luna-node', 'password': 'Wr0ngGuess'}, 'node001')
    assert (status, message) == (False, 'The node account luna-node is disabled or its password is incorrect')
    assert [(r['outcome'], r['code'], r['path']) for r in audit] == [('refused', 401, '/tpm/node001')]
    assert logged, 'the refusal is logged'
    assert not [line for line in logged + [str(audit)] if 'Wr0ngGuess' in line or NODE_PASSWORD in line]


@pytest.mark.parametrize('password', [None, '', ADMIN_PASSWORD, NODE_PASSWORD.lower(), 0])
def test_only_its_own_password_signs_it_in(cluster, password):
    from base.authentication import Authentication
    body = {'username': 'luna-node'} if password is None else {'username': 'luna-node', 'password': password}
    status, _ = Authentication().node_token(body, 'node001')
    assert status is False


def test_token_refuses_the_node_account_with_its_right_password(cluster):
    code, answer = post('/token', username='luna-node', password=NODE_PASSWORD)
    assert code == 401 and 'token' not in answer, answer
    assert 'node account' in str(answer)


def test_a_delegate_cannot_obtain_a_token_for_the_node_account(cluster):
    assert user('portal', password='Portal-Passw0rd', delegate=True)[0] is True
    code, answer = post('/token', username='portal', password='Portal-Passw0rd', on_behalf_of='luna-node')
    assert code == 403 and 'token' not in answer, answer
    assert user('alice', password='Alice-Passw0rd')[0] is True
    code, answer = post('/token', username='luna-node', password=NODE_PASSWORD, on_behalf_of='alice')
    assert code in (401, 403) and 'token' not in answer, answer


def test_a_token_of_a_user_who_became_the_node_account_is_dead(cluster):
    """a token from before the flag: not renewed, and refused on every route"""
    from utils.database import Database
    assert user('alice', password='Alice-Passw0rd')[0] is True
    code, answer = post('/token', username='alice', password='Alice-Passw0rd')
    assert code == 201, answer
    token = answer['token']
    client = routes_app().test_client()
    assert client.get('/whoami', headers={'x-access-tokens': token}).status_code == 200
    Database().update('user', [{'column': 'nodeaccount', 'value': '1'}], [{'column': 'username', 'value': 'alice'}])
    response = client.get('/whoami', headers={'x-access-tokens': token})
    assert response.status_code == 403 and b'node account' in response.data, response.data
    code, answer = post('/token', token=token)
    assert code == 401 and 'token' not in answer, answer


def test_the_node_account_is_a_local_user_without_other_flags(bare):
    for fields in ({'source': 'pam'}, {'source': 'ldap'}, {'admin': True}, {'delegate': True}):
        status, message = user('other', nodeaccount=True, **fields)
        assert status is False and 'node account' in message, (fields, message)
    assert user('luna-node', password=NODE_PASSWORD, nodeaccount=True)[0] is True
    for fields in ({'admin': True}, {'delegate': True}):
        status, message = user('luna-node', **fields)
        assert status is False and 'node account' in message, (fields, message)
    assert user('alice', password='Alice-Passw0rd', admin=True)[0] is True
    assert user('alice', nodeaccount=True)[0] is False, 'an admin does not become the node account'


def test_a_directory_account_of_the_same_name_never_signs_a_node_in(bare, chain_calls, monkeypatch):
    """a pam row named as the node account would be, and a chain that would verify anything"""
    from base.authentication import Authentication
    from utils.database import Database
    from utils.helper import Helper
    bare('user', username='luna-node', source='pam', enabled='1', admin='0', delegate='0')
    Database().update('user', Helper().make_rows({'nodeaccount': '1'}), [{'column': 'username', 'value': 'luna-node'}])
    monkeypatch.setattr(Authentication, 'login', lambda self, username=None, password=None: (7, 'verified'))
    code, answer = post('/tpm/node001', username='luna-node', password='whatever-pam-takes')
    assert code == 401 and 'token' not in answer, answer


def test_a_person_with_the_node_accounts_password_is_no_node(cluster, chain_calls):
    assert user('alice', password=NODE_PASSWORD)[0] is True
    code, answer = post('/tpm/node001', username='alice', password=NODE_PASSWORD)
    assert code == 401 and 'configuration-file account' in str(answer), answer
    assert chain_calls == []


def test_the_configuration_file_account_still_signs_a_node_in(cluster):
    """guard: an image packed before the node account existed keeps booting"""
    code, answer = post('/tpm/node001', username='luna', password=ADMIN_PASSWORD)
    assert code == 200, answer
    assert decode(answer['token'], 'test', algorithms=['HS256'])['scope'] == 'provision'


@pytest.mark.parametrize('username, password', [('luna-node', NODE_PASSWORD), ('luna', ADMIN_PASSWORD)])
def test_a_node_luna_does_not_know_gets_no_token(cluster, username, password):
    code, answer = post('/tpm/node001', username=username, password=password)
    assert code == 200, answer
    code, answer = post('/tpm/node999', username=username, password=password)
    assert code == 401 and 'token' not in answer, answer
    assert answer['message'] == {'message': 'invalid node'}


def test_without_a_node_account_the_name_is_refused_as_any_other(bare, chain_calls):
    code, answer = post('/tpm/node001', username='luna-node', password=NODE_PASSWORD)
    assert code == 401 and 'configuration-file account' in str(answer), answer
    code, answer = post('/tpm/node001', username='luna', password=ADMIN_PASSWORD)
    assert code == 200, answer
    assert chain_calls == []


def test_a_user_table_from_before_the_flag_is_as_no_node_account(bare, chain_calls):
    """guard, passes before the flag too: the column is absent until the daemon's own
    migration adds it"""
    from utils.database import Database
    assert user('alice', password='Alice-Passw0rd')[0] is True
    rows = Database().get_record(table='user')
    without = [{key: value for key, value in row.items() if key != 'nodeaccount'} for row in rows]
    real = Database.get_record

    def older(self, select=None, table=None, where=None, **kwargs):
        found = real(self, select=select, table=table, where=where, **kwargs)
        if table == 'user' and found:
            return [{key: value for key, value in row.items() if key != 'nodeaccount'} for row in found]
        return found
    try:
        Database.get_record = older
        assert without
        code, answer = post('/token', username='alice', password='Alice-Passw0rd')
        assert code == 201, answer
        assert post('/tpm/node001', username='luna', password=ADMIN_PASSWORD)[0] == 200
    finally:
        Database.get_record = real


def test_a_user_from_before_the_flag_shows_it_as_no(bare):
    """the migration adds the column empty; the listing says False, as for the other flags"""
    from base.user import User
    from utils.database import Database
    bare('user', username='old', source='local', enabled='1', admin='0', delegate='0')
    assert Database().get_record(table='user', where="username = 'old'")[0]['nodeaccount'] is None, 'the row holds nothing'
    shown = User().get_user('old')[1]['config']['user']['old']
    assert (shown['enabled'], shown['admin'], shown['delegate']) == (True, False, False)
    assert shown['nodeaccount'] is False


def test_two_node_accounts_each_sign_in_with_their_own_password_only(bare):
    """one per controller: the account of the first stays good when the second makes its own"""
    assert user('luna-node-controller1', password='First0nePassw0rd', nodeaccount=True)[0] is True
    assert user('luna-node-controller2', password='Sec0ndOnePassw0rd', nodeaccount=True)[0] is True
    for name, own, other in (('luna-node-controller1', 'First0nePassw0rd', 'Sec0ndOnePassw0rd'),
                             ('luna-node-controller2', 'Sec0ndOnePassw0rd', 'First0nePassw0rd')):
        code, answer = post('/tpm/node001', username=name, password=own)
        assert code == 200, (name, answer)
        assert decode(answer['token'], 'test', algorithms=['HS256'])['scope'] == 'provision'
        code, answer = post('/tpm/node001', username=name, password=other)
        assert code == 401 and 'token' not in answer, (name, answer)
    assert user('luna-node-controller2', enabled=False)[0] is True
    assert post('/tpm/node001', username='luna-node-controller1', password='First0nePassw0rd')[0] == 200


def test_the_flag_is_shown_and_set_through_the_route(bare):
    client = routes_app().test_client()
    headers = {'x-access-tokens': admin_token()}
    body = {'config': {'user': {'luna-node': {'password': NODE_PASSWORD, 'nodeaccount': 'yes'}}}}
    response = client.post('/config/user/luna-node', data=json.dumps(body), content_type='application/json', headers=headers)
    assert response.status_code == 201, response.data
    shown = json.loads(client.get('/config/user/luna-node', headers=headers).data)['config']['user']['luna-node']
    assert shown['nodeaccount'] is True and shown['delegate'] is False and 'password' not in shown


def test_a_disabled_or_removed_node_account_signs_nobody_in(cluster):
    from base.user import User
    assert user('luna-node', enabled=False)[0] is True
    code, answer = post('/tpm/node001', username='luna-node', password=NODE_PASSWORD)
    assert code == 401 and 'token' not in answer, answer
    assert post('/tpm/node001', username='luna', password=ADMIN_PASSWORD)[0] == 200, 'old images keep booting'
    assert User().delete_user('luna-node')[0] is True
    code, answer = post('/tpm/node001', username='luna-node', password=NODE_PASSWORD)
    assert code == 401 and 'configuration-file account' in str(answer), answer


# The token post-boot keeps on the node's disk.

def postboot_token(script):
    lines = [line for line in script.splitlines() if line.startswith('LUNA_TOKEN=')]
    assert len(lines) == 1, lines
    return lines[0].split('=', 1)[1]


def report(token, node='node001', **fields):
    body = {'monitor': {'status': {node: fields}}}
    response = routes_app().test_client().post(f'/monitor/node/{node}', data=json.dumps(body),
                                               content_type='application/json', headers={'x-access-tokens': token})
    return response.status_code


@pytest.mark.parametrize('with_node_account', [True, False])
def test_the_install_script_names_no_account_and_carries_a_post_boot_token(bare, with_node_account):
    if with_node_account:
        assert user('luna-node', password=NODE_PASSWORD, nodeaccount=True)[0] is True
    script = install_script()
    assert 'postboot.sh' in script, 'the post-boot segment is in the script'
    assert ADMIN_PASSWORD not in script and 'API_PASSWORD' not in script and '/tpm/' not in script
    claims = decode(postboot_token(script), 'test', algorithms=['HS256'], audience='luna-post-boot')
    assert claims == {'node': 'node001', 'aud': 'luna-post-boot'}, 'no scope and no expiry'


def test_the_post_boot_token_reports_booted_for_its_node_and_nothing_else(bare):
    from utils.database import Database
    bare('node', name='node002', groupid=1)
    token = postboot_token(install_script())
    assert report(token, state='install.booted') == 204
    monitor = Database().get_record(table='monitor', where="tableref = 'node'")
    assert [row['state'] for row in monitor][-1] == 'install.booted'
    assert report(token, state='install.setupbmc') == 401, 'a state with work behind it'
    assert report(token, state='install.booted', status='anything') == 401
    assert report(token, node='node002', state='install.booted') == 401
    assert [row['state'] for row in Database().get_record(table='monitor', where="tableref = 'node'")] == ['install.booted']


def test_every_other_route_that_asks_a_token_refuses_the_post_boot_token(bare):
    """derived from the route map, so the next route is covered without being named here"""
    from cases.route_requirements_cases import SKIP_METHODS, token_layer
    flask_app = routes_app()
    client = flask_app.test_client()
    headers = {'x-access-tokens': postboot_token(install_script())}
    asked, passed = 0, []
    for rule in flask_app.url_map.iter_rules():
        if token_layer(flask_app.view_functions[rule.endpoint]) is None:
            continue
        path = rule.rule
        for argument in rule.arguments:
            path = path.replace(f'<string:{argument}>', 'node001').replace(f'<{argument}>', 'node001')
        for method in rule.methods - SKIP_METHODS:
            if (rule.rule, method) == ('/monitor/node/<string:node>', 'POST'):
                continue
            asked += 1
            body = json.dumps({'monitor': {'status': {'node001': {'state': 'install.booted'}}}})
            response = client.open(path, method=method, headers=headers, data=body, content_type='application/json')
            if response.status_code != 401:
                passed.append(f'{method} {rule.rule} ({response.status_code})')
    assert asked > 100, 'the route map was read'
    assert not passed, f'the post-boot token is not refused with 401 on: {passed}'


def test_the_post_boot_token_is_no_login_and_fetches_no_file(bare, tmp_path, monkeypatch):
    import common.constant as constant
    from base.file import File
    token = postboot_token(install_script())
    code, answer = post('/token', token=token)
    assert code == 401 and 'token' not in answer, 'not renewed'
    monkeypatch.setitem(constant.CONSTANT['FILES'], 'IMAGE_FILES', str(tmp_path))
    (tmp_path / 'compute.tar.bz2').write_bytes(b'image')
    status, message = File().get_file('compute.tar.bz2', {'x-access-tokens': token}, '127.0.0.1')
    assert status is False and 'Token is invalid' in message
    gated = {'x-access-tokens': token, 'X-Original-URI': '/files/compute.tar.bz2'}
    response = routes_app().test_client().get('/filesauth', headers=gated)
    assert response.status_code != 200, 'no grant, whatever the answer'
    provision = encode({'node': 'node001', 'scope': 'provision'}, 'test', 'HS256')
    assert routes_app().test_client().get('/filesauth', headers=dict(gated, **{'x-access-tokens': provision})).status_code == 200, \
        'the install token still fetches the image'


def test_the_install_token_still_reports_every_state(bare):
    """guard: the token of the install itself is not narrowed"""
    token = encode({'node': 'node001', 'scope': 'provision'}, 'test', 'HS256')
    for state in ('install.setupbmc', 'install.success', 'install.booted'):
        assert report(token, state=state) == 204, state
    assert report(token, state='install.error', status='disk') == 204


def test_with_security_on_a_null_tpm_value_is_no_proof(bare):
    """a node without a stored value: null equals that, and would hand out its token to anyone"""
    from utils.database import Database
    Database().update('cluster', [{'column': 'security', 'value': '1'}], [{'column': 'name', 'value': 'trinity'}])
    code, answer = post('/tpm/node001', tpm_sha256=None)
    assert code == 401 and 'token' not in answer, answer
    Database().update('node', [{'column': 'tpm_sha256', 'value': 'ab12'}], [{'column': 'name', 'value': 'node001'}])
    assert post('/tpm/node001', tpm_sha256=None)[0] == 401
    code, answer = post('/tpm/node001', tpm_sha256='ab12')
    assert code == 200 and 'token' in answer, answer
