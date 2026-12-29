#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2023  ClusterVision Solutions b.v.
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
The database table layouts are listed below
supposedly both SQLite and MySQL compliant
"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'


DATABASE_LAYOUT_status = [
{"column": "id",                   "datatype": "INTEGER", "length": "10", "key": "PRIMARY", "keyadd": "autoincrement"},
{"column": "request_id",           "datatype": "TEXT"},
{"column": "remote_request_id",    "datatype": "TEXT"},
{"column": "remote_host",          "datatype": "VARCHAR", "length": "250"},
{"column": "username_initiator",   "datatype": "VARCHAR", "length": "250"},
{"column": "created",              "datatype": "NUMERIC"},
{"column": "read",                 "datatype": "INTEGER"},
{"column": "status",               "datatype": "INTEGER"},
{"column": "message",              "datatype": "TEXT"}]

DATABASE_LAYOUT_queue = [
{"column": "id",                   "datatype": "INTEGER", "length": "10", "key": "PRIMARY", "keyadd": "autoincrement"},
{"column": "request_id",           "datatype": "TEXT"},
{"column": "username_initiator",   "datatype": "TEXT"},
{"column": "created",              "datatype": "NUMERIC"},
{"column": "subsystem",            "datatype": "varchar", "length": "128"},
{"column": "task",                 "datatype": "varchar", "length": "128"},
{"column": "param",                "datatype": "varchar", "length": "128"},
{"column": "noeof",                "datatype": "INTEGER", "length": "10"},
{"column": "status",               "datatype": "varchar", "length": "64"},
{"column": "owner_pid",            "datatype": "INTEGER", "length": "10"},
{"column": "owner_started",        "datatype": "TEXT"}]

DATABASE_LAYOUT_osimage = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "20", "key": "UNIQUE"},
{"column": "grab_filesystems",     "datatype": "VARCHAR", "length": "250"},
{"column": "grab_exclude",         "datatype": "TEXT"},
{"column": "initrdfile",           "datatype": "VARCHAR", "length": "100"},
{"column": "kernelfile",           "datatype": "VARCHAR", "length": "100"},
{"column": "kernelmodules",        "datatype": "VARCHAR", "length": "1024"},
{"column": "kerneloptions",        "datatype": "VARCHAR", "length": "100"},
{"column": "kernelversion",        "datatype": "VARCHAR", "length": "60"},
{"column": "path",                 "datatype": "VARCHAR", "length": "60"},
{"column": "imagefile",            "datatype": "VARCHAR", "length": "100"},
{"column": "distribution",         "datatype": "VARCHAR", "length": "20"},
{"column": "osrelease",            "datatype": "VARCHAR", "length": "20"},
{"column": "architecture",         "datatype": "VARCHAR", "length": "20"},
{"column": "tagid",                "datatype": "INTEGER", "length": "10"},
{"column": "changed",              "datatype": "INTEGER", "length": "10"},
{"column": "comment",              "datatype": "VARCHAR", "length": "20"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

# Local artefact checksums. Deliberately NOT in Tables().tables: a row here is a
# statement about a file on THIS controller, so it legitimately differs between
# controllers and hashing it would make two healthy ones look permanently out of
# sync. Kept general on purpose - object is the kind of thing ('osimage'), name
# is which one, and file is the artefact - so kernels, ramdisks and whatever comes
# later share one table instead of growing a column each.
DATABASE_LAYOUT_hash = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "object",               "datatype": "VARCHAR", "length": "60"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60"},
{"column": "file",                 "datatype": "VARCHAR", "length": "100"},
{"column": "hashtype",             "datatype": "VARCHAR", "length": "20"},
{"column": "hash",                 "datatype": "VARCHAR", "length": "128"},
{"column": "created",              "datatype": "VARCHAR", "length": "60"}
]

DATABASE_LAYOUT_osimagetag = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60"},
{"column": "osimageid",            "datatype": "INTEGER", "length": "10"},
{"column": "initrdfile",           "datatype": "VARCHAR", "length": "100"},
{"column": "kernelfile",           "datatype": "VARCHAR", "length": "100"},
{"column": "kerneloptions",        "datatype": "VARCHAR", "length": "200"},
{"column": "imagefile",            "datatype": "VARCHAR", "length": "100"}]

