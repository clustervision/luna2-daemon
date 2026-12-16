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
