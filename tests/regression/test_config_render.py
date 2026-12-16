#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Regression tests for the Config rendering / networking methods.

These exercise the real code paths against a temporary SQLite database seeded
with a minimal but complete cluster (cluster, controller, network, group, node,
interface, ipaddress). dhcp_overwrite and dns_configure render the daemon's own
Jinja templates and write config files into a temp directory; we assert on the
rendered content.

System side effects are neutralised: the dhcpd/named syntax-check subprocess is
stubbed to succeed, and shutil.copyfile / os.makedirs are no-ops, so nothing is
written to /etc or /var/named. The temp-directory outputs are produced
regardless, and are what we assert on.
"""

import os
import subprocess

import pytest

# config_env replaces subprocess.run for the code under test; the validators need the real one
_REAL_RUN = subprocess.run

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "daemon", "templates"))

# Fixed seed values reused across assertions.
NETWORK = "cluster"
NETWORK_CIDR = "10.141.0.0"
# luna stores the prefix length in network.subnet; the dotted form is what the ISC
# template derives from it, and what kea refuses ("prefix length is not an integer").
PREFIX = "16"
NETMASK = "255.255.0.0"
RANGE_BEGIN = "10.141.10.1"
RANGE_END = "10.141.10.254"
CONTROLLER_IP = "10.141.255.254"
NODE_IP = "10.141.0.5"
NODE_MAC = "aa:bb:cc:dd:ee:ff"


def _insert(table, **columns):
    from utils.database import Database
    Database().insert(table, [{"column": k, "value": v} for k, v in columns.items()])


@pytest.fixture
def seeded(sqlite_db):
    """Seed a minimal, self-consistent cluster into the temp database."""
    from utils.database import Database

    _insert("cluster", name="mycluster", nameserver_ip="10.141.0.1", ntp_server="10.141.0.1")
    _insert("network", name=NETWORK, network=NETWORK_CIDR, subnet=PREFIX, dhcp=1,
            dhcp_range_begin=RANGE_BEGIN, dhcp_range_end=RANGE_END,
            nameserver_ip="10.141.0.1", ntp_server="10.141.0.1", zone=NETWORK)
    netid = Database().get_record(table="network", where=f'name="{NETWORK}"')[0]["id"]

    _insert("controller", hostname="controller", beacon=1, clusterid=1)
    ctrlid = Database().get_record(table="controller", where='hostname="controller"')[0]["id"]
    _insert("ipaddress", ipaddress=CONTROLLER_IP, tableref="controller",
            tablerefid=ctrlid, networkid=netid)

    _insert("group", name="compute")
    gid = Database().get_record(table="group", where='name="compute"')[0]["id"]
    _insert("node", name="node001", groupid=gid)
    nid = Database().get_record(table="node", where='name="node001"')[0]["id"]
    _insert("nodeinterface", nodeid=nid, interface="BOOTIF", macaddress=NODE_MAC)
    ifid = Database().get_record(table="nodeinterface", where=f"nodeid={nid}")[0]["id"]
    _insert("ipaddress", ipaddress=NODE_IP, tableref="nodeinterface",
            tablerefid=ifid, networkid=netid)
    return {"netid": netid}


@pytest.fixture
def config_env(sqlite_db, constant, tmp_path, monkeypatch):
    """
    Wire Config at the temp database + temp output dir, and neutralise all
    system-touching side effects. Yields the output directory path.
    """
    import utils.config as cfgmod

    saved = {section: dict(constant[section]) for section in ("API", "TEMPLATES", "DHCP")}
    constant["TEMPLATES"].update({"TEMPLATE_FILES": TEMPLATES_DIR, "TMP_DIRECTORY": str(tmp_path)})
    constant["API"].update({"PROTOCOL": "http", "VERIFY_CERTIFICATE": "no",
                            "ENDPOINT": "controller:7050"})
    constant["DHCP"].update({"OMAPIKEY": None, "TEST": "/bin/true", "TEST6": "/bin/true",
                             "CONFIG_PATH": str(tmp_path / "dhcpd.conf.live"),
                             "CONFIG6_PATH": str(tmp_path / "dhcpd6.conf.live")})

    class _Proc:
        returncode = 0

    monkeypatch.setattr(cfgmod.subprocess, "run", lambda *a, **k: _Proc())
    monkeypatch.setattr(cfgmod.shutil, "copyfile", lambda *a, **k: None)
    monkeypatch.setattr(cfgmod.os, "makedirs", lambda *a, **k: None)

    yield str(tmp_path)

    for section, original in saved.items():
        constant[section].clear()
        constant[section].update(original)


def _kea(content):
    """Parse a rendered kea config. The templates emit shell-style comments, which kea accepts and
    json does not."""
    import json
    import re
    return json.loads("\n".join(re.sub(r"#.*$", "", line) for line in content.splitlines()))


def _kea_accepts(content, family="4"):
    """Run the render through kea's own parser where one is installed.

    kea is the authority on its own syntax and a regex is an opinion: the plural class spelling,
    a duplicate subnet prefix and a forward class reference all read fine and are all refused. The
    check is skipped, never faked, when no binary is present."""
    import shutil
    import subprocess
    import tempfile
    binary = shutil.which(f"kea-dhcp{family}") or f"/usr/sbin/kea-dhcp{family}"
    if not os.path.exists(binary):
        pytest.skip(f"kea-dhcp{family} not installed")
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as handle:
        handle.write(content)
        path = handle.name
    try:
        done = subprocess.run([binary, "-t", path], capture_output=True, text=True)
    finally:
        os.unlink(path)
    assert done.returncode == 0, f"kea-dhcp{family} refused the render:\n{done.stdout}{done.stderr}"

def _assert_classes_resolve(family):
    """Every class named anywhere must be defined, and defined before it is named.

    kea reads an unknown client-class as a name that never matches: the subnet or pool carrying it
    silently drops out of selection, with nothing reported at parse time or at run time. A member()
    reference to a class defined later in the list is refused outright. Both have shipped."""
    import re
    defined = []
    for entry in family.get("client-classes", []):
        for named in re.findall(r"member\('([^']+)'\)", entry.get("test", "")):
            assert named in defined, (
                f"class {entry['name']!r} names {named!r}, which is defined later or not at all; "
                f"kea refuses a forward reference and the whole configuration with it")
        defined.append(entry["name"])
    def _walk(subnets):
        for subnet in subnets:
            names = [subnet["client-class"]] if "client-class" in subnet else []
            names += [pool["client-class"] for pool in subnet.get("pools", []) if "client-class" in pool]
            for name in names:
                assert name in defined, (
                    f"subnet {subnet['subnet']} names class {name!r}, which is never defined; kea "
                    f"takes it out of selection and says nothing")
                assert not re.search(r"[ ()']", name), (
                    f"subnet {subnet['subnet']} carries the expression {name!r} where kea expects a "
                    f"class name; it matches nothing and the subnet is never selected")
    _walk(family.get("subnet4", []) + family.get("subnet6", []))
    for block in family.get("shared-networks", []):
        _walk(block.get("subnet4", []) + block.get("subnet6", []))

@pytest.mark.regression
def test_dhcp_overwrite_renders_subnet_and_host(config_env, seeded):
    from utils.config import Config

    assert Config().dhcp_overwrite() is True

    dhcpd_conf = os.path.join(config_env, "dhcpd.conf")
    assert os.path.exists(dhcpd_conf)
    content = open(dhcpd_conf, encoding="utf-8").read()

    # subnet block for the seeded network
    assert f"subnet {NETWORK_CIDR} netmask {NETMASK}" in content
    assert f"range {RANGE_BEGIN} {RANGE_END}" in content
    assert f"next-server {CONTROLLER_IP}" in content
    # host reservation for the seeded node
    assert "host node001.cluster" in content
    assert f"hardware ethernet {NODE_MAC}" in content
    assert f"fixed-address {NODE_IP}" in content


def _assert_no_open_pool_in_a_group(family):
    """kea allocates from any pool in a shared network the client may use, not only the selected
    subnet's, so a classless pool beside a sibling serves every client of the block."""
    for block in family.get("shared-networks", []):
        subnets = block.get("subnet4", [])
        if len([s for s in subnets if s.get("pools")]) < 2:
            continue
        for subnet in subnets:
            for pool in subnet.get("pools", []):
                assert "client-class" in pool, (
                    f"open pool {pool['pool']} in shared network {block['name']}: kea hands it to "
                    f"clients of every subnet in the block")


@pytest.mark.regression
def test_dhcp_kea_renders_relay_on_shared_network(config_env, seeded, constant):
    """TRIX-1921: a shared network carrying dhcp_relay renders a Kea 'relay' ip-addresses block."""
    from utils.config import Config

    _insert("network", name="remote", network="10.150.0.0", subnet="255.255.0.0", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254",
            nameserver_ip="10.141.0.1", ntp_server="10.141.0.1", zone="remote",
            shared=NETWORK, dhcp_relay="10.150.0.1,10.150.0.2")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()

    assert '"relay"' in content
    assert '"10.150.0.1"' in content and '"10.150.0.2"' in content


