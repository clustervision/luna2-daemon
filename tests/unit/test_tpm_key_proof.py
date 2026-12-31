#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
The TPM key of a node on /tpm. With security off a node that offers a key is challenged,
a proven key is stored at first use, and after that a sign-in without proof or with another
key is reported in the audit trail: nothing refuses a node that gets a token without it.
With security on the stored key decides, and a node with nothing stored has to prove one.
A P-256 key made here stands in for the TPM.
"""

import json
import os
import re
from base64 import b64encode
from datetime import datetime, timedelta
from time import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt import decode, encode

from cases.route_requirements_cases import app as routes_app
from test_lpart_exit_states import CODE, REFUSED, REFUSED_WITH_CODE
from test_tpm_node_account import ADMIN_PASSWORD, NODE_PASSWORD, DAEMON, admin_token, audit, bare, cluster  # noqa: F401 - fixtures

pytest.importorskip('base.authentication')

NODE_ACCOUNT = {'username': 'luna-node', 'password': NODE_PASSWORD}
INI_ACCOUNT = {'username': 'luna', 'password': ADMIN_PASSWORD}


def keypair(private=None):
    """A key and its public half as the node sends it: DER, one base64 line."""
    private = private or ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.DER,
                                               serialization.PublicFormat.SubjectPublicKeyInfo)
    return private, b64encode(public).decode()


def sign(private, challenge):
    if isinstance(private, rsa.RSAPrivateKey):
        from cryptography.hazmat.primitives.asymmetric import padding
        return b64encode(private.sign(challenge.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
    return b64encode(private.sign(challenge.encode(), ec.ECDSA(hashes.SHA256()))).decode()


def challenge_for(node='node001', seconds=120, **claims):
    """A challenge as the daemon makes it, made here so a case does not need the first step."""
    claims = {'aud': 'tpm-challenge', 'node': node, 'exp': datetime.utcnow() + timedelta(seconds=seconds), **claims}
    return encode(claims, 'test', 'HS256')


def raw_post(path, **body):
    return routes_app().test_client().post(path, data=json.dumps(body), content_type='application/json')


def post(path, **body):
    response = raw_post(path, **body)
    return response.status_code, json.loads(response.data)


def proof(private, public, node='node001', challenge=None, account=None):
    """The second step: the key, a challenge and the signature over it."""
    challenge = challenge or challenge_for(node)
    return post(f'/tpm/{node}', tpm_pubkey=public, tpm_challenge=challenge,
                tpm_signature=sign(private, challenge), **(account or NODE_ACCOUNT))


def stored(node='node001'):
    from utils.database import Database
    return Database().get_record(table='node', where=f"name = '{node}'")[0]['tpm_pubkey']


def store(public, node='node001'):
    from utils.database import Database
    Database().update('node', [{'column': 'tpm_pubkey', 'value': public}], [{'column': 'name', 'value': node}])


def is_node_token(answer, node='node001'):
    claims = decode(answer['token'], 'test', algorithms=['HS256'])
    return claims['node'] == node and claims['scope'] == 'provision'


def outcomes(audit):
    return [(record['outcome'], record['path'], record['code']) for record in audit]


@pytest.fixture
def node_writes(monkeypatch):
    """Count the writes to the node table, without stopping them."""
    from utils.database import Database
    real, calls = Database.update, []

    def counting(self, table=None, row=None, where=None):
        calls.append(table)
        return real(self, table, row, where)
    monkeypatch.setattr(Database, 'update', counting)
    return calls


# The two steps.

@pytest.mark.parametrize('account', [NODE_ACCOUNT, INI_ACCOUNT])
def test_a_node_that_offers_a_key_gets_a_challenge_and_no_token(cluster, account):
    _, public = keypair()
    code, answer = post('/tpm/node001', tpm_pubkey=public, tpm_sha256='', **account)
    assert code == 200, answer
    assert set(answer) == {'challenge'}, 'a challenge, and no token before the proof'
    claims = decode(answer['challenge'], 'test', algorithms=['HS256'], audience='tpm-challenge')
    assert claims['node'] == 'node001' and 'scope' not in claims and 'id' not in claims
    assert 0 < claims['exp'] - time() <= 120, 'two minutes to answer, by the controller clock'
    assert stored() is None, 'offering a key stores nothing'


@pytest.mark.parametrize('account', [NODE_ACCOUNT, INI_ACCOUNT])
def test_both_steps_through_the_route_register_the_key_and_give_the_token(cluster, audit, account):
    private, public = keypair()
    code, answer = post('/tpm/node001', tpm_pubkey=public, **account)
    assert code == 200 and 'challenge' in answer and 'token' not in answer, answer
    code, answer = proof(private, public, challenge=answer['challenge'], account=account)
    assert code == 200 and set(answer) == {'token'}, answer
    assert is_node_token(answer)
    assert stored() == public
    assert outcomes(audit) == [('registered', '/tpm/node001', 200)]


def test_a_proven_key_is_stored_for_a_node_without_one(cluster, audit):
    private, public = keypair()
    code, answer = proof(private, public)
    assert code == 200 and is_node_token(answer), answer
    assert stored() == public, 'first use registers'
    assert outcomes(audit) == [('registered', '/tpm/node001', 200)]


def test_the_same_key_again_writes_nothing_and_reports_nothing(cluster, audit, node_writes):
    """guard: one write per node, once, and no audit line per sign-in of a healthy node"""
    private, public = keypair()
    store(public)
    del node_writes[:]
    for _ in range(3):
        code, answer = proof(private, public)
        assert code == 200 and is_node_token(answer), answer
    assert node_writes == [] and audit == [] and stored() == public


# Reported, never refused.

def test_another_key_than_the_stored_one_gets_the_token_and_an_audit_line(cluster, audit):
    _, first = keypair()
    store(first)
    private, public = keypair()
    code, answer = proof(private, public)
    assert code == 200 and is_node_token(answer), answer
    assert outcomes(audit) == [('other key', '/tpm/node001', 200)]
    assert stored() == first, 'only an administrator changes a stored key'


@pytest.mark.parametrize('account', [NODE_ACCOUNT, INI_ACCOUNT])
def test_no_key_offered_by_a_node_with_a_stored_key_gets_the_token_and_an_audit_line(cluster, audit, account):
    _, public = keypair()
    store(public)
    for body in ({}, {'tpm_sha256': ''}, {'tpm_pubkey': ''}):
        del audit[:]
        code, answer = post('/tpm/node001', **body, **account)
        assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
        assert outcomes(audit) == [('no proof', '/tpm/node001', 200)], body
        assert audit[0]['username'] == account['username']
    assert stored() == public


def bad_proofs():
    """name -> (private key that signs, public key sent, challenge, changes to the body)"""
    private, public = keypair()
    other, _ = keypair()
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    p384 = ec.generate_private_key(ec.SECP384R1())
    real_token = encode({'node': 'node001', 'scope': 'provision', 'exp': datetime.utcnow() + timedelta(hours=1)},
                        'test', 'HS256')
    return {
        'signed by another key': (other, public, None, {}),
        'expired challenge': (private, public, challenge_for(seconds=-5), {}),
        'challenge for another node': (private, public, challenge_for('node002'), {}),
        'challenge signed with another secret': (
            private, public, encode({'aud': 'tpm-challenge', 'node': 'node001'}, 'not-ours', 'HS256'), {}),
        'a real token as the challenge': (private, public, real_token, {}),
        'an RSA key': (rsa_key, keypair(rsa_key)[1], None, {}),
        'a P-384 key': (p384, keypair(p384)[1], None, {}),
        'a key that is no key': (private, 'bm90IGEga2V5', None, {}),
        'a key that is no base64': (private, 'not base64 !', None, {}),
        'no challenge': (private, public, None, {'tpm_challenge': None}),
        'a signature that is null': (private, public, None, {'tpm_signature': None}),
        'a signature that is no base64': (private, public, None, {'tpm_signature': '***'}),
        'a signature that is a list': (private, public, None, {'tpm_signature': ['a']}),
        'a key that is a number': (private, 7, None, {}),
    }


@pytest.mark.parametrize('name', sorted(bad_proofs()))
@pytest.mark.parametrize('registered', [False, True])
def test_a_failed_proof_still_gets_the_token_is_never_stored_and_is_reported(cluster, audit, name, registered):
    private, public, challenge, changes = bad_proofs()[name]
    before = keypair()[1] if registered else None
    if registered:
        store(before)
    challenge = challenge or challenge_for()
    body = {'tpm_pubkey': public, 'tpm_challenge': challenge, 'tpm_signature': sign(private, challenge), **changes}
    code, answer = post('/tpm/node001', **body, **NODE_ACCOUNT)
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), (name, answer)
    assert outcomes(audit) == [('proof failed', '/tpm/node001', 200)], name
    assert stored() == before, f'{name}: the column changed'


def test_a_key_held_by_another_node_is_not_stored_and_the_audit_names_the_holder(cluster, audit):
    private, public = keypair()
    from utils.database import Database
    cluster('node', name='node002', groupid=Database().get_record(table='group')[0]['id'])
    store(public, 'node002')
    code, answer = proof(private, public)
    assert code == 200 and is_node_token(answer), answer
    assert outcomes(audit) == [('not registered', '/tpm/node001', 200)]
    assert 'node002' in audit[0]['detail']
    assert stored() is None and stored('node002') == public


def test_a_fault_in_the_key_check_is_logged_and_the_node_still_gets_its_token(cluster, monkeypatch):
    """the audit trail failing stands in for any fault: reached by a body that works today"""
    from utils.audit import Audit
    from utils.log import Log
    logged = []
    monkeypatch.setattr(Log.get_logger(), 'error', lambda message, *args, **kwargs: logged.append(str(message)))
    store(keypair()[1])

    def broken(self, **fields):
        raise OSError('audit trail is gone')
    monkeypatch.setattr(Audit, 'record', broken)
    code, answer = post('/tpm/node001', **NODE_ACCOUNT)
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
    assert [line for line in logged if 'node001' in line and 'audit trail is gone' in line], logged


# What stays as it is.

@pytest.mark.parametrize('account', [NODE_ACCOUNT, INI_ACCOUNT])
@pytest.mark.parametrize('body', [{}, {'tpm_sha256': ''}, {'tpm_sha256': 'a' * 64}, {'tpm_pubkey': ''},
                                  {'tpm_challenge': 'x', 'tpm_signature': 'y'}])
def test_without_a_key_in_the_body_the_answer_and_the_node_are_as_before(cluster, audit, node_writes, account, body):
    """guard: an image from before this boots as it did, byte for byte"""
    from utils.database import Database
    if 'tpm_sha256' in body:
        Database().update('node', [{'column': 'tpm_sha256', 'value': body['tpm_sha256']}],
                          [{'column': 'name', 'value': 'node001'}])
    before = Database().get_record(table='node')
    del node_writes[:]
    response = raw_post('/tpm/node001', **body, **account)
    assert response.status_code == 200
    token = json.loads(response.data)['token']
    assert response.data == json.dumps({'token': token}).encode(), 'the body is the token and nothing else'
    assert decode(token, 'test', algorithms=['HS256']).keys() == {'node', 'scope', 'exp'}
    assert Database().get_record(table='node') == before and node_writes == [] and audit == []


def test_a_wrong_password_gets_no_challenge(cluster):
    """guard: the account is checked first, and an unknown node gets nothing either"""
    _, public = keypair()
    code, answer = post('/tpm/node001', tpm_pubkey=public, username='luna-node', password='Wr0ngGuess')
    assert code == 401 and 'challenge' not in answer and 'token' not in answer, answer
    code, answer = post('/tpm/node999', tpm_pubkey=public, **NODE_ACCOUNT)
    assert code == 401 and 'challenge' not in answer and 'token' not in answer, answer


# The challenge is no token.

def test_the_challenge_is_refused_wherever_a_token_is_taken(cluster):
    _, public = keypair()
    code, answer = post('/tpm/node001', tpm_pubkey=public, **NODE_ACCOUNT)
    assert 'challenge' in answer, answer
    challenge = answer['challenge']
    token = post('/tpm/node001', **NODE_ACCOUNT)[1]['token']
    client = routes_app().test_client()
    report = {'monitor': {'status': {'node001': {'state': 'install.booted'}}}}

    def calls(value):
        headers = {'x-access-tokens': value}
        return {
            'user route': client.get('/config/node', headers=headers).status_code,
            'node route': client.get('/boot/install/node001', headers=headers).status_code,
            'post-boot report': client.post('/monitor/node/node001', data=json.dumps(report),
                                            content_type='application/json', headers=headers).status_code,
            'file': client.get('/files/compute.tar.bz2', headers=headers).status_code,
            'file gate': client.get('/filesauth', headers={**headers, 'X-Original-URI': '/files/compute.tar.bz2'}
                                    ).status_code,
            'renewal': raw_post('/token', token=value).status_code,
        }
    with_token = calls(token)
    assert with_token['node route'] == 200 and with_token['file gate'] == 200, f'the probes reach: {with_token}'
    refused = calls(challenge)
    assert not [name for name, code in refused.items() if code < 400], refused
    assert refused['user route'] == refused['node route'] == refused['renewal'] == 401, refused


def test_no_decode_of_a_token_takes_the_challenge_audience():
    """the class: every decode with the signing secret, wherever one is added later"""
    found = {}
    for folder, _, files in os.walk(DAEMON):
        for name in (name for name in files if name.endswith('.py')):
            with open(os.path.join(folder, name), encoding='utf-8') as source:
                for number, line in enumerate(source, 1):
                    if re.search(r'\bdecode\(.*(SECRET_KEY|api_key)', line):
                        found[f'{name}:{number}'] = line.strip()
    assert len(found) >= 6, f'the search finds the decodes: {found}'
    assert not [line for line in found.values() if 'verify_aud' in line or 'verify_signature' in line], found
    takes = [where for where, line in found.items() if 'TPM_CHALLENGE_AUDIENCE' in line or 'tpm-challenge' in line]
    assert len(takes) == 1 and takes[0].startswith('authentication.py:'), f'only the key check takes one: {takes}'


# The stored key stays where it belongs.

def test_a_clone_of_a_registered_node_has_no_key(cluster, monkeypatch):
    import plugins.addons.trixd as addon
    # the node hook tells trixd of the new node: nothing to do with the key, and no network here
    monkeypatch.setattr(addon, 'get_token', lambda renew=False: '')
    private, public = keypair()
    store(public)
    from base.node import Node
    status, message = Node().clone_node('node001', {'config': {'node': {'node001': {'newnodename': 'node002'}}}})
    assert status is True, message
    assert stored() == public, 'the source keeps its key'
    assert not stored('node002'), 'the key is that of the source, the clone registers its own'
    code, answer = proof(private, public, node='node002')
    assert code == 200 and is_node_token(answer, 'node002'), answer
    assert not stored('node002'), 'and the copied machine does not get the same key'


def test_a_node_token_cannot_write_the_key(cluster):
    """guard: the token a node gets here does not set, change or clear what it is checked against"""
    _, public = keypair()
    store(public)
    token = post('/tpm/node001', **NODE_ACCOUNT)[1]['token']
    for value in ('', keypair()[1]):
        body = {'config': {'node': {'node001': {'tpm_pubkey': value}}}}
        response = routes_app().test_client().post('/config/node/node001', data=json.dumps(body),
                                                   content_type='application/json', headers={'x-access-tokens': token})
        assert response.status_code == 403, response.data
    assert stored() == public


# Security on: the key decides.

STRING = 'a' * 64
CLEAR = "luna node change node001 --tpm_pubkey '' clears the stored key"
NO_TPM = 'the node needs a TPM 2.0 and an image that offers and proves its key'


def refusal(reason, fix=CLEAR):
    return {'message': f'Security is on and node001 has not proven its TPM key ({reason}); {fix}'}


def set_node(node='node001', **columns):
    from utils.database import Database
    Database().update('node', [{'column': column, 'value': value} for column, value in columns.items()],
                      [{'column': 'name', 'value': node}])


def set_security(value):
    from utils.database import Database
    Database().update('cluster', [{'column': 'security', 'value': value}], [{'column': 'name', 'value': 'trinity'}])


@pytest.fixture
def secure(cluster):
    set_security(1)
    return cluster


def test_a_stored_key_gets_the_token_with_its_proof_alone(secure, audit, node_writes):
    """no account, and a TPM string that changed after a BIOS update does not refuse it"""
    private, public = keypair()
    set_node(tpm_pubkey=public, tpm_sha256=STRING)
    del node_writes[:]
    challenge = challenge_for()
    code, answer = post('/tpm/node001', tpm_sha256='b' * 64, tpm_pubkey=public, tpm_challenge=challenge,
                        tpm_signature=sign(private, challenge))
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
    assert audit == [] and node_writes == [] and stored() == public


def test_a_stored_key_offered_without_signature_gets_the_challenge(secure):
    _, public = keypair()
    set_node(tpm_pubkey=public, tpm_sha256=STRING)
    code, answer = post('/tpm/node001', tpm_sha256=STRING, tpm_pubkey=public)
    assert code == 200 and set(answer) == {'challenge'}, answer
    assert decode(answer['challenge'], 'test', algorithms=['HS256'], audience='tpm-challenge')['node'] == 'node001'


@pytest.mark.parametrize('case, reason', [
    ('no key', 'no proof'),
    ('another key', 'other key'),
    ('challenge of another node', 'proof failed: ValueError: the challenge is for another node'),
])
def test_a_stored_key_refuses_everything_but_its_proof(secure, audit, case, reason):
    """the matching TPM string and the account no longer count for a node with a key"""
    private, public = keypair()
    set_node(tpm_pubkey=public, tpm_sha256=STRING)
    body = {'tpm_sha256': STRING, **NODE_ACCOUNT}
    if case == 'another key':
        other, offered = keypair()
        challenge = challenge_for()
        body.update(tpm_pubkey=offered, tpm_challenge=challenge, tpm_signature=sign(other, challenge))
    elif case == 'challenge of another node':
        challenge = challenge_for('node002')
        body.update(tpm_pubkey=public, tpm_challenge=challenge, tpm_signature=sign(private, challenge))
    code, answer = post('/tpm/node001', **body)
    assert code == 401, answer
    assert answer == refusal(reason)
    assert outcomes(audit) == [('refused', '/tpm/node001', 401)] and audit[0]['detail'] == answer['message']
    assert stored() == public


@pytest.mark.parametrize('name', sorted(bad_proofs()))
@pytest.mark.parametrize('registered', [False, True])
def test_with_security_on_a_failed_proof_gets_no_token(secure, audit, name, registered):
    """the class: every proof that fails, for a node with a stored key and for one with nothing stored"""
    private, public, challenge, changes = bad_proofs()[name]
    before = keypair()[1] if registered else None
    set_node(tpm_pubkey=before, tpm_sha256='')
    challenge = challenge or challenge_for()
    body = {'tpm_pubkey': public, 'tpm_challenge': challenge, 'tpm_signature': sign(private, challenge), **changes}
    code, answer = post('/tpm/node001', tpm_sha256='', **body, **NODE_ACCOUNT)
    assert code == 401 and set(answer) == {'message'}, (name, answer)
    start = 'Security is on and node001 has not proven its TPM key (proof failed: '
    assert answer['message'].startswith(start) and answer['message'].endswith(CLEAR if registered else NO_TPM), answer
    assert outcomes(audit) == [('refused', '/tpm/node001', 401)], name
    assert stored() == before, f'{name}: the column changed'


def test_a_stored_string_without_a_key_signs_in_as_before_and_is_reported(secure, audit, node_writes):
    set_node(tpm_sha256=STRING)
    del node_writes[:]
    code, answer = post('/tpm/node001', tpm_sha256=STRING)
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
    assert outcomes(audit) == [('TPM string only', '/tpm/node001', 200)]
    assert node_writes == []


def test_a_stored_string_is_checked_as_before(secure, audit):
    """guard: the answers of the string check, to the letter"""
    set_node(tpm_sha256=STRING)
    for body in ({'tpm_sha256': 'b' * 64}, {'tpm_sha256': ''}, {'tpm_sha256': None},
                 {'tpm_sha256': 'b' * 64, 'tpm_pubkey': keypair()[1]}):
        assert post('/tpm/node001', **body, **NODE_ACCOUNT) == (401, {'message': {'message': 'invalid TPM information'}})
    assert post('/tpm/node001', **NODE_ACCOUNT) == (401, {'message': 'no result'})
    assert audit == [] and stored() is None


def test_a_stored_string_with_a_proven_key_registers_the_key(secure, audit):
    private, public = keypair()
    set_node(tpm_sha256=STRING)
    code, answer = post('/tpm/node001', tpm_sha256=STRING, tpm_pubkey=public)
    assert code == 200 and set(answer) == {'challenge'}, answer
    code, answer = post('/tpm/node001', tpm_sha256=STRING, tpm_pubkey=public, tpm_challenge=answer['challenge'],
                        tpm_signature=sign(private, answer['challenge']))
    assert code == 200 and is_node_token(answer), answer
    assert stored() == public
    assert outcomes(audit) == [('registered', '/tpm/node001', 200)]


@pytest.mark.parametrize('case, reported', [('signed by another key', 'proof failed'), ('held', 'not registered')])
def test_a_stored_string_still_gets_the_token_when_the_proof_fails(secure, audit, case, reported):
    private, public = keypair()
    signer = private
    set_node(tpm_sha256=STRING)
    if case == 'held':
        from utils.database import Database
        secure('node', name='node002', groupid=Database().get_record(table='group')[0]['id'], tpm_pubkey=public)
    else:
        signer = keypair()[0]
    challenge = challenge_for()
    code, answer = post('/tpm/node001', tpm_sha256=STRING, tpm_pubkey=public, tpm_challenge=challenge,
                        tpm_signature=sign(signer, challenge))
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
    assert outcomes(audit) == [(reported, '/tpm/node001', 200), ('TPM string only', '/tpm/node001', 200)]
    assert stored() is None


@pytest.mark.parametrize('string', [None, ''])
@pytest.mark.parametrize('account', [NODE_ACCOUNT, INI_ACCOUNT])
def test_nothing_stored_takes_the_account_and_a_proof_and_registers_the_key(secure, audit, string, account):
    private, public = keypair()
    set_node(tpm_sha256=string)
    code, answer = post('/tpm/node001', tpm_sha256='', tpm_pubkey=public, **account)
    assert code == 200 and set(answer) == {'challenge'}, answer
    assert stored() is None
    code, answer = proof(private, public, challenge=answer['challenge'], account={'tpm_sha256': '', **account})
    assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
    assert stored() == public
    assert outcomes(audit) == [('registered', '/tpm/node001', 200)]


@pytest.mark.parametrize('string', [None, ''])
def test_nothing_stored_and_a_proof_without_the_account_is_refused(secure, string):
    private, public = keypair()
    set_node(tpm_sha256=string)
    code, answer = proof(private, public, account={'tpm_sha256': '', 'username': 'luna-node', 'password': 'Wr0ngGuess'})
    assert code == 401, answer
    assert answer == {'message': 'The node account luna-node is disabled or its password is incorrect'}
    assert post('/tpm/node001', tpm_sha256='', tpm_pubkey=public, username='luna-node', password='Wr0ngGuess')[0] == 401
    assert stored() is None


@pytest.mark.parametrize('string', [None, ''])
def test_nothing_stored_and_a_key_of_another_node_is_refused(secure, audit, string):
    from utils.database import Database
    private, public = keypair()
    set_node(tpm_sha256=string)
    secure('node', name='node002', groupid=Database().get_record(table='group')[0]['id'], tpm_pubkey=public)
    code, answer = proof(private, public, account={'tpm_sha256': '', **NODE_ACCOUNT})
    assert code == 401, answer
    assert answer == refusal('not registered: the key is held by node002',
                             "luna node change <node> --tpm_pubkey '' clears the key of the node that holds it")
    assert outcomes(audit) == [('refused', '/tpm/node001', 401)] and audit[0]['detail'] == answer['message']
    assert stored() is None and stored('node002') == public


@pytest.mark.parametrize('string', [None, ''])
@pytest.mark.parametrize('body', [{}, {'tpm_sha256': ''}, {'tpm_sha256': STRING}, {'tpm_pubkey': ''}])
def test_nothing_stored_and_no_key_offered_is_refused(secure, audit, string, body):
    """a node without a TPM, or with an image from before the proof: also an empty string that equals the stored one"""
    set_node(tpm_sha256=string)
    code, answer = post('/tpm/node001', **body, **NODE_ACCOUNT)
    assert code == 401, answer
    assert answer == refusal('no proof', NO_TPM)
    assert outcomes(audit) == [('refused', '/tpm/node001', 401)] and audit[0]['detail'] == answer['message']
    assert audit[0]['username'] == 'luna-node'


@pytest.mark.parametrize('string, sent', [('', ''), (STRING, STRING)])
def test_with_security_on_a_fault_in_the_key_check_refuses_and_is_logged(secure, monkeypatch, string, sent):
    """storing the key failing stands in for any fault"""
    from utils.database import Database
    from utils.log import Log
    logged = []
    monkeypatch.setattr(Log.get_logger(), 'error', lambda message, *args, **kwargs: logged.append(str(message)))
    private, public = keypair()
    set_node(tpm_sha256=string)

    def broken(self, table=None, row=None, where=None):
        raise OSError('the database is gone')
    monkeypatch.setattr(Database, 'update', broken)
    code, answer = proof(private, public, account={'tpm_sha256': sent, **NODE_ACCOUNT})
    assert code == 401, answer
    assert answer == {'message': 'The TPM key check for node001 failed: see the log of the controller'}
    assert [line for line in logged if 'node001' in line and 'the database is gone' in line], logged


def test_with_security_on_an_unknown_node_gets_nothing(secure):
    """guard"""
    private, public = keypair()
    for body in ({'tpm_sha256': STRING}, {'tpm_pubkey': public}):
        assert post('/tpm/node999', **body, **NODE_ACCOUNT) == (401, {'message': {'message': 'invalid node'}})


@pytest.mark.parametrize('columns', [{'tpm_pubkey': 'stored'}, {'tpm_sha256': STRING}, {'tpm_sha256': ''}, {}])
def test_with_security_off_none_of_these_nodes_is_refused(cluster, columns):
    """guard: what security on refuses or challenges gets its token with security off"""
    set_node(**{column: keypair()[1] if value == 'stored' else value for column, value in columns.items()})
    for body in ({}, {'tpm_sha256': ''}, {'tpm_sha256': 'b' * 64}):
        code, answer = post('/tpm/node001', **body, **NODE_ACCOUNT)
        assert code == 200 and is_node_token(answer), (columns, body, answer)


# Switching security on says which nodes it refuses.

@pytest.fixture
def cluster_change(cluster, monkeypatch):
    """as cluster: a change of it queues service work, which needs no service here"""
    from unittest.mock import MagicMock
    monkeypatch.setattr('base.cluster.Service', MagicMock())
    return cluster


def change_cluster(**fields):
    return routes_app().test_client().post('/config/cluster', data=json.dumps({'config': {'cluster': fields}}),
                                           content_type='application/json', headers={'x-access-tokens': admin_token()})


def four_nodes(insert):
    """node001 with nothing stored, and one each with an empty string, a string and a key"""
    from utils.database import Database
    group = Database().get_record(table='group')[0]['id']
    insert('node', name='node002', groupid=group, tpm_sha256='')
    insert('node', name='node003', groupid=group, tpm_sha256=STRING)
    insert('node', name='node004', groupid=group, tpm_pubkey=keypair()[1])


def security():
    from utils.database import Database
    return Database().get_record(table='cluster')[0]['security']


def test_switching_security_on_counts_the_nodes_it_refuses(cluster_change):
    four_nodes(cluster_change)
    response = change_cluster(security='y')
    assert response.status_code == 201, response.data
    assert json.loads(response.data) == {'message': (
        'Cluster updated; warning: 2 of 4 nodes have no TPM key stored and will be refused unless they prove one'
        ' when they sign in; warning: 1 of 4 nodes sign in on their stored TPM string only')}
    assert security() == 1, 'and the change goes ahead'


def test_switching_security_on_names_the_nodes_on_a_string_alone(cluster_change):
    set_node(tpm_sha256=STRING)
    response = change_cluster(security='1')
    assert response.status_code == 201, response.data
    assert json.loads(response.data) == {
        'message': 'Cluster updated; warning: 1 of 1 nodes sign in on their stored TPM string only'}


def test_no_sentence_when_no_node_is_refused_or_security_does_not_go_on(cluster_change):
    """guard: a plain update answers as before"""
    four_nodes(cluster_change)
    assert change_cluster(security='y').status_code == 201, 'the sentence is there to leave out'
    assert (change_cluster(security='y').status_code, security()) == (204, 1), 'on to on'
    assert (change_cluster(debug='y').status_code, security()) == (204, 1), 'another field, with security on'
    assert (change_cluster(security='n').status_code, security()) == (204, 0), 'on to off'
    for node in ('node001', 'node002', 'node003'):
        set_node(node, tpm_pubkey=keypair()[1])
    assert (change_cluster(security='y').status_code, security()) == (204, 1), 'off to on, every node has a key'


# A refused node says so, and why, as its status.

def report(node='node001', **fields):
    """A state as a node or the boot route reports it."""
    from base.monitor import Monitor
    status, message = Monitor().update_nodestatus(node, {'monitor': {'status': {node: fields}}})
    assert status is True, message


def monitored():
    from utils.database import Database
    return [(row['state'], row['status']) for row in Database().get_record(table='monitor', where="tableref='node'")]


def shown(node='node001'):
    """The status of the node as the show and as the list answer it."""
    client, headers = routes_app().test_client(), {'x-access-tokens': admin_token()}
    answers = [client.get(path, headers=headers) for path in (f'/config/node/{node}', '/config/node')]
    assert [answer.status_code for answer in answers] == [200, 200], answers
    return [json.loads(answer.data)['config']['node'][node]['status'] for answer in answers]


@pytest.fixture
def status_writes(monkeypatch):
    """Count the status writes, without stopping them."""
    from base.monitor import Monitor
    real, calls = Monitor.update_nodestatus, []

    def counting(self, node=None, request_data=None):
        calls.append(request_data['monitor']['status'][node])
        return real(self, node, request_data)
    monkeypatch.setattr(Monitor, 'update_nodestatus', counting)
    return calls


def refuse(case, monkeypatch=None):
    """One refused sign-in of node001 along each way node_token refuses, and the reason it is to show."""
    private, public = keypair()
    challenge = challenge_for()
    signed = {'tpm_pubkey': public, 'tpm_challenge': challenge, 'tpm_signature': sign(private, challenge)}
    body, reason = NODE_ACCOUNT, f'TPM key not proven ({case})'
    if case in ('string missing', 'string different'):
        set_node(tpm_sha256=STRING)
        body = {**NODE_ACCOUNT, **({'tpm_sha256': 'b' * 64} if case == 'string different' else {})}
        reason = 'TPM value missing or different'
    elif case == 'account':
        body, reason = {'username': 'luna-node', 'password': 'Wr0ngGuess'}, 'account or password not accepted'
    elif case == 'other key':
        set_node(tpm_pubkey=keypair()[1])
        body = signed
    elif case == 'proof failed':
        body = {**signed, 'tpm_challenge': challenge_for('node002'), **NODE_ACCOUNT}
    elif case == 'not registered':
        set_node('node002', tpm_pubkey=public)
        body = {**signed, **NODE_ACCOUNT}
    elif case == 'check fault':
        from utils.database import Database
        real = Database.update

        def broken(self, table=None, row=None, where=None):
            if table == 'node':
                raise OSError('the database is gone')
            return real(self, table, row, where)
        monkeypatch.setattr(Database, 'update', broken)
        body, reason = {**signed, **NODE_ACCOUNT}, 'TPM key check failed, see the controller log'
    code, answer = post('/tpm/node001', **body)
    assert code == 401 and 'token' not in answer, (case, answer)
    return reason


REFUSALS = ['string missing', 'string different', 'account', 'no proof', 'other key', 'proof failed',
            'not registered', 'check fault']


@pytest.fixture
def two_nodes(secure):
    """security on, and beside node001 a node002 that has not booted"""
    from utils.database import Database
    secure('node', name='node002', groupid=Database().get_record(table='group')[0]['id'])
    return secure


@pytest.fixture
def at_sign_in(two_nodes):
    """node001 as the boot route leaves it"""
    report(state='install.discovered')
    return two_nodes


@pytest.mark.parametrize('case', REFUSALS)
def test_a_refused_node_shows_it_and_why_until_it_is_accepted(at_sign_in, status_writes, monkeypatch, case):
    from utils.monitor import Monitor
    del status_writes[:]
    reason = refuse(case, monkeypatch)
    assert monitored() == [('install.refused', reason)]
    assert shown() == [f'Luna installer: refused: {reason}', 'Luna installer: refused']
    client = routes_app().test_client()
    assert json.loads(client.get('/monitor/node/node001').data) == {
        'monitor': {'status': {'node001': {'status': 500, 'state': 'install.refused'}}}}
    listed = json.loads(client.get('/monitor/node').data)['monitor']['status']['node']['node001']
    assert (listed['state'], listed['status']) == ('node001 install.refused', '500')
    # readers find a step by its name in the shown text: a reason holds none, and no quote the insert would change
    steps = {word for states in Monitor().node_state.values() for state in states for word in state.split('.')[1:]}
    assert not [word for word in steps if word in reason] and "'" not in reason, reason
    refuse(case, monkeypatch)
    assert len(status_writes) == 1, 'a node that retries writes nothing'
    report(state='install.rendered')
    assert monitored() == [('install.rendered', None)]
    assert shown() == ['Luna installer: rendered'] * 2


def test_another_reason_is_written_once(at_sign_in, status_writes):
    refuse('no proof')
    del status_writes[:]
    for _ in range(2):
        reason = refuse('account')
    assert monitored() == [('install.refused', reason)] and len(status_writes) == 1, status_writes
    assert shown() == [f'Luna installer: refused: {reason}', 'Luna installer: refused']


@pytest.mark.parametrize('before', [{'state': 'install.booted'}, {'state': 'install.refused'}, {},
                                    {'state': 'install.refused', 'status': CODE},
                                    {'state': 'Node configuration for switch is invalid', 'status': '501'}])
@pytest.mark.parametrize('case', REFUSALS)
def test_only_a_node_at_sign_in_is_touched(two_nodes, status_writes, monkeypatch, before, case):
    """guard: anybody can be refused in the name of a running node, or of one lpart refused"""
    if before:
        report(**before)
    rows, texts = monitored(), shown()
    del status_writes[:]
    refuse(case, monkeypatch)
    assert status_writes == [] and monitored() == rows and shown() == texts
    assert 'TPM' not in str(texts) and 'account' not in str(texts), texts


def test_the_code_lpart_refused_with_shows_and_outlives_the_second_report(cluster):
    """The installer reports the refusal twice: the template with lpart's code, the boot module without."""
    client, headers = routes_app().test_client(), {'x-access-tokens': admin_token()}
    for body in (REFUSED_WITH_CODE, REFUSED):
        assert client.post('/monitor/node/node001', data=body, headers=headers).status_code == 204
        for path in ('/monitor/node/node001', '/monitor/node'):
            assert CODE not in client.get(path).data.decode(), 'the readers of the state see no reason'
        assert shown() == [f'Luna installer: refused: {CODE}', 'Luna installer: refused'], body
    report(state='install.discovered')
    report(state='install.refused')
    assert monitored() == [('install.refused', None)], 'the reason of an earlier boot is not kept'


