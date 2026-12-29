#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
The TPM key of a node on /tpm, with security off: a node that offers a key is challenged,
a proven key is stored at first use, and after that a sign-in without proof or with another
key is reported in the audit trail. Nothing here refuses a node that gets a token without
it. A P-256 key made here stands in for the TPM.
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
from test_tpm_node_account import ADMIN_PASSWORD, NODE_PASSWORD, DAEMON, audit, bare, cluster  # noqa: F401 - fixtures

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


def test_with_security_on_a_key_in_the_body_changes_nothing(cluster, audit):
    """guard: that branch compares the stored PCR value and does no more"""
    from utils.database import Database
    private, public = keypair()
    Database().update('cluster', [{'column': 'security', 'value': 1}], [{'column': 'name', 'value': 'trinity'}])
    Database().update('node', [{'column': 'tpm_sha256', 'value': 'a' * 64}], [{'column': 'name', 'value': 'node001'}])
    for body in ({'tpm_pubkey': public}, {'tpm_pubkey': public, 'tpm_challenge': challenge_for(),
                                          'tpm_signature': sign(private, challenge_for())}):
        code, answer = post('/tpm/node001', tpm_sha256='a' * 64, **body)
        assert code == 200 and set(answer) == {'token'} and is_node_token(answer), answer
        code, answer = post('/tpm/node001', tpm_sha256='b' * 64, **body)
        assert code == 401 and 'token' not in answer and 'challenge' not in answer, answer
    assert stored() is None and audit == []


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
