#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-2529: which interface writes ask for DHCP and DNS to be rendered again.

DHCP renders a host from its macaddress and its address, DNS from its address, and neither
is rendered until something puts the task on the queue. One table holds every path that
writes an interface and the tasks that path leaves behind. On the node interface route a
write that changes neither the addressing nor a macaddress queues nothing, so a
link-settings sweep restarts nothing.

The table is closed against the journal: every Interface, Node and Group function a route
or the boot path replicates is either a row here or named as writing no node interface.
"""

import os
import re

import pytest

DAEMON = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'daemon'))

ALL = {('restart', 'dhcp'), ('restart', 'dhcp6'), ('reload', 'dns')}
DNS = {('reload', 'dns')}
NOTHING = set()


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A one-node group on the cluster network, with the background work run inline."""
    import common.constant as constant
    import base.group
    import base.interface
    from utils import database
    from utils.database import Database
    from utils.dbstructure import DBStructure
    from utils.helper import Helper
    from utils.service import Service

    class Plugin:
        """Stands in for any plugin: every method succeeds and does nothing."""

        def __call__(self):
            return self

        def __getattr__(self, method):
            return lambda *args, **facts: (True, 'done')

    class Inline:
        """Runs the push to the group's nodes before the route returns."""

        def __init__(self, max_workers=None):
            pass

        def submit(self, function, *args):
            function(*args)

        def shutdown(self, wait=True):
            pass

    original = constant.CONSTANT['DATABASE']['DATABASE']
    constant.CONSTANT['DATABASE']['DATABASE'] = str(tmp_path / 'unit.db')
    database.local_thread.connection = None
    for table in DBStructure().tables:
        Database().create(table, DBStructure().get_database_table_structure(table))
    Database().insert('cluster', Helper().make_rows({'name': 'cluster'}))
    Database().insert('osimage', Helper().make_rows({'name': 'theosimage'}))
    clusterid = Database().insert('network', Helper().make_rows(
        {'name': 'cluster', 'network': '10.141.0.0', 'subnet': '16', 'type': 'ethernet',
         'zone': 'internal', 'dhcp': 1, 'dhcp_range_begin': '10.141.200.1',
         'dhcp_range_end': '10.141.200.9'}))
    Database().insert('network', Helper().make_rows(
        {'name': 'ibnet', 'network': '10.149.0.0', 'subnet': '16', 'type': 'infiniband',
         'zone': 'ib'}))
    groupid = Database().insert('group', Helper().make_rows({'name': 'compute', 'osimageid': 1}))
    Database().insert('groupinterface', Helper().make_rows(
        {'groupid': groupid, 'interface': 'BOOTIF', 'networkid': clusterid}))
    Database().insert('node', Helper().make_rows({'name': 'node001', 'groupid': groupid}))
    Database().insert('switch', Helper().make_rows({'name': 'switch01'}))
    monkeypatch.setattr(Helper, 'plugin_load', lambda self, *args, **kwargs: Plugin())
    # a free address is found by pinging; which one is chosen is not what is under test
    monkeypatch.setattr(Helper, 'get_available_ip',
                        lambda self, network, *args, **kwargs: network[:-1] + '77')
    monkeypatch.setattr(base.interface, 'ThreadPoolExecutor', Inline)
    monkeypatch.setattr(base.group, 'ThreadPoolExecutor', Inline)
    # the task stays on the queue to be read; the worker that would serve it never starts
    monkeypatch.setattr(Service, 'service_mother', lambda *args, **kwargs: None)
    monkeypatch.setitem(constant.CONSTANT['SERVICES'], 'DHCP', 'dhcpd')
    monkeypatch.setitem(constant.CONSTANT['SERVICES'], 'DNS', 'named')
    status, message = post([{'interface': 'BOOTIF', 'macaddress': 'aa:bb:cc:dd:ee:01',
                             'ipaddress': '10.141.0.9', 'network': 'cluster'}])
    assert status is True, message
    yield Database()
    constant.CONSTANT['DATABASE']['DATABASE'] = original
    database.local_thread.connection = None


def interface_api():
    from base.interface import Interface
    return Interface()


def node_api():
    from base.node import Node
    return Node()


def post(interfaces, name='node001'):
    """One POST to the node interface route, in the shape the body arrives in."""
    return interface_api().change_node_interface_by_name(
        name=name, request_data={'config': {'node': {name: {'interfaces': interfaces}}}})


def replay(interfaces):
    """The boot path's journal entry as the other controller runs it: by id, no wrapper."""
    from utils.database import Database
    nodeid = Database().get_record(table='node', where="name = 'node001'")[0]['id']
    return interface_api().change_node_interface(nodeid, interfaces)


def node_update(body, name='node001'):
    return node_api().update_node(name=name, request_data={'config': {'node': {name: body}}})


def node_clone(db):
    return node_api().clone_node(name='node001', request_data={'config': {'node': {'node001': {
        'newnodename': 'node002'}}}})


