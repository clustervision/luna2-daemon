#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Regression tests for the Config interface-management methods.

Exercise node/group interface create, update, rename and the dhcp-range
recalculation against a temp SQLite database. These methods return
(ok, message) tuples and mutate the nodeinterface / groupinterface / network
tables; we assert on both the return value and the stored rows.

The queue-driven propagation methods (update_interface_on_group_nodes,
update_interface_ipaddress_on_network_change) are intentionally not covered
here: they loop on the task queue and sleep(10) between rounds, so they need a
queue/service harness rather than a focused regression test.
"""

import pytest


def _insert(table, **columns):
    from utils.database import Database
    Database().insert(table, [{"column": k, "value": v} for k, v in columns.items()])


@pytest.fixture
def seed(sqlite_db):
    """Seed a group, a node and a network; return their ids/names."""
    from utils.database import Database

    _insert("group", name="compute")
    groupid = Database().get_record(table="group", where='name="compute"')[0]["id"]
    _insert("node", name="node001", groupid=groupid)
    nodeid = Database().get_record(table="node", where='name="node001"')[0]["id"]
    _insert("network", name="cluster", network="10.141.0.0", subnet="255.255.0.0",
            dhcp=1, dhcp_range_begin="10.141.10.1", dhcp_range_end="10.141.10.254")
    return {"groupid": groupid, "nodeid": nodeid, "network": "cluster"}


# --- node_interface_config: validation ----------------------------------------

INVALID_NODE_IF = [
    ({"mtu": "99999"}, "mtu size out of range"),
    ({"bond_mode": "nonsense"}, "not supported"),
    ({"vlanid": "99999"}, "vlanid has to be a value between 0 and 4096"),
    ({"bond_mode": "802.3ad", "bond_slaves": "eth1,eth2", "vlan_parent": "eth0"},
     "bonded interface can not have a vlan_parent"),
    ({"bond_mode": "802.3ad", "bond_slaves": "eth1"},
     "bond_slaves should contain at least two interfaces"),
]


@pytest.mark.regression
@pytest.mark.parametrize("kwargs,expected", INVALID_NODE_IF,
                         ids=["mtu", "bond_mode", "vlanid", "bond+vlan_parent", "bond_slaves<2"])
def test_node_interface_config_validation(seed, kwargs, expected):
    from utils.config import Config
    ok, message = Config().node_interface_config(seed["nodeid"], "eth0", **kwargs)
    assert ok is False
    assert expected in message


# --- node_interface_config: create / update -----------------------------------

@pytest.mark.regression
def test_node_interface_config_creates_and_lowercases_mac(seed):
    from utils.config import Config
    from utils.database import Database

    ok, _ = Config().node_interface_config(seed["nodeid"], "BOOTIF",
                                           macaddress="AA:BB:CC:DD:EE:FF")
    assert ok is True
    row = Database().get_record(table="nodeinterface",
                                where=f'nodeid={seed["nodeid"]} AND interface="BOOTIF"')
    assert len(row) == 1
    assert row[0]["macaddress"] == "aa:bb:cc:dd:ee:ff"


@pytest.mark.regression
def test_node_interface_config_updates_existing(seed):
    from utils.config import Config
    from utils.database import Database

    Config().node_interface_config(seed["nodeid"], "BOOTIF", macaddress="aa:bb:cc:dd:ee:ff")
    ok, _ = Config().node_interface_config(seed["nodeid"], "BOOTIF", mtu="9000")
    assert ok is True
    row = Database().get_record(table="nodeinterface",
                                where=f'nodeid={seed["nodeid"]} AND interface="BOOTIF"')
    assert row[0]["mtu"] == "9000"


# --- node_interface_rename ----------------------------------------------------

@pytest.mark.regression
def test_node_interface_rename_success(seed):
    from utils.config import Config
    from utils.database import Database

    Config().node_interface_config(seed["nodeid"], "BOOTIF", macaddress="aa:bb:cc:dd:ee:ff")
    ok, message = Config().node_interface_rename(seed["nodeid"], "BOOTIF", "eth0")
    assert ok is True
    assert "renamed to eth0" in message
    assert Database().get_record(table="nodeinterface",
                                 where=f'nodeid={seed["nodeid"]} AND interface="eth0"')


@pytest.mark.regression
def test_node_interface_rename_no_interfaces(seed):
    from utils.config import Config
    ok, message = Config().node_interface_rename(seed["nodeid"], "BOOTIF", "eth0")
    assert ok is False
    assert "no interfaces defined" in message


@pytest.mark.regression
def test_node_interface_rename_nonexistent(seed):
    from utils.config import Config
    Config().node_interface_config(seed["nodeid"], "BOOTIF", macaddress="aa:bb:cc:dd:ee:ff")
    ok, message = Config().node_interface_rename(seed["nodeid"], "absent", "eth0")
    assert ok is False
    assert "does not exist" in message


# --- group_interface_config ---------------------------------------------------

@pytest.mark.regression
def test_group_interface_config_requires_network(seed):
    from utils.config import Config
    ok, message = Config().group_interface_config(seed["groupid"], "eth0")
    assert ok is False
    assert "Network not provided or does not exist" in message


@pytest.mark.regression
def test_group_interface_config_creates_with_network(seed):
    from utils.config import Config
    from utils.database import Database

    ok, _ = Config().group_interface_config(seed["groupid"], "eth0", network=seed["network"])
    assert ok is True
    row = Database().get_record(table="groupinterface",
                                where=f'groupid={seed["groupid"]} AND interface="eth0"')
    assert len(row) == 1


@pytest.mark.regression
def test_group_interface_rename_success(seed):
    from utils.config import Config
    Config().group_interface_config(seed["groupid"], "eth0", network=seed["network"])
    ok, message = Config().group_interface_rename(seed["groupid"], "eth0", "bmc")
    assert ok is True
    assert "renamed to bmc" in message


# --- update_dhcp_range_on_network_change --------------------------------------

@pytest.mark.regression
def test_update_dhcp_range_within_network_no_change(seed):
    """Range already inside the /16 network -> reported as fitting, no change."""
    from utils.config import Config
    from utils.database import Database

    assert Config().update_dhcp_range_on_network_change(seed["network"]) is True
    net = Database().get_record(table="network", where=f'name="{seed["network"]}"')[0]
    assert net["dhcp_range_begin"] == "10.141.10.1"
    assert net["dhcp_range_end"] == "10.141.10.254"


@pytest.mark.regression
def test_update_dhcp_range_outside_network_recalculates(sqlite_db):
    """Range outside the /24 network -> recomputed inside it and persisted."""
    from utils.config import Config
    from utils.database import Database
    from utils.helper import Helper

    # range 10.141.10.x does not fit a /24 rooted at 10.141.0.0
    _insert("network", name="small", network="10.141.0.0", subnet="255.255.255.0",
            dhcp=1, dhcp_range_begin="10.141.10.1", dhcp_range_end="10.141.10.254")

    Config().update_dhcp_range_on_network_change("small")

    net = Database().get_record(table="network", where='name="small"')[0]
    assert (net["dhcp_range_begin"], net["dhcp_range_end"]) != ("10.141.10.1", "10.141.10.254")
    # the recomputed range now fits inside 10.141.0.0/24
    assert Helper().check_ip_range(net["dhcp_range_begin"], "10.141.0.0/24")
    assert Helper().check_ip_range(net["dhcp_range_end"], "10.141.0.0/24")


# --- switch interface: an empty ipaddress clears both families (the node way) ---

@pytest.mark.regression
def test_switch_interface_empty_ipaddress_clears_both_families(seed, constant, monkeypatch):
    """Matching node semantics: an empty ipaddress clears the whole address config (both v4 and
    v6). There is no per-family clear input; a node drops one family by moving networks."""
    from base.interface import Interface
    from utils.database import Database

    constant["SERVICES"].update({"DHCP": "kea-dhcp4", "DHCP6": "kea-dhcp6", "DNS": "named"})
    monkeypatch.setattr("utils.service.Service.queue", lambda *a, **k: None)

    _insert("network", name="dual", network="10.150.0.0", subnet="255.255.0.0",
            network_ipv6="2001:db8:150::", subnet_ipv6="64")
    _insert("switch", name="sw1", netboot=1)

    def change(**addr):
        rd = {"config": {"switch": {"sw1": {"interfaces":
              [{"interface": "eth1", "network": "dual", **addr}]}}}}
        return Interface().change_switch_interface("sw1", rd)

    def iprow():
        ifid = Database().get_record(table="switchinterface", where='interface="eth1"')[0]["id"]
        return Database().get_record(table="ipaddress",
               where=f'tableref="switchinterface" AND tablerefid={ifid}')[0]

    # Node model: a single ipaddress, family auto-detected. v4 first...
    ok, _ = change(ipaddress="10.150.0.10")
    assert ok is True
    assert iprow()["ipaddress"] == "10.150.0.10"
    assert not iprow()["ipaddress_ipv6"]

    # ...then v6 in a second call sets the ipv6 column AND preserves the existing v4
    # (both families = two calls, exactly like a node interface; there is no -I6).
    ok, _ = change(ipaddress="2001:db8:150::10")
    assert ok is True
    assert iprow()["ipaddress"] == "10.150.0.10"
    assert iprow()["ipaddress_ipv6"] == "2001:db8:150::10"

    # empty ipaddress clears BOTH families, like a node
    ok, _ = change(ipaddress="")
    assert ok is True
    assert not iprow()["ipaddress"]
    assert not iprow()["ipaddress_ipv6"]


# --- a vlan is not a bond member -----------------------------------------------

def _configure(seed, level, interface, **columns):
    from utils.config import Config
    if level == "node":
        return Config().node_interface_config(seed["nodeid"], interface, **columns)
    return Config().group_interface_config(seed["groupid"], interface, network=seed["network"], **columns)


def _stored(level, interface):
    from utils.database import Database
    return Database().get_record(table=f"{level}interface", where=f'interface="{interface}"')


@pytest.mark.regression
@pytest.mark.parametrize("level", ["node", "group"])
def test_a_bond_that_names_a_vlan_is_refused(seed, level):
    """The vlans exist first; the bond that lists them is not stored."""
    assert _configure(seed, level, "vlan1024.1", vlanid="1024", vlan_parent="ens192")[0]
    assert _configure(seed, level, "vlan1024.2", vlanid="1024", vlan_parent="ens224")[0]
    ok, message = _configure(seed, level, "bond0", bond_mode="balance-rr", bond_slaves="vlan1024.1,vlan1024.2")
    assert not ok and "vlan vlan1024.1 can not be a bond member" in message
    assert not _stored(level, "bond0")


@pytest.mark.regression
@pytest.mark.parametrize("level", ["node", "group"])
def test_a_vlan_parent_on_a_bond_member_is_refused(seed, level):
    """The bond exists first; neither a new member row nor an existing one becomes a vlan."""
    assert _configure(seed, level, "bond0", bond_mode="balance-rr", bond_slaves="vlan1024.1,ens224")[0]
    assert _configure(seed, level, "ens224")[0]
    for member in ("vlan1024.1", "ens224"):
        ok, message = _configure(seed, level, member, vlanid="1024", vlan_parent="ens192")
        assert not ok and f"vlan {member} can not be a bond member" in message
    assert not _stored(level, "vlan1024.1") and not _stored(level, "ens224")[0]["vlanid"]


@pytest.mark.regression
@pytest.mark.parametrize("level", ["node", "group"])
def test_vlans_on_a_bond_are_still_accepted(seed, level):
    """A bond with a vlan id of its own, itself among its members, and a vlan on top of a bond."""
    assert _configure(seed, level, "BOOTIF", vlanid="400", bond_mode="802.3ad", bond_slaves="BOOTIF,ens2")[0]
    assert _configure(seed, level, "BOOTIF", vlanid="401", bond_slaves="BOOTIF,ens3")[0]
    assert _configure(seed, level, "bond0", bond_mode="802.3ad", bond_slaves="ens4,ens5")[0]
    assert _configure(seed, level, "vlan300", vlanid="300", vlan_parent="bond0")[0]
    assert _stored(level, "BOOTIF")[0]["vlanid"] == "401" and _stored(level, "vlan300")[0]["vlan_parent"] == "bond0"


@pytest.mark.regression
@pytest.mark.parametrize("level", ["node", "group"])
@pytest.mark.parametrize("vlan_parent", [None, "ens4"])
@pytest.mark.parametrize("bond_first", [True, False])
def test_a_port_with_a_vlan_id_of_its_own_stays_a_bond_member(seed, level, vlan_parent, bond_first):
    """Only a vlan on another interface is refused; a port that carries the vlan itself is accepted as before."""
    port = ("ens4", {"vlanid": "300", "vlan_parent": vlan_parent})
    bond = ("bond0", {"bond_mode": "802.3ad", "bond_slaves": "ens4,ens5"})
    for interface, columns in (bond, port) if bond_first else (port, bond):
        ok, message = _configure(seed, level, interface, **columns)
        assert ok, message
    assert _stored(level, "ens4")[0]["vlanid"] == "300" and _stored(level, "bond0")