@pytest.mark.regression
def test_dhcp_kea_no_relay_block_when_unset(config_env, seeded, constant):
    """Without dhcp_relay, the Kea render must not emit a subnet 'relay' block."""
    from utils.config import Config

    _insert("network", name="remote", network="10.150.0.0", subnet="255.255.0.0", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254",
            nameserver_ip="10.141.0.1", ntp_server="10.141.0.1", zone="remote",
            shared=NETWORK)
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()

    assert '"relay"' not in content


@pytest.mark.regression
def test_dhcp_kea_link_selection_renders_shared_network(config_env, seeded, constant):
    """TRIX-1921/-: a network with dhcp_link_subnet gets a pool-less anchor on the link prefix
    beside its boot subnet, with the pool fenced on the option-82.5 path. The anchor belongs to the
    whole link, so it joins the network's shared group -- a group sibling left outside the block is
    unreachable from the anchor, and a node reserved there is served from the wrong network."""
    from utils.config import Config

    _insert("network", name="edge", network="10.160.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.160.10.1", dhcp_range_end="10.160.10.254",
            nameserver_ip="10.141.0.1", ntp_server="10.141.0.1", zone="edge",
            shared=NETWORK, dhcp_relay="10.160.0.1", dhcp_link_subnet="10.170.35.0/24")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    blocks = {block["name"]: block for block in parsed["Dhcp4"]["shared-networks"]}

    assert list(blocks) == ["cluster-edge"], (
        f"expected the anchor to join the shared group, got {list(blocks)}")
    subnets = {subnet["subnet"]: subnet for subnet in blocks["cluster-edge"]["subnet4"]}

    # the pool-less anchor on the link prefix: suppress, rather than NAK, for foreign clients
    assert subnets["10.170.35.0/24"]["pools"] == []
    assert subnets["10.170.35.0/24"]["authoritative"] is False
    # both the anchor-carrying network and its group sibling are inside the same block, so kea can
    # reach either from the anchor and finds a reservation wherever it lives
    assert "10.160.0.0/16" in subnets and "10.141.0.0/16" in subnets
    assert any(host["ip-address"] == NODE_IP
               for host in subnets["10.141.0.0/16"].get("reservations", []))
    # every pool in an anchored block is fenced, or the foreign devices on that link take addresses
    # from a cluster pool -- which is what the anchor's empty pool exists to prevent
    for prefix in ("10.160.0.0/16", "10.141.0.0/16"):
        for pool in subnets[prefix]["pools"]:
            assert "client-class" in pool, f"unfenced pool in an anchored block: {prefix}"
    assert "relay4[5].exists" in content
    _kea_accepts(content)

    # nothing may reference a class that is not defined, and not before it is defined: kea reads an
    # unknown name as a class that never matches and silently drops the subnet out of selection
    _assert_classes_resolve(parsed["Dhcp4"])


@pytest.mark.regression
def test_dhcp_kea_shared_group_is_one_shared_network(config_env, seeded, constant):
    """A luna shared group is one kea shared-networks block. Flattened into subnet4 it is not a
    group at all: kea selects one subnet and can only move to a sibling inside a shared network, so
    two networks behind one relay resolve by config order and a reservation in the other is never
    found."""
    from utils.config import Config

    _insert("network", name="ipmi", network="10.148.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.148.10.1", dhcp_range_end="10.148.10.254",
            nameserver_ip="10.141.0.1", zone="ipmi", shared=NETWORK)
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content)

    assert parsed["Dhcp4"].get("subnet4") == [], "a grouped network must not also be a flat subnet"
    block = parsed["Dhcp4"]["shared-networks"][0]
    assert {subnet["subnet"] for subnet in block["subnet4"]} == {"10.141.0.0/16", "10.148.0.0/16"}
    # the allow/deny policy ISC writes per pool: it belongs on the pool, and it is a class NAME
    for subnet in block["subnet4"]:
        for pool in subnet["pools"]:
            assert pool["client-class"] in {c["name"] for c in parsed["Dhcp4"]["client-classes"]}
    _assert_classes_resolve(parsed["Dhcp4"])


@pytest.mark.regression
def test_dhcp_kea_honours_link_selection_by_default(config_env, seeded, constant):
    """Off by default, and it must stay that way. Where a relay uses option 82 sub-option 5 to tell
    apart several links behind one giaddr, the sub-option is the only thing that identifies the
    link: ignoring it hands the client a lease from a sibling subnet, with the wrong gateway and no
    error anywhere. Measured on kea 3.0.3 -- two links, one giaddr, second client moved subnet."""
    from utils.config import Config

    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    assert Config().dhcp_overwrite() is True
    parsed = _kea(open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read())
    assert "compatibility" not in parsed["Dhcp4"]


@pytest.mark.regression
def test_dhcp_kea_ignore_link_selection_is_opt_in(config_env, seeded, constant):
    """Turned on, kea selects on giaddr -- which luna knows from dhcp_relay -- so a relay naming a
    prefix luna does not manage no longer takes every client it forwards out of subnet selection,
    and nothing luna does not own appears in the config."""
    from utils.config import Config

    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["IGNORE_LINK_SELECTION"] = "yes"
    assert Config().dhcp_overwrite() is True
    parsed = _kea(open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read())
    assert parsed["Dhcp4"]["compatibility"]["ignore-rai-link-selection"] is True


@pytest.mark.regression
def test_dhcp_kea_anchor_beats_the_ignore_setting(config_env, seeded, constant):
    """The two contradict: an anchor exists because the sub-option carries information we want. The
    anchor is the more specific statement and wins, and the render says so rather than quietly
    dropping one of them."""
    from utils.config import Config

    _insert("network", name="edge", network="10.160.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.160.10.1", dhcp_range_end="10.160.10.254",
            nameserver_ip="10.141.0.1", zone="edge",
            dhcp_relay="10.160.0.1", dhcp_link_subnet="10.170.35.0/24")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["IGNORE_LINK_SELECTION"] = "yes"
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    assert "compatibility" not in parsed["Dhcp4"]
    assert '"subnet": "10.170.35.0/24"' in content


@pytest.mark.regression
def test_dhcp_kea_relayed_pool_admits_its_relays_only(config_env, seeded, constant):
    """Kea allocates from any pool in a shared network the client may use, not only the selected
    subnet's. An open relayed pool therefore serves the whole group, the wire's own nodes included;
    gated on the udhcp class it would refuse its own PXE clients instead. It is gated on its relay."""
    from utils.config import Config

    _insert("network", name="remote", network="10.150.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254",
            nameserver_ip="10.141.0.1", zone="remote", shared=NETWORK, dhcp_relay="10.150.0.1")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content)
    classes = {c["name"]: c.get("test", "") for c in parsed["Dhcp4"]["client-classes"]}
    subnets = {s["subnet"]: s for s in parsed["Dhcp4"]["shared-networks"][0]["subnet4"]}
    for pool in subnets["10.150.0.0/16"]["pools"]:
        assert classes[pool["client-class"]] == "pkt4.giaddr == 10.150.0.1"
    for pool in subnets["10.141.0.0/16"]["pools"]:
        assert f"not member('{subnets['10.150.0.0/16']['pools'][0]['client-class']}')" in (
            classes[pool["client-class"]]), "the wire's pool must be closed to relayed clients"
    _assert_classes_resolve(parsed["Dhcp4"])


@pytest.mark.regression
def test_dhcp_kea_anchor_keeps_its_own_block_when_the_group_spans_links(config_env, seeded, constant):
    """An anchor joins its shared group only where the group really is one link.

    luna's 'shared' means one wire for a host and its BMC, and is only the precondition dhcp_relay
    insists on for a relayed network -- so a group can hold relayed networks on quite separate
    links. Merged there, the anchor is reachable from every relayed member and selection lands on
    whichever the render put first: measured, a link-selection client was served the other relayed
    network's pool. Relays in common are the evidence that the link is shared."""
    from utils.config import Config

    _insert("network", name="remote", network="10.150.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254",
            nameserver_ip="10.141.0.1", zone="remote", shared=NETWORK, dhcp_relay="10.150.0.1")
    _insert("network", name="edge", network="10.160.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.160.10.1", dhcp_range_end="10.160.10.254",
            nameserver_ip="10.141.0.1", zone="edge", shared=NETWORK,
            dhcp_relay="10.160.0.1", dhcp_link_subnet="10.170.35.0/24")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content)
    blocks = {b["name"]: [s["subnet"] for s in b["subnet4"]] for b in parsed["Dhcp4"]["shared-networks"]}
    assert "edge-linksel" in blocks, (
        f"the anchor was merged into a group spanning two relayed links: {list(blocks)}")
    assert set(blocks["edge-linksel"]) == {"10.170.35.0/24", "10.160.0.0/16"}
    # ...and it is not also a member of the group block, which would render it twice
    other = [name for name in blocks if name != "edge-linksel"]
    assert "10.160.0.0/16" not in blocks[other[0]]
    _assert_classes_resolve(parsed["Dhcp4"])


