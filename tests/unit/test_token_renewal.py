"""
Token renewal (TRIX-2460): a token from a password login is exchanged at POST /token for a
new one without the password, until [API] RENEW after that login. Each renewal asks again
whether the person is enabled and still who their own source says they are, and the new
token keeps the original login time, so renewing never moves the limit.
"""
import json
import os
import sys
import time
import types

import pytest
from flask import Flask
from jwt import decode, encode

DAEMON = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'daemon'))
TABLES = ['user', 'usergroup', 'usergroupmember', 'usergroupmap']
DAY = 24 * 3600


@pytest.fixture
def db(tmp_path, monkeypatch):
    import common.constant as constant
    from utils import database
    from utils.database import Database
    from utils.dbstructure import DBStructure

    original = constant.CONSTANT['DATABASE']['DATABASE']
    constant.CONSTANT['DATABASE']['DATABASE'] = str(tmp_path / 'renewal.db')
    database.local_thread.connection = None
    for table in TABLES:
        Database().create(table, DBStructure().get_database_table_structure(table))
    monkeypatch.setitem(constant.CONSTANT['PLUGINS'], 'PLUGINS_DIRECTORY', os.path.join(DAEMON, 'plugins'))
    monkeypatch.setitem(constant.CONSTANT['API'], 'EXPIRY', '3600')
    monkeypatch.setitem(constant.CONSTANT, 'AUTH', {'CHAIN': 'local, pam'})
    monkeypatch.setitem(constant.CONSTANT, 'AUDIT', {'LOGFILE': str(tmp_path / 'audit.log')})
    from utils.audit import Audit
    Audit._logger = None
    yield Database()
    for handler in list(Audit.logger().handlers):
        handler.close()
        Audit.logger().removeHandler(handler)
    Audit._logger = None
    constant.CONSTANT['DATABASE']['DATABASE'] = original
    database.local_thread.connection = None


@pytest.fixture
def app(db):
    from routes.auth import auth_blueprint
    from routes.config_user import user_blueprint
    flask_app = Flask(__name__)
    for blueprint in (auth_blueprint, user_blueprint):
        flask_app.register_blueprint(blueprint)
    return flask_app.test_client()


@pytest.fixture
def world(app, db):
    """alice is a local user; ood is the portal's delegate; ossam is known to the OS."""
    from utils.helper import Helper
    admin = {'x-access-tokens': encode({'id': 0}, 'test', 'HS256')}
    for name, fields in (('alice', {'password': 'alice-pw'}), ('ood', {'password': 'ood-pw', 'delegate': True})):
        response = app.post(f'/config/user/{name}', headers=admin, content_type='application/json',
                            data=json.dumps({'config': {'user': {name: fields}}}))
        assert response.status_code in (201, 204), response.data
    db.insert('user', Helper().make_rows({'username': 'ossam', 'source': 'pam', 'external_id': '1500',
                                          'enabled': '1', 'admin': '0', 'delegate': '0'}))
    ids = {row['username']: row['id'] for row in db.get_record(table='user')}
    return types.SimpleNamespace(alice=ids['alice'], ossam=ids['ossam'])


def _post(app, body):
    response = app.post('/token', data=json.dumps(body), content_type='application/json')
    return response.status_code, json.loads(response.data)


def _held(user_id, logged_in_ago=3600, expired_ago=60):
    """A token as a password login mints it, already expired: expiry never stops a renewal."""
    now = int(time.time())
    return encode({'id': user_id, 'exp': now - expired_ago, 'auth_time': now - logged_in_ago}, 'test', 'HS256')


def _os_knows(monkeypatch, uid=1500):
    """The OS behind the pam source knows ossam under this uid; None for not at all."""
    import grp
    import pwd

    def getpwnam(name):
        if name != 'ossam' or uid is None:
            raise KeyError(name)
        return types.SimpleNamespace(pw_name=name, pw_uid=uid, pw_gid=uid, pw_shell='/bin/bash')
    monkeypatch.setattr(pwd, 'getpwnam', getpwnam)
    monkeypatch.setattr(os, 'getgrouplist', lambda name, gid: [gid])
    monkeypatch.setattr(grp, 'getgrgid', lambda gid: types.SimpleNamespace(gr_name='ossam'))
    monkeypatch.setitem(sys.modules, 'pam', types.SimpleNamespace(
        pam=lambda: types.SimpleNamespace(authenticate=lambda *a, **k: False, reason='')))


# ── what can be renewed ─────────────────────────────────────────────────────

def test_a_password_login_carries_its_login_time(app, world):
    before = int(time.time())
    code, body = _post(app, {'username': 'alice', 'password': 'alice-pw'})
    assert code == 201, body
    claims = decode(body['token'], 'test', algorithms=['HS256'])
    assert claims['id'] == world.alice
    assert before <= claims.get('auth_time', 0) <= int(time.time())


def test_a_renewal_within_the_period_keeps_the_original_login_time(app, world):
    held = _held(world.alice, logged_in_ago=6 * DAY)
    original = decode(held, 'test', algorithms=['HS256'], options={'verify_exp': False})
    code, body = _post(app, {'token': held})
    assert code == 201, body
    claims = decode(body['token'], 'test', algorithms=['HS256'])
    assert claims['id'] == world.alice and claims['exp'] > time.time()
    assert claims['auth_time'] == original['auth_time'], 'renewing must not move the limit'
    code, body = _post(app, {'token': body['token']})
    assert code == 201 and decode(body['token'], 'test', algorithms=['HS256'])['auth_time'] == original['auth_time']


