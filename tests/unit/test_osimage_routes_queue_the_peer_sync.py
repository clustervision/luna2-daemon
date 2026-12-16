#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-2193: every osimage route that packs on the master queues the peer sync. A route
that packs without it leaves the peer naming files it does not have, and a node booting
from the peer gets the previous image. The pack route had the call, the kernel route did
not; this pins all of them against the same rule.
"""

import json

import pytest
from jwt import encode

from cases.route_requirements_cases import app as routes_app

PACKING_ROUTES = [
    ('get', '/config/osimage/img/_pack', 'pack', None),
    ('get', '/config/osimage/img/_updatecerts', 'update_certs', None),
    ('post', '/config/osimage/img/kernel', 'change_kernel',
     {'config': {'osimage': {'img': {'kernelversion': '1.0'}}}}),
]


@pytest.fixture
def master(monkeypatch):
    """HA enabled, this controller the master; the pack itself is stubbed as queued."""
    import routes.config_osimage as route
    monkeypatch.setattr(route.HA, 'get_hastate', lambda self: True)
    monkeypatch.setattr(route.HA, 'get_role', lambda self: True)
    synced = []
    monkeypatch.setattr(route.Journal, 'queue_source_sync',
                        lambda self, name, request_id=None: synced.append((name, request_id)))
    return synced


@pytest.mark.parametrize('method, path, base_method, body', PACKING_ROUTES)
def test_a_pack_on_the_master_queues_the_peer_sync(sqlite_db, master, monkeypatch, method, path, base_method, body):
    from common.constant import CONSTANT
    import routes.config_osimage as route
    monkeypatch.setattr(route.OSImage, base_method,
                        lambda self, *args, **kwargs: (True, 'osimage pack for img queued', 'rid-1'))
    client = routes_app().test_client()
    token = encode({'id': 0}, CONSTANT['API']['SECRET_KEY'], 'HS256')
    kwargs = {'headers': {'x-access-tokens': token}}
    if body is not None:
        kwargs.update(data=json.dumps(body), content_type='application/json')
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 200, response.data
    assert master == [('img', 'rid-1')], f'{path} packed on the master without queueing the peer sync'


class NoMother():
    """Stands in for the pool that wakes the mother: the grab stays queued."""

    def __init__(self, max_workers=None):
        pass

    def submit(self, *args, **kwargs):
        pass

    def shutdown(self, wait=True):
        pass


@pytest.fixture
def grab(sqlite_db, monkeypatch):
    """node001 configured for img on the master of a pair; posts a grab of it into img2."""
    import base.osimage
    from common.constant import CONSTANT
    from utils.database import Database
    from utils.ha import HA
    from utils.helper import Helper
    monkeypatch.setattr(HA, 'get_hastate', lambda self: True)
    monkeypatch.setattr(HA, 'get_role', lambda self: True)
    monkeypatch.setattr(HA, 'get_me', lambda self: 'controller1')
    monkeypatch.setattr(base.osimage, 'ProcessPoolExecutor', NoMother)
    monkeypatch.setattr(base.osimage, 'sleep', lambda seconds: None)
    osimageid = Database().insert('osimage', Helper().make_rows({'name': 'img'}))
    Database().insert('osimage', Helper().make_rows({'name': 'img2'}))
    Database().insert('node', Helper().make_rows({'name': 'node001', 'osimageid': osimageid}))
    client = routes_app().test_client()
    token = encode({'id': 0}, CONSTANT['API']['SECRET_KEY'], 'HS256')

    def post(**options):
        body = {'config': {'node': {'node001': {'osimage': 'img2', **options}}}}
        response = client.post('/config/node/node001/_osgrab', data=json.dumps(body),
                               content_type='application/json', headers={'x-access-tokens': token})
        assert response.status_code == 200, response.data
        return response.get_json()['request_id']
    return post


def queued(task):
    from utils.database import Database
    return [(row['param'], row['status'], row['request_id'])
            for row in Database().get_record(table='queue', where=f"task='{task}'") or []]


def test_a_packing_grab_syncs_the_image_it_packed(master, grab):
    """The peer is told to fetch the image named with -o, not the one the node is configured for."""
    request_id = grab(nodry=True)
    assert master == [('img2', request_id)], 'the grab packed img2 on the master without queueing its peer sync'


def test_a_packing_grab_parks_the_peer_sync(grab):
    """The real helper leaves one parked sync row for the packed image, under the grab's request id."""
    request_id = grab(nodry=True)
    assert queued('sync_osimage_with_master') == [('img2:controller1', 'parked', request_id)]


def test_a_dry_run_grab_parks_no_peer_sync(grab):
    """A dry run packs nothing, so the peer has nothing to fetch."""
    request_id = grab()
    assert queued('grab_osimage') == [('node001:img2:False', 'queued', request_id)]
    assert queued('sync_osimage_with_master') == []