@pytest.mark.regression
def test_dhcp_kea_anchor_joins_a_group_that_shares_the_relay(config_env, seeded, constant):
    """The other half of the same rule: relays in common mean one link, so the anchor merges and
    the sibling reachable over that relay is inside the block with it."""
    from utils.config import Config

    _insert("network", name="inband", network="10.145.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.145.10.1", dhcp_range_end="10.145.10.254",
            nameserver_ip="10.141.0.1", zone="inband", shared=NETWORK,
            dhcp_relay="10.160.0.1,10.160.0.2")
    from utils.database import Database
    Database().update("network", [
        {"column": "dhcp_relay", "value": "10.160.0.1,10.160.0.2"},
        {"column": "dhcp_link_subnet", "value": "10.170.35.0/24"},
    ], where=[{"column": "name", "value": NETWORK}])
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content)
    assert len(parsed["Dhcp4"]["shared-networks"]) == 1
    block = parsed["Dhcp4"]["shared-networks"][0]
    assert {s["subnet"] for s in block["subnet4"]} == {
        "10.170.35.0/24", "10.141.0.0/16", "10.145.0.0/16"}
    _assert_classes_resolve(parsed["Dhcp4"])


def _dualstack(database, network):
    """Give the seeded network a v6 side, and the controller an address in it."""
    database.update("network", [
        {"column": "network_ipv6", "value": "2001:db8:141::"},
        {"column": "subnet_ipv6", "value": "64"},
        {"column": "dhcp_range_begin_ipv6", "value": "2001:db8:141::10"},
        {"column": "dhcp_range_end_ipv6", "value": "2001:db8:141::ff"},
    ], where=[{"column": "name", "value": network}])
    ctrl = database.get_record(table="controller", where='hostname="controller"')[0]["id"]
    database.update("ipaddress", [{"column": "ipaddress_ipv6", "value": "2001:db8:141::fe"}],
                    where=[{"column": "tablerefid", "value": ctrl},
                           {"column": "tableref", "value": "controller"}])


@pytest.mark.regression
def test_dhcp_kea6_plain_subnet_is_a_config_kea_accepts(config_env, seeded, constant):
    """The simplest DHCPv6 case there is: one plain network, and kea must load it.

    The per-network arch classes carry the bootfile-url, and the ipxe_kernel classes name them with
    member(). Emitted after them, the reference is forward and kea refuses the whole file -- 'Not
    defined client class arch-x86-<network>'. Both families install together, so that takes the
    DHCPv4 configuration down with it. Measured on kea 3.0.3."""
    from utils.config import Config
    from utils.database import Database

    _dualstack(Database(), NETWORK)
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["TEMPLATE6"] = "templ_kea-dhcp6.cfg"
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd6.conf"), encoding="utf-8").read()
    _kea_accepts(content, "6")
    _assert_classes_resolve(_kea(content)["Dhcp6"])


@pytest.mark.regression
def test_dhcp_kea6_link_selection_network_gets_its_boot_classes(config_env, seeded, constant):
    """DHCPv6 carries the boot file in a class built per network, so a link-selection network needs
    its own as much as any other. Without them a node there cannot do first-stage PXE and its
    ipxe_kernel choice has nothing to act on -- the alternative kernel is simply unreachable."""
    from utils.config import Config
    from utils.database import Database

    _dualstack(Database(), NETWORK)
    Database().update("network", [
        {"column": "dhcp_relay", "value": "10.160.0.1,2001:db8:160::1"},
        {"column": "dhcp_link_subnet", "value": "10.170.35.0/24,2001:db8:170::/64"},
        {"column": "shared", "value": "ipmi"},
    ], where=[{"column": "name", "value": NETWORK}])
    _insert("network", name="ipmi", network="10.148.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.148.10.1", dhcp_range_end="10.148.10.254",
            network_ipv6="2001:db8:148::", subnet_ipv6="64",
            dhcp_range_begin_ipv6="2001:db8:148::10", dhcp_range_end_ipv6="2001:db8:148::ff",
            nameserver_ip="10.141.0.1", zone="ipmi", dhcp_relay="10.150.0.1")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["TEMPLATE6"] = "templ_kea-dhcp6.cfg"
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd6.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content, "6")
    names = {entry["name"] for entry in parsed["Dhcp6"]["client-classes"]}
    # the group does not share a link, so the anchor keeps its own block - and that block's network
    # still needs the classes that make a boot file reachable
    for wanted in (f"arch-x86-{NETWORK}", f"arch-arm64-{NETWORK}",
                   f"ipxe-kernel-alternative-x86-{NETWORK}",
                   f"ipxe-kernel-default-x86-{NETWORK}"):
        assert wanted in names, f"a link-selection network has no {wanted}"
    _assert_classes_resolve(parsed["Dhcp6"])


def _full_cluster(database):
    """The shape a cluster actually has: local nodes and BMCs on the controller's own subnet, a
    plain relayed network, and a relay that rewrites selection with option 82.5. This is the
    combination that found two defects the pairwise fixtures could not, so it stays in the suite."""
    database.update("network", [{"column": "subnet", "value": "16"}],
                    where=[{"column": "name", "value": NETWORK}])
    _insert("network", name="ipmi", network="10.148.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.148.10.1", dhcp_range_end="10.148.10.254",
            nameserver_ip="10.141.0.1", zone="ipmi", shared=NETWORK)
    _insert("network", name="remote", network="10.150.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254", gateway="10.150.0.1",
            nameserver_ip="10.141.0.1", zone="remote", shared=NETWORK, dhcp_relay="10.150.0.1")
    _insert("network", name="edge", network="10.160.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.160.10.1", dhcp_range_end="10.160.10.254", gateway="10.160.0.1",
            nameserver_ip="10.141.0.1", zone="edge", shared=NETWORK,
            dhcp_relay="10.160.0.1", dhcp_link_subnet="10.170.35.0/24")


@pytest.mark.regression
def test_dhcp_kea_full_cluster_shape(config_env, seeded, constant):
    """All four shapes in one cluster, which is how they arrive.

    Each network has to end up in the right block with the right pool gate, and the three rules
    interact here in a way no pairwise fixture reaches: the wire pair are classed, the relayed
    member is gated on its relay, and the anchor must stay out of a group that spans two relayed
    links."""
    from utils.config import Config
    from utils.database import Database

    _full_cluster(Database())
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    parsed = _kea(content)
    _kea_accepts(content)

    blocks = {b["name"]: {s["subnet"]: s for s in b["subnet4"]}
              for b in parsed["Dhcp4"]["shared-networks"]}
    assert parsed["Dhcp4"].get("subnet4") == [], "every network here is grouped"
    assert set(blocks) == {"cluster-ipmi-remote", "edge-linksel"}, (
        f"the anchor must not merge a group spanning two relayed links: {sorted(blocks)}")

    wire = blocks["cluster-ipmi-remote"]
    assert set(wire) == {"10.141.0.0/16", "10.148.0.0/16", "10.150.0.0/16"}
    # the wire pair are told apart by class; the relayed member is gated on its relay
    classes = {c["name"]: c.get("test", "") for c in parsed["Dhcp4"]["client-classes"]}
    for prefix in ("10.141.0.0/16", "10.148.0.0/16"):
        assert all("client-class" in pool for pool in wire[prefix]["pools"]), prefix
    assert all(classes[pool["client-class"]].startswith("pkt4.giaddr == ")
               for pool in wire["10.150.0.0/16"]["pools"]), (
        "a relayed member's pool is gated on its relay, not on the udhcp class")
    _assert_no_open_pool_in_a_group(parsed["Dhcp4"])

    link = blocks["edge-linksel"]
    assert set(link) == {"10.170.35.0/24", "10.160.0.0/16"}
    assert link["10.170.35.0/24"]["pools"] == []
    assert all("client-class" in pool for pool in link["10.160.0.0/16"]["pools"]), (
        "a pool in an anchored block must be fenced")
    _assert_classes_resolve(parsed["Dhcp4"])


def _two_links_behind_one_relay():
    """One relay fronting two links, told apart only by their option-82.5 anchors."""
    _insert("network", name="rel1", network="198.51.100.0", subnet="24",
            network_ipv6="2001:db8:51::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin="198.51.100.10", dhcp_range_end="198.51.100.20",
            dhcp_range_begin_ipv6="2001:db8:51::10", dhcp_range_end_ipv6="2001:db8:51::20",
            nameserver_ip="10.141.0.1", shared=NETWORK, dhcp_relay="10.0.12.7,2001:db8:12::7",
            dhcp_link_subnet="203.0.113.0/26,2001:db8:a1::/64")
    _insert("network", name="rel2", network="100.66.0.0", subnet="24",
            network_ipv6="2001:db8:66::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin="100.66.0.10", dhcp_range_end="100.66.0.20",
            dhcp_range_begin_ipv6="2001:db8:66::10", dhcp_range_end_ipv6="2001:db8:66::20",
            nameserver_ip="10.141.0.1", shared=NETWORK, dhcp_relay="10.0.12.7,2001:db8:12::7",
            dhcp_link_subnet="203.0.113.64/26,2001:db8:a2::/64")