def test_a_renewal_past_the_period_is_refused(app, world, monkeypatch):
    import common.constant as constant
    code, body = _post(app, {'token': _held(world.alice, logged_in_ago=7 * DAY + 60)})
    assert code == 401 and 'too old to be renewed' in body['message'] and 'token' not in body
    monkeypatch.setitem(constant.CONSTANT['API'], 'RENEW', 2 * 3600)
    code, body = _post(app, {'token': _held(world.alice, logged_in_ago=3 * 3600)})
    assert code == 401 and 'too old to be renewed' in body['message'], '[API] RENEW sets the period'
    code, body = _post(app, {'token': _held(world.alice, logged_in_ago=3600)})
    assert code == 201, body
    monkeypatch.setitem(constant.CONSTANT['API'], 'RENEW', 0)
    code, body = _post(app, {'token': _held(world.alice, logged_in_ago=1)})
    assert code == 401 and 'too old to be renewed' in body['message'], 'a period of nothing renews nothing'


def test_only_a_token_from_a_password_login_is_renewed(app, world):
    """Without the login time there is nothing to bound a renewal by."""
    soon = int(time.time()) + 600
    delegated = _post(app, {'username': 'ood', 'password': 'ood-pw', 'on_behalf_of': 'alice'})[1]['token']
    ini_account = _post(app, {'username': 'luna', 'password': 'luna'})[1]['token']
    tokens = {'delegated': delegated,
              'configuration-file account': ini_account,
              'provision': encode({'node': 'node001', 'scope': 'provision', 'exp': soon}, 'test', 'HS256'),
              'from before renewal existed': encode({'id': world.alice, 'exp': soon}, 'test', 'HS256')}
    for kind, token in tokens.items():
        code, body = _post(app, {'token': token})
        assert code == 401 and 'cannot be renewed' in body['message'] and 'token' not in body, (kind, body)


def test_a_token_signed_with_another_key_is_refused(app, world):
    now = int(time.time())
    forged = encode({'id': world.alice, 'exp': now + 600, 'auth_time': now}, 'not-the-key', 'HS256')
    code, body = _post(app, {'token': forged})
    assert code == 401 and body == {'message': 'Token is invalid'}


# ── the person is asked about again at every renewal ────────────────────────

def test_a_disabled_user_is_refused(app, world, db):
    from utils.helper import Helper
    db.update('user', Helper().make_rows({'enabled': '0'}), [{'column': 'username', 'value': 'alice'}])
    code, body = _post(app, {'token': _held(world.alice)})
    assert code == 401 and 'is disabled' in body['message'] and 'token' not in body


def test_a_removed_user_is_refused_and_not_created_again(app, world, db, monkeypatch):
    _os_knows(monkeypatch)
    db.delete_row('user', [{'column': 'username', 'value': 'ossam'}])
    code, body = _post(app, {'token': _held(world.ossam)})
    assert code == 401 and 'does not exist any more' in body['message'] and 'token' not in body
    assert not db.get_record(table='user', where="username = 'ossam'"), 'a source that still knows them must not bring the row back'


def test_the_source_the_person_logged_in_through_decides(app, world, db, monkeypatch):
    """The row's own source is asked, without a credential, whether it still knows this person."""
    _os_knows(monkeypatch)
    code, body = _post(app, {'token': _held(world.ossam)})
    assert code == 201 and decode(body['token'], 'test', algorithms=['HS256'])['id'] == world.ossam, body
    _os_knows(monkeypatch, uid=None)
    code, body = _post(app, {'token': _held(world.ossam)})
    assert code == 401 and 'not known to any authentication source' in body['message'] and 'token' not in body
    _os_knows(monkeypatch, uid=1777)
    code, body = _post(app, {'token': _held(world.ossam)})
    assert code == 401 and 'not the same person' in body['message'] and 'token' not in body
    assert db.get_record(table='user', where=f"id = '{world.ossam}'")[0]['external_id'] == '1500'


def test_only_the_persons_own_source_is_asked(app, world, db, monkeypatch):
    """alice is local; an OS account of the same name is somebody else and is never asked."""
    import pwd
    from utils.helper import Helper
    monkeypatch.setattr(pwd, 'getpwnam', lambda name: pytest.fail('pam was asked about a local user'))
    db.update('user', Helper().make_rows({'enabled': '0'}), [{'column': 'username', 'value': 'alice'}])
    code, body = _post(app, {'token': _held(world.alice)})
    assert code == 401 and 'is disabled' in body['message']


# ── the trail ───────────────────────────────────────────────────────────────

def test_a_renewal_and_a_refusal_are_on_the_trail(app, world, tmp_path):
    assert _post(app, {'token': _held(world.alice)})[0] == 201
    assert _post(app, {'token': _held(world.alice, logged_in_ago=8 * DAY)})[0] == 401
    lines = [line for line in (tmp_path / 'audit.log').read_text().splitlines() if 'POST /token' in line]
    assert 'user=alice' in lines[-2] and 'outcome=renewed' in lines[-2] and 'code=201' in lines[-2], lines
    assert 'outcome=refused' in lines[-1] and 'code=401' in lines[-1] and 'renewal:' in lines[-1], lines