@pytest.fixture
def pair(sqlite_db, monkeypatch):
    """img on one controller of a pair in sync, the mother never woken; returns a switch for which one we are."""
    import base.osimage
    from utils.database import Database
    from utils.ha import HA
    from utils.helper import Helper
    monkeypatch.setattr(HA, 'get_hastate', lambda self: True)
    monkeypatch.setattr(HA, 'get_insync', lambda self: True)
    monkeypatch.setattr(base.osimage, 'ProcessPoolExecutor', NoMother)
    monkeypatch.setattr(base.osimage, 'sleep', lambda seconds: None)
    Database().insert('osimage', Helper().make_rows({'name': 'img'}))

    def am(hostname, master):
        monkeypatch.setattr(HA, 'get_role', lambda self: master)
        monkeypatch.setattr(HA, 'get_me', lambda self: hostname)
    return am


def post_clone(**options):
    """Clones img into img2 through the route; answers the request id."""
    from common.constant import CONSTANT
    token = encode({'id': 0}, CONSTANT['API']['SECRET_KEY'], 'HS256')
    body = {'config': {'osimage': {'img': {'newosimage': 'img2', **options}}}}
    client = routes_app().test_client()
    response = client.post('/config/osimage/img/_clone', data=json.dumps(body),
                           content_type='application/json', headers={'x-access-tokens': token})
    assert response.status_code == 200, response.data
    return response.get_json()['request_id']


def replay_clone(sendfor, create_only, **options):
    """Hands the journal a clone of img into img2 as the other controller sends it, and replays it."""
    from base64 import b64encode
    from utils.database import Database
    from utils.helper import Helper
    from utils.journal import Journal
    body = {'config': {'osimage': {'img': {'newosimage': 'img2', **options}}}}
    Database().insert('journal', Helper().make_rows({
        'function': 'OSImage.clone_osimage', 'object': 'img', 'param': create_only,
        'payload': b64encode(json.dumps(body).encode()).decode('ascii'),
        'masteronly': Helper().bool_to_string(not create_only),
        'remoteonly': Helper().bool_to_string(create_only),
        'sendfor': sendfor, 'sendby': 'other', 'created': 'NOW', 'tries': '0'}))
    Journal().handle_requests()
    assert not Database().get_record(table='journal'), 'the clone was not replayed'
    assert Database().get_record(table='osimage', where="name='img2'"), 'the replay did not create img2'


def another_clone_is_packing():
    from utils.database import Database
    from utils.helper import Helper
    Database().insert('queue', Helper().make_rows({
        'subsystem': 'osimage', 'task': 'clone_n_pack_osimage', 'param': 'img:None:img3',
        'status': 'in progress', 'request_id': 'rid-other', 'noeof': 0, 'created': 'NOW'}))


def test_a_bare_clone_parks_no_peer_sync(pair):
    """TRIX-2205: a bare clone packs nothing, so the peer has no image file to fetch and unpack."""
    pair('controller1', True)
    request_id = post_clone(bare=True)
    assert queued('clone_osimage') == [('img:None:img2', 'queued', request_id)]
    assert queued('sync_osimage_with_master') == []


def test_a_packing_clone_parks_the_peer_sync(pair):
    """The clone that packs leaves one parked sync row for the new image, under its request id."""
    pair('controller1', True)
    request_id = post_clone()
    assert queued('clone_n_pack_osimage') == [('img:None:img2', 'queued', request_id)]
    assert queued('sync_osimage_with_master') == [('img2:controller1', 'parked', request_id)]


@pytest.mark.parametrize('others', [False, True], ids=['empty queue', 'another clone packing'])
def test_a_replayed_create_only_clone_parks_no_peer_sync(pair, others):
    """The standby only creates the record; a clone another request packs must not stand in for it."""
    pair('controller2', False)
    if others:
        another_clone_is_packing()
    replay_clone('controller2', True)
    assert queued('sync_osimage_with_master') == []


@pytest.mark.parametrize('others', [False, True], ids=['empty queue', 'another clone packing'])
def test_a_replayed_nocopy_clone_parks_no_peer_sync(pair, others):
    """A nocopy clone sent through the standby copies and packs nothing on the master."""
    pair('controller1', True)
    if others:
        another_clone_is_packing()
    replay_clone('controller1', False, nocopy=True)
    assert queued('sync_osimage_with_master') == []


def test_a_grab_without_a_request_id_parks_no_peer_sync(pair):
    """Without a request id nothing says which grab is meant; another node's packing grab must not answer."""
    from utils.database import Database
    from utils.helper import Helper
    from utils.journal import Journal
    pair('controller1', True)
    Database().insert('queue', Helper().make_rows({
        'subsystem': 'osimage', 'task': 'grab_n_pack_n_build_osimage', 'param': 'node002:img3:True',
        'status': 'in progress', 'request_id': 'rid-other', 'noeof': 0, 'created': 'NOW'}))
    Journal().queue_source_sync_by_node_name('node001')
    assert queued('grab_n_pack_n_build_osimage') == [('node002:img3:True', 'in progress', 'rid-other')]
    assert queued('sync_osimage_with_master') == []