@pytest.mark.regression
@pytest.mark.parametrize("family,template,out", [("4", "templ_kea-dhcp4.cfg", "dhcpd.conf"),
                                                 ("6", "templ_kea-dhcp6.cfg", "dhcpd6.conf")])
def test_dhcp_kea_two_anchors_behind_one_relay_are_two_links(config_env, seeded, constant,
                                                             family, template, out):
    """In one shared network kea may allocate from any sibling the client is allowed, so a client
    whose anchor names the second link was served from the first. Each anchored link gets a block
    of its own, holding its anchor and its own network and nothing else."""
    from utils.config import Config

    _two_links_behind_one_relay()
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["TEMPLATE6"] = "templ_kea-dhcp6.cfg"
    constant["DHCP"]["TEMPLATE" if family == "4" else "TEMPLATE6"] = template
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, out), encoding="utf-8").read()
    parsed = _kea(content)[f"Dhcp{family}"]
    _kea_accepts(content, family)

    key = f"subnet{family}"
    blocks = {b["name"]: {s["subnet"] for s in b[key]} for b in parsed["shared-networks"]}
    expected = {"4": {"rel1-linksel": {"203.0.113.0/26", "198.51.100.0/24"},
                      "rel2-linksel": {"203.0.113.64/26", "100.66.0.0/24"}},
                "6": {"rel1-linksel": {"2001:db8:a1::/64", "2001:db8:51::/64"},
                      "rel2-linksel": {"2001:db8:a2::/64", "2001:db8:66::/64"}}}[family]
    assert blocks == expected
    _assert_classes_resolve(parsed)


@pytest.mark.regression
def test_dhcp_isc_ignores_the_keys_added_for_kea(config_env, seeded, constant):
    """The kea render needed pools and classes on the shared-group subnet bodies. ISC dhcpd takes
    both from POOLS and reads neither, so its output must not change - this is a Kea-only feature
    and older clusters keep the backend they have."""
    from utils.config import Config
    from utils.database import Database

    _full_cluster(Database())
    # the ISC backend is the fixture default; name it anyway so the test says what it is testing
    constant["DHCP"]["TEMPLATE"] = "templ_dhcpd.cfg"
    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()

    assert "shared-network" in content and "allow members of" in content
    assert f"range {RANGE_BEGIN} {RANGE_END}" in content
    for leaked in ("pool_class", "select_class", "carrier-class", "-pool-class",
                   "ignore-rai-link-selection", "10.170.35.0/24"):
        assert leaked not in content, (
            f"{leaked!r} reached the ISC configuration; the kea render's keys must stay invisible "
            f"to it, and link selection is not rendered on this backend at all")


def _alt_kernel_node(name, mac, netid, ip=None, ip6=None):
    """A node selecting the ALTERNATIVE iPXE kernel, with a single-family boot interface. (A node
    interface carrying both families renders only its v6 reservation -- if/elif in dhcp_config -- so
    each family is exercised on its own interface.)"""
    from utils.database import Database
    _insert("group", name=f"{name}grp")
    gid = Database().get_record(table="group", where=f'name="{name}grp"')[0]["id"]
    _insert("node", name=name, groupid=gid, ipxe_kernel="alternative")
    nid = Database().get_record(table="node", where=f'name="{name}"')[0]["id"]
    _insert("nodeinterface", nodeid=nid, interface="BOOTIF", macaddress=mac)
    ifid = Database().get_record(table="nodeinterface", where=f"nodeid={nid}")[0]["id"]
    _insert("ipaddress", ipaddress=ip, ipaddress_ipv6=ip6,
            tableref="nodeinterface", tablerefid=ifid, networkid=netid)


ALT_CLASS = '"client-classes": [ "ipxe-kernel-alternative" ]'


@pytest.mark.regression
def test_alternative_ipxe_kernel_across_network_topologies(config_env, constant):
    """TRIX-1921: the alternative iPXE kernel (luna_snponly.efi) is selected per node by the
    ipxe-kernel-alternative client-class on that node's DHCP reservation. That class must survive in
    ALL THREE boot topologies -- a regular network, a relayed (dhcp_relay) shared network, and a
    relay + option-82.5 link-selection (dhcp_link_subnet) network -- in both address families.

    The link-selection column of this matrix was the regression: a link-sel network lives only in
    the link-sel render bucket, but the two node reservation-nextserver calls omitted that bucket
    (while the switch calls passed it), so a link-sel node's reservation lost its next-server and its
    ipxe_kernel class and silently booted the DEFAULT luna_ipxe.efi -- with a config kea still
    accepts. The matrix pins every topology x family so the class cannot silently drop from any one
    of them; the switch reservation in the link-sel net is the device-type parity anchor."""
    from utils.config import Config
    from utils.database import Database

    _insert("cluster", name="mycluster", nameserver_ip="10.141.0.1", ntp_server="10.141.0.1")
    # (1) REGULAR: the boot network itself, controller present -> serves next-server directly.
    _insert("network", name="cluster", network="10.141.0.0", subnet="16",
            network_ipv6="2001:db8:141::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin="10.141.10.1", dhcp_range_end="10.141.10.254",
            dhcp_range_begin_ipv6="2001:db8:141::10", dhcp_range_end_ipv6="2001:db8:141::ff",
            nameserver_ip="10.141.0.1", nameserver_ip_ipv6="2001:db8:141::1",
            ntp_server="10.141.0.1", zone="cluster")
    _insert("controller", hostname="controller", beacon=1, clusterid=1)
    ctrlid = Database().get_record(table="controller", where='hostname="controller"')[0]["id"]
    clnet = Database().get_record(table="network", where='name="cluster"')[0]["id"]
    _insert("ipaddress", ipaddress="10.141.255.254", ipaddress_ipv6="2001:db8:141::fe",
            tableref="controller", tablerefid=ctrlid, networkid=clnet)
    _alt_kernel_node("regn4", "aa:bb:cc:00:00:a1", clnet, ip="10.141.0.50")
    _alt_kernel_node("regn6", "aa:bb:cc:00:00:a6", clnet, ip6="2001:db8:141::50")

    # (2) RELAY: shared + dhcp_relay. gateway is the off-link route that lets next-server be served.
    _insert("network", name="relayed", network="10.150.0.0", subnet="16",
            network_ipv6="2001:db8:150::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin="10.150.10.1", dhcp_range_end="10.150.10.254", gateway="10.150.0.1",
            dhcp_range_begin_ipv6="2001:db8:150::10", dhcp_range_end_ipv6="2001:db8:150::ff",
            gateway_ipv6="2001:db8:150::1", nameserver_ip="10.141.0.1",
            nameserver_ip_ipv6="2001:db8:150::1", ntp_server="10.141.0.1", zone="relayed",
            shared=NETWORK, dhcp_relay="10.150.0.1,2001:db8:150::1")
    rid = Database().get_record(table="network", where='name="relayed"')[0]["id"]
    _alt_kernel_node("relayn4", "aa:bb:cc:00:00:b1", rid, ip="10.150.10.50")
    _alt_kernel_node("relayn6", "aa:bb:cc:00:00:b6", rid, ip6="2001:db8:150::50")

    # (3) RELAY + LINK (82.5): shared + dhcp_relay + dhcp_link_subnet -- the regressed column.
    _insert("network", name="linksel", network="10.160.0.0", subnet="16",
            network_ipv6="2001:db8:160::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin="10.160.10.1", dhcp_range_end="10.160.10.254", gateway="10.160.0.1",
            dhcp_range_begin_ipv6="2001:db8:160::10", dhcp_range_end_ipv6="2001:db8:160::ff",
            gateway_ipv6="2001:db8:160::1", nameserver_ip="10.141.0.1",
            nameserver_ip_ipv6="2001:db8:160::1", ntp_server="10.141.0.1", zone="linksel",
            shared=NETWORK, dhcp_relay="10.160.0.1,2001:db8:160::1",
            dhcp_link_subnet="10.170.35.0/24,2001:db8:170::/64")
    lid = Database().get_record(table="network", where='name="linksel"')[0]["id"]
    _alt_kernel_node("linkn4", "aa:bb:cc:00:00:c1", lid, ip="10.160.10.50")
    _alt_kernel_node("linkn6", "aa:bb:cc:00:00:c6", lid, ip6="2001:db8:160::50")
    # device-type parity anchor: a netboot switch in the same link-sel segment.
    _insert("switch", name="linksw", netboot=1, ostype="cumulus", default_url="http://edge")
    swid = Database().get_record(table="switch", where='name="linksw"')[0]["id"]
    _insert("switchinterface", switchid=swid, interface="eth0", macaddress="aa:bb:cc:00:00:c2", mgmt=1)
    swifid = Database().get_record(table="switchinterface", where=f"switchid={swid}")[0]["id"]
    _insert("ipaddress", ipaddress="10.160.10.6", tableref="switchinterface",
            tablerefid=swifid, networkid=lid)

    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["TEMPLATE6"] = "templ_kea-dhcp6.cfg"
    assert Config().dhcp_overwrite() is True
    v4 = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()
    v6 = open(os.path.join(config_env, "dhcpd6.conf"), encoding="utf-8").read()

    def reservation(content, mac):
        import re
        m = re.search(r'"hw-address": "' + mac + r'".*?\}', content, re.S)
        return m.group(0) if m else ""

    # every topology x family keeps the alternative-kernel class on its node reservation
    for mac in ("aa:bb:cc:00:00:a1", "aa:bb:cc:00:00:b1", "aa:bb:cc:00:00:c1"):   # v4 reg/relay/link
        assert ALT_CLASS in reservation(v4, mac), f"v4 {mac} lost its alternative-kernel class"
    for mac in ("aa:bb:cc:00:00:a6", "aa:bb:cc:00:00:b6", "aa:bb:cc:00:00:c6"):   # v6 reg/relay/link
        assert ALT_CLASS in reservation(v6, mac), f"v6 {mac} lost its alternative-kernel class"
    # exactly the six node reservations carry it -- no over-emission at subnet/global scope
    assert v4.count(ALT_CLASS) == 3 and v6.count(ALT_CLASS) == 3
    # switch reservation in the link-sel net keeps its ZTP boot-file-name (parity anchor)
    assert '"hw-address": "aa:bb:cc:00:00:c2"' in v4 and "boot/switch/linksw" in v4
    # the richest fixture in the suite - dual-stack, three topologies in one group, both anchors,
    # nodes and a switch - so it is where both families are put in front of kea's own parser
    _kea_accepts(v4)
    _kea_accepts(v6, "6")
    _assert_classes_resolve(_kea(v4)["Dhcp4"])
    _assert_classes_resolve(_kea(v6)["Dhcp6"])