def test_an_outcome_without_a_text_still_answers_401(at_sign_in, monkeypatch):
    """guard: showing the status never changes the answer to the node"""
    from base.authentication import Authentication
    monkeypatch.setattr(Authentication, 'tpm_proof', lambda *args: (None, 'new outcome', None))
    code, answer = post('/tpm/node001', **NODE_ACCOUNT)
    assert code == 401 and 'token' not in answer, answer
    assert monitored() == [('install.refused', 'new outcome')]


def test_only_a_refusal_shows_its_status_column(cluster):
    """guard: lpart of an older image refuses without a reason, and the column of any other state is not shown"""
    from utils.monitor import Monitor
    report(state='install.refused')
    assert shown() == ['Luna installer: refused'] * 2
    for state in {state for states in Monitor().node_state.values() for state in states} - {'install.refused'}:
        report(state=state, status='some text')
        assert shown() == [Monitor().installer_state(state)[0]] * 2, state
    report(state='install.refused', status='why')
    assert shown() == ['Luna installer: refused: why', 'Luna installer: refused'], 'the list stays narrow'


def test_with_security_off_or_for_an_unknown_node_no_status_is_written(cluster, status_writes):
    """guard"""
    report(state='install.discovered')
    del status_writes[:]
    assert post('/tpm/node001', username='luna-node', password='Wr0ngGuess')[0] == 401
    set_security(1)
    assert post('/tpm/node999', **NODE_ACCOUNT)[0] == 401
    assert status_writes == [] and monitored() == [('install.discovered', None)]
    assert shown() == ['Luna installer: discovered'] * 2