DATABASE_LAYOUT_nodesecrets = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50"},
{"column": "content",              "datatype": "TEXT", "encrypted": True},
{"column": "path",                 "datatype": "VARCHAR", "length": "200"},
{"column": "owner",                "datatype": "VARCHAR", "length": "100"},
{"column": "mode",                 "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_nodeinterface = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10", "key": "UNIQUE", "with": "interface"},
{"column": "interface",            "datatype": "VARCHAR", "length": "50"},
{"column": "mtu",                  "datatype": "VARCHAR", "length": "10"},
{"column": "vlanid",               "datatype": "VARCHAR", "length": "10"},
{"column": "vlan_parent",          "datatype": "VARCHAR", "length": "50"},
{"column": "bond_mode",            "datatype": "VARCHAR", "length": "50"},
{"column": "bond_slaves",          "datatype": "VARCHAR", "length": "200"},
{"column": "macaddress",           "datatype": "VARCHAR", "length": "200"},
{"column": "options",              "datatype": "TEXT"}]

DATABASE_LAYOUT_bmcsetup = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "20"},
{"column": "userid",               "datatype": "INTEGER", "length": "10"},
{"column": "username",             "datatype": "VARCHAR", "length": "20"},
{"column": "password",             "datatype": "VARCHAR", "length": "60"},
{"column": "netchannel",           "datatype": "INTEGER", "length": "10"},
{"column": "mgmtchannel",          "datatype": "INTEGER", "length": "10"},
{"column": "comment",              "datatype": "TEXT"},
{"column": "unmanaged_bmc_users",  "datatype": "VARCHAR", "length": "30"},
# The IPMI cipher suite, as ipmitool's -C takes it: 3 is HMAC-SHA1 and the
# default everywhere, 17 is HMAC-SHA256 and what a board in a hardened
# configuration may insist on. A number rather than a modern/legacy flag,
# because it is the value the tool wants and because lconsole already speaks
# in suite numbers - one vocabulary, and a board wanting some other suite
# needs no code.
{"column": "cipher",               "datatype": "INTEGER", "length": "10"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_redfishsetup = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50", "key": "UNIQUE"},
{"column": "scheme",               "datatype": "VARCHAR", "length": "10"},
{"column": "port",                 "datatype": "INTEGER", "length": "10"},
{"column": "verify",               "datatype": "INTEGER", "length": "10"},
{"column": "comment",              "datatype": "TEXT"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_redfishaccount = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "redfishsetupid",       "datatype": "INTEGER", "length": "10", "key": "UNIQUE", "with": "name"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50"},
{"column": "username",             "datatype": "VARCHAR", "length": "64"},
{"column": "password",             "datatype": "VARCHAR", "length": "60"},
{"column": "role",                 "datatype": "VARCHAR", "length": "20"},
{"column": "comment",              "datatype": "TEXT"}]

# A BIOS configuration grabbed from one node, to be pushed to others. The three
# hardware columns are what a push checks the target against before it writes
# anything - a golden node's settings are only meaningful on the same board.
# attributes and grab_exclude are ALWAYS base64, never sometimes: a field that is
# only sometimes encoded pushes a guess onto every reader, and the guess is made
# by pattern-matching content, which is how a value that merely looks like base64
# gets decoded into nonsense.
DATABASE_LAYOUT_biosconfig = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "64", "key": "UNIQUE"},
{"column": "manufacturer",         "datatype": "VARCHAR", "length": "64"},
{"column": "model",                "datatype": "VARCHAR", "length": "128"},
{"column": "biosversion",          "datatype": "VARCHAR", "length": "64"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "attributes",           "datatype": "TEXT"},
{"column": "labels",               "datatype": "TEXT"},
{"column": "grab_exclude",         "datatype": "TEXT"},
{"column": "updated",              "datatype": "VARCHAR", "length": "64"},
{"column": "comment",              "datatype": "VARCHAR", "length": "20"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_firmwarecatalog = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "64", "key": "UNIQUE"},
{"column": "manufacturer",         "datatype": "VARCHAR", "length": "64"},
{"column": "model",                "datatype": "VARCHAR", "length": "128"},
{"column": "component",            "datatype": "VARCHAR", "length": "128"},
{"column": "version",              "datatype": "VARCHAR", "length": "128"},
{"column": "imagefile",            "datatype": "VARCHAR", "length": "255"},
{"column": "updated",              "datatype": "VARCHAR", "length": "64"},
{"column": "comment",              "datatype": "VARCHAR", "length": "20"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_firmwarerequest = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "component",            "datatype": "VARCHAR", "length": "128"},
{"column": "request_id",           "datatype": "VARCHAR", "length": "64"},
{"column": "status",               "datatype": "VARCHAR", "length": "20"},
{"column": "message",              "datatype": "VARCHAR", "length": "2048"},
{"column": "restore",              "datatype": "VARCHAR", "length": "2048"},
{"column": "created",              "datatype": "VARCHAR", "length": "64"},
{"column": "updated",              "datatype": "VARCHAR", "length": "64"}]