@pytest.mark.regression
def test_dhcp_kea_ntp_v4_emitted_only_for_ipv4(config_env, seeded, constant):
    """TRIX-1939: dhcp4 ntp-servers (option 42) is emitted only for an IPv4 ntp_server. A network
    whose ntp_server is an IPv6 address or a host name must not emit it -- that value fails the
    whole subnet4 element in kea."""
    from utils.config import Config

    # seeded 'cluster' has an IPv4 ntp_server (emitted). Add one IPv6-ntp and one host-name-ntp net.
    _insert("network", name="n6", network="10.161.0.0", subnet="255.255.0.0", dhcp=1,
            dhcp_range_begin="10.161.10.1", dhcp_range_end="10.161.10.254",
            nameserver_ip="10.141.0.1", ntp_server="2001:db8::9", zone="n6")
    _insert("network", name="nf", network="10.162.0.0", subnet="255.255.0.0", dhcp=1,
            dhcp_range_begin="10.162.10.1", dhcp_range_end="10.162.10.254",
            nameserver_ip="10.141.0.1", ntp_server="ntp.example.org", zone="nf")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd.conf"), encoding="utf-8").read()

    # three DHCP networks, three ntp_server values, but only the IPv4 one may emit ntp-servers
    assert content.count('"ntp-servers"') == 1


@pytest.mark.regression
def test_dhcp_kea_ntp_v6_srv_addr_and_srv_fqdn(config_env, seeded, constant):
    """TRIX-1939: dhcp6 carries an IPv6 ntp_server as the srv-addr sub-option and a host name as
    the srv-fqdn sub-option of option 56 (RFC 5908); an IPv4 value is dropped."""
    from utils.config import Config

    _insert("network", name="v6addr", network="10.163.0.0", subnet="255.255.0.0",
            network_ipv6="2001:db8:163::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin_ipv6="2001:db8:163::10", dhcp_range_end_ipv6="2001:db8:163::ff",
            nameserver_ip="10.141.0.1", ntp_server="2001:db8::9", zone="v6addr")
    _insert("network", name="v6fqdn", network="10.164.0.0", subnet="255.255.0.0",
            network_ipv6="2001:db8:164::", subnet_ipv6="64", dhcp=1,
            dhcp_range_begin_ipv6="2001:db8:164::10", dhcp_range_end_ipv6="2001:db8:164::ff",
            nameserver_ip="10.141.0.1", ntp_server="ntp.example.org", zone="v6fqdn")
    constant["DHCP"]["TEMPLATE"] = "templ_kea-dhcp4.cfg"
    constant["DHCP"]["TEMPLATE6"] = "templ_kea-dhcp6.cfg"

    assert Config().dhcp_overwrite() is True
    content = open(os.path.join(config_env, "dhcpd6.conf"), encoding="utf-8").read()

    assert '"space": "ntp-server"' in content                 # the sub-option definitions exist
    assert '"name": "ntp-server-srv-addr"' in content         # IPv6 address -> srv-addr
    assert '"name": "ntp-server-srv-fqdn"' in content         # host name -> srv-fqdn
    # the old plain-address form (rejected by kea 3.0) must be gone
    assert '"name": "ntp-server", "csv-format"' not in content


@pytest.mark.regression
def test_dns_configure_renders_zone_and_named_conf(config_env, seeded):
    from utils.config import Config

    assert Config().dns_configure() is True

    assert os.path.exists(os.path.join(config_env, "named.conf"))
    assert os.path.exists(os.path.join(config_env, "named.luna.zones"))

    zone_file = os.path.join(config_env, f"{NETWORK}.luna.zone")
    assert os.path.exists(zone_file)
    zone = open(zone_file, encoding="utf-8").read()

    # A records for controller and node (serial is a timestamp -> not asserted)
    assert "SOA" in zone
    assert "controller.cluster." in zone
    assert f"node001                    IN A {NODE_IP}" in zone
    assert f"controller                    IN A {CONTROLLER_IP}" in zone


@pytest.mark.regression
def test_an_ipv6_host_on_a_network_without_an_ipv6_prefix_does_not_break_the_build(config_env, seeded, caplog):
    """TRIX-2249: the reverse pointer needs the network's IPv6 prefix; without one the build
    used to raise per host, caught and logged as an error on every rebuild. The forward
    record still renders and the error is gone; a warning names the host instead."""
    import logging
    from utils.config import Config
    from utils.database import Database
    Database().update("ipaddress", [{"column": "ipaddress_ipv6", "value": "fd00:141::5"}],
                      [{"column": "ipaddress", "value": NODE_IP}])
    with caplog.at_level(logging.WARNING, logger='luna2-daemon'):
        assert Config().dns_configure() is True
    zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"), encoding="utf-8").read()
    assert "node001                    IN AAAA fd00:141::5" in zone
    assert "creating DNS zone encountered problems" not in caplog.text
    assert "no IPv6 prefix, no PTR" in caplog.text


@pytest.mark.regression
def test_an_ipv6_only_network_builds_its_zones_without_an_ipv4_prefix(config_env, seeded, caplog):
    """A network may carry only IPv6. Its hosts have no IPv4 address, so the IPv4 branch is
    never entered, and the IPv6 reverse zone comes from the network's IPv6 prefix."""
    import logging
    from utils.config import Config
    from utils.database import Database
    _insert("network", name="v6only", network_ipv6="fd00:6::", subnet_ipv6="64", zone="v6only")
    netid = Database().get_record(table="network", where='name="v6only"')[0]["id"]
    nid = Database().get_record(table="node", where='name="node001"')[0]["id"]
    _insert("nodeinterface", nodeid=nid, interface="ib0")
    ifid = Database().get_record(table="nodeinterface", where=f'nodeid={nid} AND interface="ib0"')[0]["id"]
    _insert("ipaddress", ipaddress_ipv6="fd00:6::10", tableref="nodeinterface", tablerefid=ifid, networkid=netid)
    with caplog.at_level(logging.WARNING, logger='luna2-daemon'):
        assert Config().dns_configure() is True
    zone = open(os.path.join(config_env, "v6only.luna.zone"), encoding="utf-8").read()
    assert "node001                    IN AAAA fd00:6::10" in zone
    reverse = [f for f in os.listdir(config_env) if f.endswith("ip6.arpa.luna.zone")]
    assert reverse, "the IPv6 reverse zone for the prefix is rendered"
    assert "creating DNS zone encountered problems" not in caplog.text
    assert "no IPv6 prefix" not in caplog.text


@pytest.mark.regression
def test_dns_round_robin_name_renders_one_record_per_address(config_env, seeded):
    """TRIX-2097: a DNS entry name with several addresses gives one A line per address; a
    name-keyed record would keep only the last one."""
    from utils.config import Config
    _insert("dns", host="svc", ipaddress="10.141.1.1", networkid=seeded["netid"])
    _insert("dns", host="svc", ipaddress="10.141.1.2", networkid=seeded["netid"])
    assert Config().dns_configure() is True
    zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"), encoding="utf-8").read()
    assert "svc                    IN A 10.141.1.1" in zone
    assert "svc                    IN A 10.141.1.2" in zone


