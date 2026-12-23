#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>

"""
The kickstart route serves only nodes that install with kickstart.

Anaconda cannot present a token, so the route has none, and its answer holds the
password of the node's BMC. For any other node it must not answer at all.
"""

import os

import pytest

DAEMON = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'daemon'
)
PASSWORD = 'bmc-pass-1'


@pytest.fixture
def fetch(sqlite_db, constant, monkeypatch):
    """Seed node001 on an image and return what an anonymous caller gets for it."""
    monkeypatch.setitem(constant['TEMPLATES'], 'TEMPLATE_FILES', os.path.join(DAEMON, 'templates'))
    monkeypatch.setitem(constant['PLUGINS'], 'PLUGINS_DIRECTORY', os.path.join(DAEMON, 'plugins'))
    from flask import Flask
    from routes.boot import boot_blueprint
    from utils.database import Database
    from utils.helper import Helper

    def insert(table, row):
        return Database().insert(table, Helper().make_rows(row))

    def get(imagefile, tagfile=None):
        insert('cluster', {'name': 'cluster', 'provision_method': 'http',
                           'provision_fallback': 'http', 'security': 0})
        network = insert('network', {'name': 'cluster', 'network': '10.141.0.0', 'subnet': '16'})
        controller = insert('controller', {'hostname': 'controller', 'serverport': 7050, 'beacon': 1})
        insert('ipaddress', {'tableref': 'controller', 'tablerefid': controller,
                             'ipaddress': '10.141.255.254', 'networkid': network})
        image = insert('osimage', {'name': 'img', 'imagefile': imagefile, 'path': '/img'})
        tag = insert('osimagetag', {'name': 't1', 'osimageid': image, 'imagefile': tagfile}) if tagfile else None
        bmc = insert('bmcsetup', {'name': 'bmc', 'userid': 2, 'username': 'admin', 'password': PASSWORD})
        group = insert('group', {'name': 'compute', 'osimageid': image, 'osimagetagid': tag,
                                 'setupbmc': 1, 'bmcsetupid': bmc})
        node = insert('node', {'name': 'node001', 'groupid': group})
        nic = insert('nodeinterface', {'nodeid': node, 'interface': 'BOOTIF', 'macaddress': '52:54:00:00:00:01'})
        insert('ipaddress', {'tableref': 'nodeinterface', 'tablerefid': nic,
                             'ipaddress': '10.141.0.1', 'networkid': network})
        app = Flask(__name__)
        app.register_blueprint(boot_blueprint)
        return app.test_client().get('/kickstart/install/node001')
    return get


@pytest.mark.parametrize('imagefile, tagfile', [('img-1.tar.bz2', None), ('kickstart', 'img-2.tar.bz2')])
def test_a_node_without_a_kickstart_image_gets_nothing(fetch, imagefile, tagfile):
    response = fetch(imagefile, tagfile)
    assert PASSWORD not in response.get_data(as_text=True)
    assert response.status_code == 404


@pytest.mark.parametrize('imagefile, tagfile', [('kickstart', None), ('img-1.tar.bz2', 'kickstart')])
def test_a_node_with_a_kickstart_image_still_gets_its_file(fetch, imagefile, tagfile):
    response = fetch(imagefile, tagfile)
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_data(as_text=True)
    assert f'export PASSWORD={PASSWORD}' in body
    assert '%packages' in body