DATABASE_LAYOUT_monitor = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "tableref",             "datatype": "VARCHAR", "length": "100", "key": "UNIQUE", "with": "tablerefid"},
{"column": "tablerefid",           "datatype": "INTEGER", "length": "10"},
{"column": "status",               "datatype": "VARCHAR", "length": "2048"},
{"column": "state",                "datatype": "VARCHAR", "length": "50"},
{"column": "updated",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_reference = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "tableref",             "datatype": "VARCHAR", "length": "100", "key": "UNIQUE", "with": "tablerefname"},
{"column": "tablerefname",         "datatype": "VARCHAR", "length": "100"}]

DATABASE_LAYOUT_ipaddress = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "ipaddress",            "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "ipaddress_ipv6",       "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "dhcp",                 "datatype": "INTEGER", "length": "10"},
{"column": "tableref",             "datatype": "VARCHAR", "length": "100", "key": "UNIQUE", "with": "tablerefid"},
{"column": "tablerefid",           "datatype": "INTEGER", "length": "10"},
{"column": "networkid",            "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_reservedipaddress = [
{"column": "version",              "datatype": "VARCHAR", "length": "10"},
{"column": "ipaddress",            "datatype": "VARCHAR", "length": "60", "key": "UNIQUE", "with": "version"},
{"column": "created",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_groupinterface = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "groupid",              "datatype": "INTEGER", "length": "10"},
{"column": "interface",            "datatype": "VARCHAR", "length": "60"},
{"column": "mtu",                  "datatype": "VARCHAR", "length": "10"},
{"column": "vlanid",               "datatype": "VARCHAR", "length": "10"},
{"column": "vlan_parent",          "datatype": "VARCHAR", "length": "50"},
{"column": "bond_mode",            "datatype": "VARCHAR", "length": "50"},
{"column": "bond_slaves",          "datatype": "VARCHAR", "length": "200"},
{"column": "dhcp",                 "datatype": "INTEGER", "length": "10"},
{"column": "networkid",            "datatype": "INTEGER", "length": "10"},
{"column": "options",              "datatype": "TEXT"}]