@pytest.mark.regression
def test_dns_switch_interfaces_resolve_as_switch_dash_interface(config_env, seeded):
    """A switch's own IP keeps its bare <switch> name; each switch interface with an IP on a
    network resolves as <switch>-<interface> (so interfaces on the same zone do not collide);
    a mac-only interface with no network is absent from DNS."""
    from utils.config import Config
    from utils.database import Database

    netid = seeded["netid"]
    _insert("switch", name="nvsw01", netboot=1)
    swid = Database().get_record(table="switch", where='name="nvsw01"')[0]["id"]
    _insert("ipaddress", ipaddress="10.141.0.20", tableref="switch", tablerefid=swid, networkid=netid)
    _insert("switchinterface", switchid=swid, interface="eth1", macaddress="aa:bb:cc:00:00:e1")
    eth1id = Database().get_record(table="switchinterface",
                                   where=f'switchid={swid} AND interface="eth1"')[0]["id"]
    _insert("ipaddress", ipaddress="10.141.0.21", tableref="switchinterface",
            tablerefid=eth1id, networkid=netid)
    # mac-only interface: no ipaddress row, so no network/zone -> must not reach DNS
    _insert("switchinterface", switchid=swid, interface="mgmtonly", macaddress="aa:bb:cc:00:00:e2")

    assert Config().dns_configure() is True
    zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"), encoding="utf-8").read()

    def a_record(name, ip):
        return any(parts and parts[0] == name and "A" in parts and ip in parts
                   for parts in (line.split() for line in zone.splitlines()))

    assert a_record("nvsw01", "10.141.0.20")           # primary keeps bare name
    assert a_record("nvsw01-eth1", "10.141.0.21")      # interface suffixed, distinct
    # mac-only interface is silently and correctly skipped (no zone to live in)
    first_labels = {line.split()[0] for line in zone.splitlines() if line.split()}
    assert "mgmtonly" not in first_labels
    assert "nvsw01-mgmtonly" not in first_labels
    # reverse PTR carries the same distinct names
    rev = open(os.path.join(config_env, "0.141.10.in-addr.arpa.luna.zone"), encoding="utf-8").read()
    assert "nvsw01-eth1.cluster." in rev


@pytest.mark.regression
def test_get_dhcp_range_ips_from_network(config_env, seeded):
    from utils.config import Config

    ips = Config().get_dhcp_range_ips_from_network(NETWORK)
    assert len(ips) == 254
    assert ips[0] == RANGE_BEGIN
    assert ips[-1] == RANGE_END


@pytest.mark.regression
def test_get_all_occupied_ips_from_network(config_env, seeded):
    from utils.config import Config

    ips = Config().get_all_occupied_ips_from_network(NETWORK)
    # 254 range IPs + the controller and node addresses assigned in this network
    # + the network's own nameserver and NTP server, the same address here, once for each
    # (TRIX-2237): auto-assignment must skip what the network keeps for itself
    assert len(ips) == 258
    assert NODE_IP in ips
    assert CONTROLLER_IP in ips
    assert ips.count("10.141.0.1") == 2


# --- TRIX-1946: a per-network zone publishes the controller's address ON that network ---

IB_NETWORK = "ib"
IB_CIDR = "10.139.0.0"
IB_CONTROLLER_IP = "10.139.1.102"


@pytest.fixture
def two_networks(seeded):
    """The layout from the report: a cluster network and an InfiniBand one."""
    from utils.database import Database
    _insert("network", name=IB_NETWORK, network=IB_CIDR, subnet="16", zone=IB_NETWORK)
    return dict(seeded,
                ibid=Database().get_record(table="network", where=f'name="{IB_NETWORK}"')[0]["id"])


def _pretend_nics(monkeypatch, addresses):
    """
    This machine's addresses, as the shared walk would report them.

    Stubbed at local_addresses rather than at netifaces, because that is the seam
    every caller now goes through - and a test that stubbed netifaces would keep
    passing if somebody added a second walk beside it.
    """
    from utils.helper import Helper
    Helper.address_cache.clear()
    monkeypatch.setattr(Helper, 'local_addresses', lambda self: list(addresses))


@pytest.mark.regression
def test_the_infiniband_zone_publishes_the_infiniband_address(config_env, two_networks,
                                                              monkeypatch):
    """
    The bug: every zone carried the controller's stored address, which is always the
    cluster one, so an InfiniBand lookup answered with an ethernet address.
    """
    from utils.config import Config

    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', CONTROLLER_IP),
                                ('ipv4', 'ibp129s0', IB_CONTROLLER_IP)])
    assert Config().dns_configure() is True

    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    assert f"controller                    IN A {IB_CONTROLLER_IP}" in ib_zone
    assert CONTROLLER_IP not in ib_zone

    # and the cluster zone is unchanged by any of it
    cluster_zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"),
                        encoding="utf-8").read()
    assert f"controller                    IN A {CONTROLLER_IP}" in cluster_zone


@pytest.mark.regression
def test_a_network_the_controller_is_not_on_still_resolves_to_it(config_env, two_networks,
                                                                 monkeypatch):
    """
    Falling back to the stored address is the existing behaviour and stays: the
    controller is still reachable there, just not on that network.
    """
    from utils.config import Config

    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', CONTROLLER_IP)])
    assert Config().dns_configure() is True

    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    assert f"controller                    IN A {CONTROLLER_IP}" in ib_zone


@pytest.mark.regression
def test_every_address_on_that_network_is_published(config_env, two_networks, monkeypatch):
    """
    An interface on the active controller carries its own address and the floating
    one, and nothing local says which is which. Both answer for the controller, so
    both are published rather than one being guessed at.
    """
    from utils.config import Config

    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', CONTROLLER_IP),
                                ('ipv4', 'ibp129s0', IB_CONTROLLER_IP),
                                ('ipv4', 'ibp129s0', '10.139.1.199')])
    assert Config().dns_configure() is True

    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    published = [line.split()[-1] for line in ib_zone.splitlines()
                 if line.startswith('controller ')]
    assert sorted(published) == [IB_CONTROLLER_IP, '10.139.1.199']


@pytest.mark.regression
def test_the_passive_controller_publishes_what_it_can_see(config_env, two_networks,
                                                          monkeypatch):
    """
    A zone is built from what this machine can see and nothing is asked of the
    other controller - which is what makes it work when that one is down. The
    passive holds a single address on the network and publishes that.
    """
    from utils.config import Config

    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', '10.141.255.253'),
                                ('ipv4', 'ibp129s0', '10.139.1.103')])
    assert Config().dns_configure() is True

    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    assert "controller                    IN A 10.139.1.103" in ib_zone


@pytest.mark.regression
def test_a_dns_entry_named_after_the_controller_replaces_what_was_discovered(
        config_env, two_networks, monkeypatch):
    """
    The engineer's override. It has to be the ONLY record, not one more beside the
    discovered ones - a name answering with both an override and the address it was
    meant to replace is not an override.
    """
    from utils.config import Config

    _insert("dns", host="controller", ipaddress="10.139.9.9",
            networkid=two_networks["ibid"])
    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', CONTROLLER_IP),
                                ('ipv4', 'ibp129s0', IB_CONTROLLER_IP),
                                ('ipv4', 'ibp129s0', '10.139.1.199')])
    assert Config().dns_configure() is True

    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    published = [line.split()[-1] for line in ib_zone.splitlines()
                 if line.startswith('controller ')]
    assert published == ['10.139.9.9']

    # and only for the zone it was written for
    cluster_zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"),
                        encoding="utf-8").read()
    assert f"controller                    IN A {CONTROLLER_IP}" in cluster_zone


@pytest.mark.regression
def test_a_network_with_a_stored_controller_address_is_left_exactly_alone(
        config_env, two_networks, monkeypatch):
    """
    The cluster zone must not move. A node is handed this name while it boots, and
    the interface carrying the stored floating address also carries the
    controller's own - so discovering here would turn one record into two and hand
    some fraction of a booting cluster the wrong one. Discovery is only for the
    zones that had no answer of their own.
    """
    from utils.config import Config

    _pretend_nics(monkeypatch, [('ipv4', 'enp2s0f0np0', CONTROLLER_IP),
                                ('ipv4', 'enp2s0f0np0', '10.141.255.252'),
                                ('ipv4', 'ibp129s0', IB_CONTROLLER_IP)])
    assert Config().dns_configure() is True

    cluster_zone = open(os.path.join(config_env, f"{NETWORK}.luna.zone"),
                        encoding="utf-8").read()
    published = [line.split()[-1] for line in cluster_zone.splitlines()
                 if line.startswith('controller ')]
    assert published == [CONTROLLER_IP], 'the cluster zone gained or lost a record'

    # while the network that never had a stored address of its own is fixed
    ib_zone = open(os.path.join(config_env, f"{IB_NETWORK}.luna.zone"),
                   encoding="utf-8").read()
    assert f"controller                    IN A {IB_CONTROLLER_IP}" in ib_zone