def group_post(interfaces):
    return interface_api().change_group_interface(
        name='compute', request_data={'config': {'group': {'compute': {'interfaces': interfaces}}}})


def group_update(body):
    from base.group import Group
    return Group().update_group(name='compute',
                                request_data={'config': {'group': {'compute': body}}})


def switch_post(interfaces):
    return interface_api().change_switch_interface(
        name='switch01', request_data={'config': {'switch': {'switch01': {'interfaces': interfaces}}}})


def switch_delete(db):
    """A switch keeps its management interface, so the one removed is a second one."""
    status, message = switch_post([{'interface': 'mgmt0', 'ipaddress': '10.141.1.1',
                                    'network': 'cluster', 'macaddress': 'aa:bb:cc:dd:ee:10'},
                                   {'interface': 'mgmt1', 'ipaddress': '10.141.1.2',
                                    'network': 'cluster', 'macaddress': 'aa:bb:cc:dd:ee:11'}])
    assert status is True, message
    db.clear('queue')
    return interface_api().delete_switch_interface('switch01', 'mgmt1')


def held(db, interface, node='node001'):
    """What a node holds on one interface, or nothing when it does not have it."""
    rows = db.get_record_join(
        ['nodeinterface.macaddress', 'nodeinterface.mtu', 'ipaddress.ipaddress',
         'ipaddress.dhcp', 'network.name as network'],
        ['nodeinterface.nodeid=node.id', 'ipaddress.tablerefid=nodeinterface.id',
         'network.id=ipaddress.networkid'],
        [f"node.name='{node}'", "ipaddress.tableref='nodeinterface'",
         f"nodeinterface.interface='{interface}'"])
    return rows[0] if rows else {}


def switch_held(db, interface):
    return db.get_record(table='switchinterface', where=f"interface='{interface}'")


def queued(db):
    """The DHCP and DNS tasks waiting, whoever asked and through whichever subsystem."""
    rows = db.get_record(table='queue') or []
    return {(row['task'], row['param']) for row in rows if row['param'] in ('dhcp', 'dhcp6', 'dns')}


# (journal function, what the request is, the call, what proves it landed, what it queues)
CASES = [
    ('Interface.change_node_interface_by_name', 'a new interface with an address',
     lambda db: post([{'interface': 'ib0', 'ipaddress': '10.149.0.9', 'network': 'ibnet'}]),
     lambda db: held(db, 'ib0').get('ipaddress') == '10.149.0.9', ALL),
    ('Interface.change_node_interface_by_name', 'an address that changes',
     lambda db: post([{'interface': 'BOOTIF', 'ipaddress': '10.141.0.10'}]),
     lambda db: held(db, 'BOOTIF').get('ipaddress') == '10.141.0.10', ALL),
    ('Interface.change_node_interface_by_name', 'a move to another network',
     lambda db: post([{'interface': 'BOOTIF', 'network': 'ibnet'}]),
     lambda db: held(db, 'BOOTIF').get('network') == 'ibnet', ALL),
    ('Interface.change_node_interface_by_name', 'an address handed to dhcp',
     lambda db: post([{'interface': 'BOOTIF', 'dhcp': True}]),
     lambda db: held(db, 'BOOTIF').get('dhcp'), ALL),
    ('Interface.change_node_interface_by_name', 'a macaddress on its own',
     lambda db: post([{'interface': 'BOOTIF', 'macaddress': 'aa:bb:cc:dd:ee:02'}]),
     lambda db: held(db, 'BOOTIF').get('macaddress') == 'aa:bb:cc:dd:ee:02', ALL),
    ('Interface.change_node_interface_by_name', 'an mtu on its own',
     lambda db: post([{'interface': 'BOOTIF', 'mtu': '9000'}]),
     lambda db: str(held(db, 'BOOTIF').get('mtu')) == '9000', NOTHING),
    ('Interface.change_node_interface_by_name', 'a rename on its own',
     lambda db: post([{'interface': 'BOOTIF', 'newinterfacename': 'eth0'}]),
     lambda db: held(db, 'eth0') and not held(db, 'BOOTIF'), NOTHING),
    ('Interface.change_node_interface', 'a macaddress learned at boot, replayed',
     lambda db: replay([{'interface': 'BOOTIF', 'macaddress': 'aa:bb:cc:dd:ee:03'}]),
     lambda db: held(db, 'BOOTIF').get('macaddress') == 'aa:bb:cc:dd:ee:03', ALL),
    ('Interface.delete_node_interface_by_name', 'an interface removed',
     lambda db: interface_api().delete_node_interface_by_name('node001', 'BOOTIF'),
     lambda db: not held(db, 'BOOTIF'), ALL),
    ('Node.update_node', 'a node write carrying an address',
     lambda db: node_update({'interfaces': [{'interface': 'BOOTIF', 'ipaddress': '10.141.0.11'}]}),
     lambda db: held(db, 'BOOTIF').get('ipaddress') == '10.141.0.11', ALL),
    ('Node.update_node', 'a node write carrying an mtu on its own',
     lambda db: node_update({'interfaces': [{'interface': 'BOOTIF', 'mtu': '9000'}]}),
     lambda db: str(held(db, 'BOOTIF').get('mtu')) == '9000', ALL),
    ('Node.clone_node', 'a node cloned, which wipes the macaddress',
     node_clone,
     lambda db: held(db, 'BOOTIF', 'node002').get('ipaddress'), DNS),
    ('Node.delete_node_by_name', 'a node removed',
     lambda db: node_api().delete_node_by_name('node001'),
     lambda db: not held(db, 'BOOTIF'), ALL),
    ('Interface.change_group_interface', 'a new group interface, pushed to the nodes',
     lambda db: group_post([{'interface': 'ib0', 'network': 'ibnet'}]),
     lambda db: held(db, 'ib0').get('ipaddress') == '10.149.0.77', DNS),
    ('Interface.change_group_interface', 'a group interface moved to another network',
     lambda db: group_post([{'interface': 'BOOTIF', 'network': 'ibnet'}]),
     lambda db: held(db, 'BOOTIF').get('ipaddress') == '10.149.0.77', DNS),
    ('Interface.change_group_interface', 'a group interface renamed',
     lambda db: group_post([{'interface': 'BOOTIF', 'newinterfacename': 'eth0'}]),
     lambda db: held(db, 'eth0') and not held(db, 'BOOTIF'), DNS),
    ('Interface.delete_group_interface', 'a group interface removed',
     lambda db: interface_api().delete_group_interface('compute', 'BOOTIF'),
     lambda db: not held(db, 'BOOTIF'), DNS),
    ('Group.update_group', 'a group write carrying a new interface',
     lambda db: group_update({'interfaces': [{'interface': 'ib0', 'network': 'ibnet'}]}),
     lambda db: held(db, 'ib0').get('ipaddress') == '10.149.0.77', DNS),
    ('Interface.change_switch_interface', 'a switch interface with an address',
     lambda db: switch_post([{'interface': 'mgmt0', 'ipaddress': '10.141.1.1',
                              'network': 'cluster', 'macaddress': 'aa:bb:cc:dd:ee:10'}]),
     lambda db: switch_held(db, 'mgmt0'), ALL),
    ('Interface.delete_switch_interface', 'a switch interface removed',
     switch_delete,
     lambda db: switch_held(db, 'mgmt0') and not switch_held(db, 'mgmt1'), ALL),
]