DATABASE_LAYOUT_group = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "20", "key": "UNIQUE"},
{"column": "bmcsetupid",           "datatype": "INTEGER", "length": "10"},
{"column": "redfishsetupid",       "datatype": "INTEGER", "length": "10"},
{"column": "biosconfigid",         "datatype": "INTEGER", "length": "10"},
{"column": "setupbmc",             "datatype": "INTEGER", "length": "10"},
{"column": "setupredfish",         "datatype": "INTEGER", "length": "10"},
{"column": "domain",               "datatype": "VARCHAR", "length": "20"},
{"column": "osimageid",            "datatype": "INTEGER", "length": "10"},
{"column": "osimagetagid",         "datatype": "INTEGER", "length": "10"},
{"column": "kerneloptions",        "datatype": "VARCHAR", "length": "200"},
{"column": "ipxe_kernel",          "datatype": "VARCHAR", "length": "20"},
{"column": "prescript",            "datatype": "TEXT"},
{"column": "partscript",           "datatype": "TEXT"},
{"column": "postscript",           "datatype": "TEXT"},
{"column": "install_mode",         "datatype": "VARCHAR", "length": "20"},
{"column": "disklayout",           "datatype": "TEXT"},
{"column": "osimage_filter",       "datatype": "TEXT"},
{"column": "mounts",               "datatype": "TEXT"},
{"column": "netboot",              "datatype": "INTEGER", "length": "10"},
{"column": "bootmenu",             "datatype": "INTEGER", "length": "10"},
{"column": "comment",              "datatype": "VARCHAR", "length": "20"},
{"column": "roles",                "datatype": "VARCHAR", "length": "512"},
{"column": "scripts",              "datatype": "VARCHAR", "length": "512"},
{"column": "profiles",             "datatype": "VARCHAR", "length": "512"},
{"column": "provision_interface",  "datatype": "VARCHAR", "length": "20"},
{"column": "provision_method",     "datatype": "VARCHAR", "length": "20"},
{"column": "provision_fallback",   "datatype": "VARCHAR", "length": "20"},
{"column": "unmanaged_bmc_users",  "datatype": "VARCHAR", "length": "30"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_network = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "network",              "datatype": "VARCHAR", "length": "20"},
{"column": "network_ipv6",         "datatype": "VARCHAR", "length": "60"},
{"column": "subnet",               "datatype": "VARCHAR", "length": "20"},
{"column": "subnet_ipv6",          "datatype": "VARCHAR", "length": "20"},
{"column": "gateway",              "datatype": "VARCHAR", "length": "20"},
{"column": "gateway_ipv6",         "datatype": "VARCHAR", "length": "60"},
{"column": "gateway_metric",       "datatype": "INTEGER", "length": "10"},
{"column": "nameserver_ip",        "datatype": "VARCHAR", "length": "20"},
{"column": "nameserver_ip_ipv6",   "datatype": "VARCHAR", "length": "60"},
{"column": "ntp_server",           "datatype": "VARCHAR", "length": "60"},
{"column": "dhcp",                 "datatype": "INTEGER", "length": "10"},
{"column": "dhcp_nodes_in_pool",   "datatype": "INTEGER", "length": "10"},
{"column": "dhcp_nodes_only",      "datatype": "INTEGER", "length": "10"},
{"column": "dhcp_range_begin",     "datatype": "VARCHAR", "length": "20"},
{"column": "dhcp_range_begin_ipv6","datatype": "VARCHAR", "length": "60"},
{"column": "dhcp_range_end",       "datatype": "VARCHAR", "length": "20"},
{"column": "dhcp_range_end_ipv6",  "datatype": "VARCHAR", "length": "60"},
{"column": "dhcp_relay",           "datatype": "VARCHAR", "length": "200"},
{"column": "dhcp_link_subnet",     "datatype": "VARCHAR", "length": "200"},
{"column": "zone",                 "datatype": "VARCHAR", "length": "60"},
{"column": "shared",               "datatype": "VARCHAR", "length": "60"},
{"column": "type",                 "datatype": "VARCHAR", "length": "100"},
{"column": "non_authoritative",    "datatype": "INTEGER", "length": "10"},
{"column": "comment",              "datatype": "VARCHAR", "length": "200"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_dns = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "host",                 "datatype": "VARCHAR", "length": "100"},
{"column": "ipaddress",            "datatype": "VARCHAR", "length": "20"},
{"column": "ipaddress_ipv6",       "datatype": "VARCHAR", "length": "60"},
{"column": "networkid",            "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_user = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "username",             "datatype": "VARCHAR", "length": "50"},
{"column": "password",             "datatype": "VARCHAR", "length": "100"},
{"column": "roleid",               "datatype": "INTEGER", "length": "10"},
{"column": "createdby",            "datatype": "INTEGER", "length": "10"},
{"column": "lastlogin",            "datatype": "VARCHAR", "length": "50"},
{"column": "created",              "datatype": "NUMERIC"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "external_id",          "datatype": "VARCHAR", "length": "250"},
{"column": "enabled",              "datatype": "INTEGER", "length": "10"},
{"column": "admin",                "datatype": "INTEGER", "length": "10"},
{"column": "delegate",             "datatype": "INTEGER", "length": "10"},
{"column": "nodeaccount",          "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_usergroup = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50", "key": "UNIQUE"},
{"column": "comment",              "datatype": "TEXT"},
{"column": "hardware",             "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_usergroupmember = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "userid",               "datatype": "INTEGER", "length": "10"},
{"column": "usergroupid",          "datatype": "INTEGER", "length": "10"},
{"column": "role",                 "datatype": "VARCHAR", "length": "20"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"}]

DATABASE_LAYOUT_usergroupmap = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "external_group",       "datatype": "VARCHAR", "length": "250"},
{"column": "usergroupid",          "datatype": "INTEGER", "length": "10"},
{"column": "role",                 "datatype": "VARCHAR", "length": "20"}]

DATABASE_LAYOUT_switch = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "macaddress",           "datatype": "VARCHAR", "length": "60"},
{"column": "oid",                  "datatype": "VARCHAR", "length": "60"},
{"column": "read",                 "datatype": "VARCHAR", "length": "60"},
{"column": "rw",                   "datatype": "VARCHAR", "length": "60"},
{"column": "uplinkports",          "datatype": "VARCHAR", "length": "60"},
{"column": "vendor",               "datatype": "VARCHAR", "length": "60"},
{"column": "netboot",              "datatype": "INTEGER", "length": "10"},
{"column": "default_url",          "datatype": "VARCHAR", "length": "255"},
{"column": "bootfile",             "datatype": "VARCHAR", "length": "255"},
{"column": "ztpconfig",            "datatype": "TEXT"},
{"column": "ztpformat",            "datatype": "VARCHAR", "length": "20"},
{"column": "url_protocol",         "datatype": "VARCHAR", "length": "20"},
{"column": "url_server",           "datatype": "VARCHAR", "length": "255"},
{"column": "tftp_enable",          "datatype": "INTEGER", "length": "10"},
{"column": "ostype",               "datatype": "VARCHAR", "length": "20"},
{"column": "comment",              "datatype": "VARCHAR", "length": "60"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_switchinterface = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "switchid",             "datatype": "INTEGER", "length": "10", "key": "UNIQUE", "with": "interface"},
{"column": "interface",            "datatype": "VARCHAR", "length": "50"},
{"column": "macaddress",           "datatype": "VARCHAR", "length": "200"},
{"column": "mgmt",                 "datatype": "INTEGER", "length": "1"}]