def _dnssec_directives(named_conf):
    """The dnssec lines BIND will read: the commented examples in the template are not them."""
    return [line.strip() for line in open(named_conf, encoding="utf-8")
            if line.strip().startswith("dnssec-")]


@pytest.mark.regression
@pytest.mark.parametrize("legacy, enable, validation, expected", [
    # unset, whether it is stored NULL or as the empty string an older daemon wrote, renders nothing
    (0, None, None, []),
    (0, "", "", []),
    (1, "", "", []),
    (1, 1, "", ["dnssec-enable yes;"]),
    # a value that was set renders as set
    (0, None, 0, ["dnssec-validation no;"]),
    (0, None, 1, ["dnssec-validation yes;"]),
    (0, 1, 1, ["dnssec-validation yes;"]),
    (1, 0, 1, ["dnssec-enable no;"]),
    (1, 1, 1, ["dnssec-enable yes;", "dnssec-validation yes;"]),
    (1, 1, 0, ["dnssec-enable yes;", "dnssec-validation no;"]),
])
def test_dns_renders_dnssec_only_as_set(config_env, seeded, legacy, enable, validation, expected):
    """TRIX-2230: named.conf carries a dnssec directive only for a value that was set, the same
    reading luna cluster show gives it."""
    from utils.config import Config
    from utils.database import Database

    Database().update("cluster", [{"column": "bind_legacy", "value": legacy},
                                  {"column": "dnssec_enable", "value": enable},
                                  {"column": "dnssec_validation", "value": validation}],
                      [{"column": "name", "value": "mycluster"}])
    assert Config().dns_configure() is True
    assert _dnssec_directives(os.path.join(config_env, "named.conf")) == expected


# ── one node, several interfaces on one network (TRIX-2054) ─────────────────

SECOND_MAC = "aa:bb:cc:dd:ee:01"
BACKENDS = [("isc", "4"), ("isc", "6"), ("kea", "4"), ("kea", "6")]


def _node(name, group="compute", **columns):
    from utils.database import Database
    gid = Database().get_record(table="group", where=f'name="{group}"')[0]["id"]
    _insert("node", name=name, groupid=gid, **columns)


def _interface(node, interface, host, netid, family="4", mac=None, **columns):
    """Add an interface with host number `host` on the seeded network, in one family."""
    from utils.database import Database
    nid = Database().get_record(table="node", where=f'name="{node}"')[0]["id"]
    _insert("nodeinterface", nodeid=nid, interface=interface, macaddress=mac)
    ifid = Database().get_record(table="nodeinterface",
                                 where=f'nodeid={nid} AND interface="{interface}"')[0]["id"]
    address = ({"ipaddress": f"10.141.0.{host}"} if family == "4"
               else {"ipaddress_ipv6": f"2001:db8:141::{host}"})
    _insert("ipaddress", tableref="nodeinterface", tablerefid=ifid, networkid=netid,
            **address, **columns)
    return next(iter(address.values()))


def _family(family):
    """Put the seeded network and its node in the family under test; returns the node's address."""
    from utils.database import Database
    if family == "4":
        return NODE_IP
    _dualstack(Database(), NETWORK)
    Database().update("ipaddress", [{"column": "ipaddress_ipv6", "value": "2001:db8:141::5"}],
                      [{"column": "ipaddress", "value": NODE_IP}])
    return "2001:db8:141::5"


def _reservations(config_env, constant, backend, family):
    """Render the DHCP files; returns the file of this family and its (name, mac, address) rows."""
    import re
    from utils.config import Config
    names = {"isc": ("templ_dhcpd.cfg", "templ_dhcpd6.cfg"),
             "kea": ("templ_kea-dhcp4.cfg", "templ_kea-dhcp6.cfg")}[backend]
    constant["DHCP"]["TEMPLATE"], constant["DHCP"]["TEMPLATE6"] = names
    assert Config().dhcp_overwrite() is True
    out = "dhcpd.conf" if family == "4" else "dhcpd6.conf"
    content = open(os.path.join(config_env, out), encoding="utf-8").read()
    if backend == "isc":
        rows = re.findall(r"host (\S+)\.[^.\s]+ \{\s*hardware ethernet (\S+);\s*"
                          r"fixed-address6? (\S+);", content)
    else:
        rows = []
        def _walk(item):
            if isinstance(item, dict):
                if "hw-address" in item:
                    rows.append((item["hostname"], item["hw-address"],
                                 item.get("ip-address") or item["ip-addresses"][0]))
                item = list(item.values())
            if isinstance(item, list):
                for child in item:
                    _walk(child)
        _walk(_kea(content))
    return content, sorted(rows)