# Replicated functions that leave every node interface, address and macaddress as it was.
WRITES_NO_INTERFACE = {
    'Node.update_mount', 'Node.remove_mount', 'Node.assign_profile', 'Node.unassign_profile',
    'Group.update_mount', 'Group.remove_mount', 'Group.assign_profile',
    'Group.unassign_profile',
    # a clone has no nodes yet, and a group that still has nodes is not removed
    'Group.clone_group', 'Group.delete_group_by_name',
}


@pytest.mark.parametrize('function, request_is, call, landed, expected', CASES,
                         ids=[f'{case[0]}: {case[1]}' for case in CASES])
def test_an_interface_write_queues_the_services_that_render_it(db, function, request_is, call,
                                                               landed, expected):
    """The write has to be in the database before the queue says anything about it."""
    db.clear('queue')
    status, message = call(db)
    assert status is True, message
    assert landed(db), f'{request_is} did not reach the database, so the queue proves nothing'
    assert queued(db) == expected, (
        f'{function}, {request_is}: queued {sorted(queued(db))}, '
        f'and what renders it is {sorted(expected)}'
    )


def replicated_functions():
    """Every Interface, Node and Group function a route or the boot path hands the journal."""
    sources = [os.path.join(DAEMON, 'base', 'boot.py')]
    routes = os.path.join(DAEMON, 'routes')
    sources += [os.path.join(routes, name) for name in os.listdir(routes) if name.endswith('.py')]
    found = set()
    for source in sources:
        with open(source, encoding='utf-8') as handle:
            found.update(re.findall(r'add_request\(\s*function="((?:Interface|Node|Group)\.\w+)"',
                                    handle.read()))
    return found


def test_every_replicated_interface_write_has_a_row():
    """A new route that writes an interface arrives red until someone decides what it queues."""
    found = replicated_functions()
    assert 'Interface.change_node_interface_by_name' in found, (
        f'the search found {sorted(found)}, so it is not reading the routes'
    )
    covered = {case[0] for case in CASES}
    assert not covered & WRITES_NO_INTERFACE
    assert found == covered | WRITES_NO_INTERFACE, (
        f'neither a row nor named as writing no interface: '
        f'{sorted(found - covered - WRITES_NO_INTERFACE)}; '
        f'named here and no longer replicated: {sorted((covered | WRITES_NO_INTERFACE) - found)}'
    )