DATABASE_LAYOUT_otherdevices = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "macaddress",           "datatype": "VARCHAR", "length": "60"},
{"column": "vendor",               "datatype": "VARCHAR", "length": "60"},
{"column": "comment",              "datatype": "VARCHAR", "length": "60"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_cloud = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "type",                 "datatype": "VARCHAR", "length": "60"},
{"column": "comment",              "datatype": "VARCHAR", "length": "60"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_controller = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "hostname",             "datatype": "VARCHAR", "length": "100", "key": "UNIQUE"},
{"column": "beacon",               "datatype": "INTEGER", "length": "10"},
{"column": "shadow",               "datatype": "INTEGER", "length": "10"},
{"column": "clusterid",            "datatype": "INTEGER", "length": "10"},
{"column": "status",               "datatype": "VARCHAR", "length": "20"},
{"column": "vendor",               "datatype": "VARCHAR", "length": "60"},
{"column": "serverport",           "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_groupsecrets = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "groupid",              "datatype": "INTEGER", "length": "10"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50"},
{"column": "content",              "datatype": "TEXT", "encrypted": True},
{"column": "path",                 "datatype": "VARCHAR", "length": "200"},
{"column": "owner",                "datatype": "VARCHAR", "length": "100"},
{"column": "mode",                 "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_clustersecrets = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "clusterid",            "datatype": "INTEGER", "length": "10"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50"},
{"column": "content",              "datatype": "TEXT", "encrypted": True},
{"column": "path",                 "datatype": "VARCHAR", "length": "200"},
{"column": "owner",                "datatype": "VARCHAR", "length": "100"},
{"column": "mode",                 "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_profile = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50", "key": "UNIQUE"},
{"column": "scope",                "datatype": "VARCHAR", "length": "20"},
{"column": "service",              "datatype": "VARCHAR", "length": "100"},
{"column": "action",               "datatype": "VARCHAR", "length": "20"},
{"column": "enabled",              "datatype": "INTEGER", "length": "10"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_profilefile = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "profileid",            "datatype": "INTEGER", "length": "10", "key": "UNIQUE", "with": "name"},
{"column": "name",                 "datatype": "VARCHAR", "length": "50"},
{"column": "content",              "datatype": "TEXT", "encrypted": True},
{"column": "path",                 "datatype": "VARCHAR", "length": "200"},
{"column": "owner",                "datatype": "VARCHAR", "length": "100"},
{"column": "mode",                 "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_ownercache = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "100", "key": "UNIQUE"},
{"column": "resolved",             "datatype": "VARCHAR", "length": "100"},
{"column": "updated",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_node = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "10", "key": "UNIQUE"},
{"column": "groupid",              "datatype": "INTEGER", "length": "10"},
{"column": "osimageid",            "datatype": "INTEGER", "length": "10"},
{"column": "osimagetagid",         "datatype": "INTEGER", "length": "10"},
{"column": "kerneloptions",        "datatype": "VARCHAR", "length": "200"},
{"column": "ipxe_kernel",          "datatype": "VARCHAR", "length": "20"},
{"column": "switchid",             "datatype": "INTEGER", "length": "10"},
{"column": "switchport",           "datatype": "INTEGER", "length": "10"},
{"column": "cloudid",              "datatype": "INTEGER", "length": "10"},
{"column": "service",              "datatype": "INTEGER", "length": "10"},
{"column": "bmcsetupid",           "datatype": "INTEGER", "length": "10"},
{"column": "redfishsetupid",       "datatype": "INTEGER", "length": "10"},
{"column": "biosconfigid",         "datatype": "INTEGER", "length": "10"},
{"column": "setupbmc",             "datatype": "INTEGER", "length": "10"},
{"column": "setupredfish",         "datatype": "INTEGER", "length": "10"},
{"column": "status",               "datatype": "VARCHAR", "length": "20"},
{"column": "comment",              "datatype": "TEXT"},
{"column": "roles",                "datatype": "VARCHAR", "length": "512"},
{"column": "scripts",              "datatype": "VARCHAR", "length": "512"},
{"column": "profiles",             "datatype": "VARCHAR", "length": "512"},
{"column": "profiles_digest",      "datatype": "VARCHAR", "length": "64"},
{"column": "vendor",               "datatype": "VARCHAR", "length": "60"},
{"column": "assettag",             "datatype": "VARCHAR", "length": "32"},
{"column": "prescript",            "datatype": "TEXT"},
{"column": "partscript",           "datatype": "TEXT"},
{"column": "postscript",           "datatype": "TEXT"},
{"column": "install_mode",         "datatype": "VARCHAR", "length": "20"},
{"column": "disklayout",           "datatype": "TEXT"},
{"column": "osimage_filter",       "datatype": "TEXT"},
{"column": "mounts",               "datatype": "TEXT"},
{"column": "netboot",              "datatype": "INTEGER", "length": "10"},
{"column": "bootmenu",             "datatype": "INTEGER", "length": "10"},
{"column": "provision_interface",  "datatype": "VARCHAR", "length": "60"},
{"column": "provision_method",     "datatype": "VARCHAR", "length": "60"},
{"column": "provision_fallback",   "datatype": "VARCHAR", "length": "60"},
{"column": "tpm_uuid",             "datatype": "VARCHAR", "length": "60"},
{"column": "tpm_pubkey",           "datatype": "VARCHAR", "length": "1024"},
{"column": "tpm_sha256",           "datatype": "VARCHAR", "length": "256"},
{"column": "unmanaged_bmc_users",  "datatype": "VARCHAR", "length": "30"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_cluster = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "20", "key": "UNIQUE"},
{"column": "user",                 "datatype": "VARCHAR", "length": "20"},
{"column": "domain_search",        "datatype": "VARCHAR", "length": "200"},
{"column": "nameserver_ip",        "datatype": "VARCHAR", "length": "200"},
{"column": "forwardserver_ip",     "datatype": "VARCHAR", "length": "200"},
{"column": "ntp_server",           "datatype": "VARCHAR", "length": "200"},
{"column": "technical_contacts",   "datatype": "VARCHAR", "length": "50"},
{"column": "provision_method",     "datatype": "VARCHAR", "length": "20"},
{"column": "provision_fallback",   "datatype": "VARCHAR", "length": "20"},
{"column": "install_mode",         "datatype": "VARCHAR", "length": "20"},
{"column": "mounts",               "datatype": "TEXT"},
{"column": "debug",                "datatype": "INTEGER", "length": "10"},
{"column": "security",             "datatype": "INTEGER", "length": "10"},
{"column": "packing_bootpause",    "datatype": "INTEGER", "length": "10"},
{"column": "createnode_ondemand",  "datatype": "INTEGER", "length": "10"},
{"column": "createnode_macashost", "datatype": "INTEGER", "length": "10"},
{"column": "nextnode_discover",    "datatype": "INTEGER", "length": "10"},
{"column": "bind_legacy",          "datatype": "INTEGER", "length": "10"},
{"column": "dnssec_enable",        "datatype": "INTEGER", "length": "10"},
{"column": "dnssec_validation",    "datatype": "INTEGER", "length": "10"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_tracker = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "infohash",             "datatype": "VARCHAR", "length": "80"},
{"column": "peer",                 "datatype": "VARCHAR", "length": "80"},
{"column": "ipaddress",            "datatype": "VARCHAR", "length": "60"},
{"column": "port",                 "datatype": "INTEGER", "length": "10"},
{"column": "download",             "datatype": "INTEGER", "length": "10"},
{"column": "upload",               "datatype": "INTEGER", "length": "10"},
{"column": "left",                 "datatype": "INTEGER", "length": "10"},
{"column": "updated",              "datatype": "NUMERIC"},
{"column": "status",               "datatype": "VARCHAR", "length": "20"}]