def _server_accepts(content, backend, family, tmp_path):
    """The DHCP server's own parser over the render; skipped, never faked, without the binary."""
    import shutil
    binary = shutil.which({"isc": "dhcpd", "kea": f"kea-dhcp{family}"}[backend])
    if not binary:
        pytest.skip(f"no {backend} DHCPv{family} server installed")
    path = str(tmp_path / "validate.conf")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    command = {"isc": [binary, f"-{family}", "-t", "-cf", path], "kea": [binary, "-t", path]}[backend]
    done = _REAL_RUN(command, capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


def _zone_accepts(zone, path):
    import shutil
    binary = shutil.which("named-checkzone")
    if not binary:
        pytest.skip("named-checkzone not installed")
    done = _REAL_RUN([binary, zone, path], capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


def _zone_records(path):
    """{(label, type): [value, ...]} as the zone file states them."""
    records = {}
    for line in open(path, encoding="utf-8").read().splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[1] == "IN" and parts[2] in ("A", "AAAA", "PTR"):
            records.setdefault((parts[0], parts[2]), []).append(parts[3])
    return records


@pytest.mark.regression
def test_the_dhcp_validators_refuse_two_hosts_of_one_name(tmp_path):
    """The checks below rest on the real parser saying no; a stubbed run would accept anything."""
    host = "host node001.cluster { hardware ethernet aa:bb:cc:dd:ee:%02d; }\n"
    accepted, output = _server_accepts(host % 1 + host % 2, "isc", "4", tmp_path)
    assert not accepted and "already exists" in output


@pytest.mark.regression
@pytest.mark.parametrize("backend,family", BACKENDS)
@pytest.mark.parametrize("bootif_first", [True, False])
def test_dhcp_second_interface_on_a_network_gets_its_own_name(config_env, seeded, constant, tmp_path,
                                                              backend, family, bootif_first):
    """Two interfaces of one node on one network: the provisioning one keeps <node>, the other
    is <node>-<interface>, whichever row comes first. dhcpd refuses two hosts of one name."""
    _family(family)
    _node("node002")
    order = [("BOOTIF", 12, NODE_MAC[:-2] + "12"), ("eth1", 13, NODE_MAC[:-2] + "13")]
    for interface, host, mac in order if bootif_first else reversed(order):
        _interface("node002", interface, host, seeded["netid"], family, mac=mac)
    content, rows = _reservations(config_env, constant, backend, family)
    names = {mac: name for name, mac, _ in rows}
    assert names == {NODE_MAC: "node001", NODE_MAC[:-2] + "12": "node002",
                     NODE_MAC[:-2] + "13": "node002-eth1"}
    accepted, output = _server_accepts(content, backend, family, tmp_path)
    assert accepted, output


@pytest.mark.regression
@pytest.mark.parametrize("backend,family", BACKENDS)
def test_dhcp_provisioning_interface_is_the_node_setting_then_the_group_then_bootif(
        config_env, seeded, constant, tmp_path, backend, family):
    """The bare name goes to the provisioning interface as boot resolves it; where none of the
    interfaces on the network is that one, every one of them carries its interface."""
    _family(family)
    _insert("group", name="storage", provision_interface="eth0")
    _node("bygroup", group="storage")
    _node("bynode", group="storage", provision_interface="eth2")
    _node("neither")
    macs = {}
    for number, (node, interface) in enumerate([("bygroup", "eth0"), ("bygroup", "BOOTIF"),
                                                ("bynode", "eth0"), ("bynode", "eth2"),
                                                ("neither", "eth1"), ("neither", "eth2")]):
        mac = f"aa:bb:cc:00:01:{number:02d}"
        _interface(node, interface, 20 + number, seeded["netid"], family, mac=mac)
        macs[mac] = (node, interface)
    content, rows = _reservations(config_env, constant, backend, family)
    names = {macs[mac]: name for name, mac, _ in rows if mac in macs}
    assert names == {("bygroup", "eth0"): "bygroup", ("bygroup", "BOOTIF"): "bygroup-bootif",
                     ("bynode", "eth0"): "bynode-eth0", ("bynode", "eth2"): "bynode",
                     ("neither", "eth1"): "neither-eth1", ("neither", "eth2"): "neither-eth2"}
    accepted, output = _server_accepts(content, backend, family, tmp_path)
    assert accepted, output


@pytest.mark.regression
@pytest.mark.parametrize("backend,family", BACKENDS)
def test_dhcp_interface_part_of_a_name_is_lower_case_letters_digits_and_dashes(
        config_env, seeded, constant, tmp_path, backend, family):
    """An interface name may hold a colon, a dot and capitals; dhcpd refuses a colon in a host
    name, so the interface part is reduced before it is used."""
    _family(family)
    _interface("node001", "ib0:1", 30, seeded["netid"], family, mac="aa:bb:cc:00:02:01")
    _interface("node001", "Eth0.100", 31, seeded["netid"], family, mac="aa:bb:cc:00:02:02")
    content, rows = _reservations(config_env, constant, backend, family)
    assert sorted(name for name, _, _ in rows) == ["node001", "node001-eth0-100", "node001-ib0-1"]
    accepted, output = _server_accepts(content, backend, family, tmp_path)
    assert accepted, output


@pytest.mark.regression
@pytest.mark.parametrize("backend,family", BACKENDS)
def test_dhcp_and_dns_keep_the_node_name_where_one_reservation_carries_it(
        config_env, seeded, constant, tmp_path, backend, family):
    """A file dhcpd accepts today must not change. One reservation per node and network keeps
    <node>, also on a non-provisioning interface, with an interface on another network, and
    beside interfaces that get no reservation: no MAC, no address, or served from the pool."""
    from utils.database import Database
    address = _family(family)
    _insert("network", name="ipmi", network="10.148.0.0", subnet="16", dhcp=1,
            dhcp_range_begin="10.148.10.1", dhcp_range_end="10.148.10.254", zone="ipmi")
    ipmi = Database().get_record(table="network", where='name="ipmi"')[0]["id"]
    nid = Database().get_record(table="node", where='name="node001"')[0]["id"]
    _insert("nodeinterface", nodeid=nid, interface="BMC", macaddress="aa:bb:cc:00:03:01")
    bmc = Database().get_record(table="nodeinterface", where='interface="BMC"')[0]["id"]
    _insert("ipaddress", ipaddress="10.148.0.5", tableref="nodeinterface", tablerefid=bmc,
            networkid=ipmi)
    _interface("node001", "bond0", 40, seeded["netid"], family)
    _node("node002")
    _interface("node002", "BOOTIF", 41, seeded["netid"], family)
    eth1 = _interface("node002", "eth1", 42, seeded["netid"], family, mac="aa:bb:cc:00:03:02")

    from utils.config import Config
    assert Config().dns_configure() is True
    labels = {label for label, _ in _zone_records(os.path.join(config_env, f"{NETWORK}.luna.zone"))}
    assert labels == {"controller", "node001", "node002"}
    assert _zone_records(os.path.join(config_env, "ipmi.luna.zone"))[("node001", "A")] == ["10.148.0.5"]

    _insert("nodeinterface", nodeid=nid, interface="eth9", macaddress="aa:bb:cc:00:03:03")
    eth9 = Database().get_record(table="nodeinterface", where='interface="eth9"')[0]["id"]
    _insert("ipaddress", tableref="nodeinterface", tablerefid=eth9, networkid=seeded["netid"],
            dhcp=1)
    content, rows = _reservations(config_env, constant, backend, family)
    bmc_row = [("node001", "aa:bb:cc:00:03:01", "10.148.0.5")] if family == "4" else []
    assert rows == sorted([("node001", NODE_MAC, address), ("node002", "aa:bb:cc:00:03:02", eth1)]
                          + bmc_row)
    accepted, output = _server_accepts(content, backend, family, tmp_path)
    assert accepted, output


@pytest.mark.regression
@pytest.mark.parametrize("family", ["4", "6"])
def test_dns_second_interface_on_a_network_gets_its_own_records(config_env, seeded, family):
    """<node>.<network> is the provisioning interface, whichever row comes last, and the other
    interface resolves as <node>-<interface>, forward and reverse."""
    from utils.config import Config
    address = _family(family)
    _node("node002")
    eth1 = _interface("node002", "eth1", 13, seeded["netid"], family, mac=SECOND_MAC)
    bootif = _interface("node002", "BOOTIF", 12, seeded["netid"], family, mac=NODE_MAC[:-2] + "12")
    second = _interface("node001", "eth1", 6, seeded["netid"], family, mac=NODE_MAC[:-2] + "06")
    assert Config().dns_configure() is True

    kind = "A" if family == "4" else "AAAA"
    forward_file = os.path.join(config_env, f"{NETWORK}.luna.zone")
    forward = {key: value for key, value in _zone_records(forward_file).items() if key[1] == kind}
    assert forward == {("node001", kind): [address], ("node001-eth1", kind): [second],
                       ("node002", kind): [bootif], ("node002-eth1", kind): [eth1],
                       **({("controller", kind): forward[("controller", kind)]})}
    accepted, output = _zone_accepts(f"luna.{NETWORK}", forward_file)
    assert accepted, output

    reverse_zone = "0.141.10.in-addr.arpa" if family == "4" else "0.0.0.0.1.4.1.0.8.b.d.0.1.0.0.2.ip6.arpa"
    reverse_file = os.path.join(config_env, f"{reverse_zone}.luna.zone")
    pointers = sorted(value for (_, rtype), values in _zone_records(reverse_file).items()
                      if rtype == "PTR" for value in values if not value.startswith("controller"))
    assert pointers == ["node001-eth1.cluster.", "node001.cluster.",
                        "node002-eth1.cluster.", "node002.cluster."]
    accepted, output = _zone_accepts(f"luna.{reverse_zone}", reverse_file)
    assert accepted, output


@pytest.mark.regression
@pytest.mark.parametrize("backend,family", BACKENDS)
def test_dhcp_and_dns_give_an_interface_the_same_name(config_env, seeded, constant, backend, family):
    """The name a DHCP server hands an interface is the name its address resolves under."""
    from utils.config import Config
    _family(family)
    _insert("group", name="storage", provision_interface="eth0")
    _node("node002", group="storage")
    _interface("node001", "eth1", 6, seeded["netid"], family, mac=SECOND_MAC)
    _interface("node001", "bond0", 7, seeded["netid"], family)
    _interface("node002", "BOOTIF", 12, seeded["netid"], family, mac="aa:bb:cc:00:04:01")
    _interface("node002", "eth0", 13, seeded["netid"], family, mac="aa:bb:cc:00:04:02")
    _, rows = _reservations(config_env, constant, backend, family)
    assert len(rows) == 4
    assert Config().dns_configure() is True
    kind = "A" if family == "4" else "AAAA"
    resolves = {value: label
                for (label, rtype), values in
                _zone_records(os.path.join(config_env, f"{NETWORK}.luna.zone")).items()
                if rtype == kind for value in values}
    assert {address: resolves.get(address) for _, _, address in rows} == \
           {address: name for name, _, address in rows}
    assert "node001-bond0" in resolves.values()


@pytest.mark.regression
def test_dns_dynamic_update_carries_the_interface_name(config_env, seeded, monkeypatch):
    """On a network that hands nodes an address from the pool the records go out as dynamic
    updates, one per interface, under the same names as the zone file."""
    from utils.config import Config
    from utils.database import Database
    from utils.helper import Helper
    Database().update("network", [{"column": "dhcp_nodes_in_pool", "value": 1}],
                      [{"column": "name", "value": NETWORK}])
    _interface("node001", "eth1", 6, seeded["netid"], mac=SECOND_MAC)
    sent = []

    class _Dns:
        def nsupdate(self, host, ipaddress, **_):
            sent.append((host, ipaddress))
            return True, "ok"

    real_load = Helper.plugin_load
    monkeypatch.setattr(Helper, "plugin_load", lambda self, plugins, root, *levels, **kw:
                        _Dns if root == "hooks/config" and "dns" in levels
                        else real_load(self, plugins, root, *levels, **kw))
    assert Config().dns_configure() is True
    updates = [row for row in sent if row[0].startswith("node001")]
    assert sorted(updates) == [("node001-eth1.cluster", "10.141.0.6"), ("node001.cluster", NODE_IP)]


@pytest.mark.regression
def test_dhcp_reports_a_reservation_name_that_is_still_taken(config_env, seeded, constant, caplog):
    """A node that is really called <node>-<interface> still collides with that interface. The
    render is left alone and the log names the node and the interface, once."""
    import logging
    _interface("node001", "eth1", 6, seeded["netid"], mac=SECOND_MAC)
    with caplog.at_level(logging.ERROR, logger="luna2-daemon"):
        _, rows = _reservations(config_env, constant, "isc", "4")
    assert "already in use" not in caplog.text
    _node("node001-eth1")
    _interface("node001-eth1", "BOOTIF", 7, seeded["netid"], mac="aa:bb:cc:00:05:01")
    with caplog.at_level(logging.ERROR, logger="luna2-daemon"):
        _, rows = _reservations(config_env, constant, "isc", "4")
    reports = [record.getMessage() for record in caplog.records if "already in use" in record.getMessage()]
    assert len(reports) == 1
    assert "node node001-eth1 interface BOOTIF" in reports[0]
    assert sorted(name for name, _, _ in rows) == ["node001", "node001-eth1", "node001-eth1"]