DATABASE_LAYOUT_journal = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "function",             "datatype": "VARCHAR", "length": "4096"},
{"column": "object",               "datatype": "VARCHAR", "length": "1024"},
{"column": "param",                "datatype": "VARCHAR", "length": "1024"},
{"column": "payload",              "datatype": "VARCHAR", "length": "65536"},
{"column": "masteronly",           "datatype": "INTEGER", "length": "10"},
{"column": "remoteonly",           "datatype": "INTEGER", "length": "10"},
{"column": "misc",                 "datatype": "VARCHAR", "length": "1024"},
{"column": "sendfor",              "datatype": "VARCHAR", "length": "80"},
{"column": "sendto",               "datatype": "VARCHAR", "length": "80"},
{"column": "sendby",               "datatype": "VARCHAR", "length": "80"},
{"column": "tries",                "datatype": "INTEGER", "length": "10"},
{"column": "created",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_ha = [
{"column": "enabled",              "datatype": "INTEGER", "length": "10"},
{"column": "syncimages",           "datatype": "INTEGER", "length": "10"},
{"column": "insync",               "datatype": "INTEGER", "length": "10"},
{"column": "sharedip",             "datatype": "INTEGER", "length": "10"},
{"column": "overrule",             "datatype": "INTEGER", "length": "10"},
{"column": "master",               "datatype": "INTEGER", "length": "10"},
{"column": "updated",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_ping = [
{"column": "updated",              "datatype": "NUMERIC"}]

DATABASE_LAYOUT_rack = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "20", "key": "UNIQUE"},
{"column": "room",                 "datatype": "VARCHAR", "length": "100"},
{"column": "site",                 "datatype": "VARCHAR", "length": "100"},
{"column": "order",                "datatype": "VARCHAR", "length": "20"},
{"column": "size",                 "datatype": "INTEGER", "length": "10"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_rackinventory = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "tableref",             "datatype": "VARCHAR", "length": "100", "key": "UNIQUE", "with": "tablerefid"},
{"column": "tablerefid",           "datatype": "INTEGER", "length": "10"},
{"column": "rackid",               "datatype": "INTEGER", "length": "10"},
{"column": "height",               "datatype": "INTEGER", "length": "10"},
{"column": "position",             "datatype": "INTEGER", "length": "10"},
{"column": "orientation",          "datatype": "VARCHAR", "length": "20"}]

DATABASE_LAYOUT_route = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "name",                 "datatype": "VARCHAR", "length": "60", "key": "UNIQUE"},
{"column": "destination",          "datatype": "VARCHAR", "length": "60"},
{"column": "gateway",              "datatype": "VARCHAR", "length": "60"},
{"column": "metric",               "datatype": "INTEGER", "length": "10"},
{"column": "device",               "datatype": "VARCHAR", "length": "60"},
{"column": "comment",              "datatype": "VARCHAR", "length": "200"},
{"column": "owners",               "datatype": "TEXT"},
{"column": "usergroups",           "datatype": "TEXT"},
{"column": "access",               "datatype": "VARCHAR", "length": "10"}]

DATABASE_LAYOUT_routemap = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "tableref",             "datatype": "VARCHAR", "length": "100"},
{"column": "tablerefid",           "datatype": "INTEGER", "length": "10"},
{"column": "routeid",              "datatype": "INTEGER", "length": "10"}]

DATABASE_LAYOUT_nodeinventory = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10", "key": "UNIQUE", "with": "source"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "manufacturer",         "datatype": "VARCHAR", "length": "64"},
{"column": "product",              "datatype": "VARCHAR", "length": "128"},
{"column": "serial",               "datatype": "VARCHAR", "length": "64"},
{"column": "cpu_model",            "datatype": "VARCHAR", "length": "128"},
{"column": "cpu_count",            "datatype": "INTEGER", "length": "10"},
{"column": "memory_mb",            "datatype": "INTEGER", "length": "10"},
{"column": "disk_count",           "datatype": "INTEGER", "length": "10"},
{"column": "disk_total_gb",        "datatype": "INTEGER", "length": "10"},
{"column": "gpu_count",            "datatype": "INTEGER", "length": "10"},
{"column": "nic_count",            "datatype": "INTEGER", "length": "10"},
{"column": "bios_version",         "datatype": "VARCHAR", "length": "64"},
{"column": "bios_digest",          "datatype": "VARCHAR", "length": "64"},
{"column": "bios_writable",          "datatype": "VARCHAR", "length": "1"},
{"column": "bios_config",          "datatype": "VARCHAR", "length": "64"},
{"column": "bios_config_digest",   "datatype": "VARCHAR", "length": "64"},
{"column": "bios_config_content",  "datatype": "VARCHAR", "length": "64"},
{"column": "inventory",            "datatype": "TEXT"},
{"column": "hash",                 "datatype": "VARCHAR", "length": "64"},
{"column": "updated",              "datatype": "VARCHAR", "length": "64"}]

DATABASE_LAYOUT_nodeinventorydisk = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "name",                 "datatype": "VARCHAR", "length": "32"},
{"column": "size_gb",              "datatype": "INTEGER", "length": "10"},
{"column": "type",                 "datatype": "VARCHAR", "length": "16"},
{"column": "model",                "datatype": "VARCHAR", "length": "128"},
{"column": "serial",               "datatype": "VARCHAR", "length": "64"}]

DATABASE_LAYOUT_nodeinventorygpu = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "busid",                "datatype": "VARCHAR", "length": "32"},
{"column": "vendor",               "datatype": "VARCHAR", "length": "32"},
{"column": "model",                "datatype": "VARCHAR", "length": "128"},
{"column": "memory_mb",            "datatype": "INTEGER", "length": "10"},
{"column": "uuid",                 "datatype": "VARCHAR", "length": "64"}]

DATABASE_LAYOUT_nodeinventoryfirmware = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "name",                 "datatype": "VARCHAR", "length": "128"},
{"column": "component",            "datatype": "VARCHAR", "length": "128"},
{"column": "version",              "datatype": "VARCHAR", "length": "128"},
{"column": "updateable",           "datatype": "INTEGER", "length": "10"},
{"column": "manufacturer",         "datatype": "VARCHAR", "length": "128"},
{"column": "release_date",         "datatype": "VARCHAR", "length": "40"},
{"column": "software_id",          "datatype": "VARCHAR", "length": "128"},
{"column": "related_item",         "datatype": "VARCHAR", "length": "255"}]

DATABASE_LAYOUT_nodeinventorynic = [
{"column": "id",                   "datatype": "INTEGER", "key": "PRIMARY", "keyadd": "AUTOINCREMENT"},
{"column": "nodeid",               "datatype": "INTEGER", "length": "10"},
{"column": "source",               "datatype": "VARCHAR", "length": "20"},
{"column": "name",                 "datatype": "VARCHAR", "length": "32"},
{"column": "mac",                  "datatype": "VARCHAR", "length": "32"},
{"column": "speed_mbps",           "datatype": "INTEGER", "length": "10"},
{"column": "capabilities",         "datatype": "VARCHAR", "length": "128"}]

