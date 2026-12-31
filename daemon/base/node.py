#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#This code is part of the TrinityX software suite
#Copyright (C) 2023  ClusterVision Solutions b.v.
#
#This program is free software: you can redistribute it and/or modify
#it under the terms of the GNU General Public License as published by
#the Free Software Foundation, either version 3 of the License, or
#(at your option) any later version.
#
#This program is distributed in the hope that it will be useful,
#but WITHOUT ANY WARRANTY; without even the implied warranty of
#MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#GNU General Public License for more details.
#
#You should have received a copy of the GNU General Public License
#along with this program.  If not, see <https://www.gnu.org/licenses/>


"""
Node Class, to filter and make data set for nodes.
"""

__author__      = 'Sumit Sharma'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Sumit Sharma'
__email__       = 'sumit.sharma@clustervision.com'
__status__      = 'Development'

from base64 import b64decode, b64encode
from utils.disklayout import validate as validate_disklayout, DisklayoutInvalid
from utils.mounts import validate_b64 as validate_mounts, MountsInvalid, upsert_entry, remove_entry, document_from_b64, request_entry_path
from utils.mountsrender import MountsRender
from utils.database import Database
from utils.log import Log
from utils.config import Config
from utils.service import Service
from utils.queue import Queue
from utils.helper import Helper
from utils.installmode import node_warning
from utils.monitor import Monitor
from base.interface import Interface
from base.profile import Profile
from base.route import Route
from common.constant import CONSTANT
from utils.access import Access
from common.validate_body import body_checked

# The named things a node points at, and whether a supplied value may be empty.
# True means: cannot be empty if supplied. False means: can only be empty or correct
NAME_REFERENCES = {'bmcsetup': False, 'group': True, 'osimage': False, 'switch': False,
                   'cloud': False, 'redfishsetup': False, 'biosconfig': False}


# The documents a node holds in its own right rather than inherit. The listing
# raises _override for these exactly as the single read does: one list, so the
# two reads answer the same question.
NODE_DOCUMENTS = ['disklayout', 'osimage_filter', 'mounts']


class Node():
    """
    This class is responsible for all operations on node.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()
        self.plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]


    def get_all_nodes(self):
        """
        This method will return all the nodes in detailed format.
        """
        status = False
        response = {}
        # TODO
        # we collect all needed info from all tables at once and use dicts to collect data/info
        # A join is not really suitable as there are too many permutations in where the below
        # is way more efficient. -Antoine
        nodes = Access().visible('node', Database().get_record(table='node', orderby='name'))
        groups = Database().get_record(table='group')
        osimages = Database().get_record(table='osimage')
        switches = Database().get_record(table='switch')
        clouds = Database().get_record(table='cloud')
        bmcsetups = Database().get_record(table='bmcsetup')
        monitorings = Database().get_record(table='monitor', where="tableref='node'")
        group = Helper().convert_list_to_dict(groups, 'id')
        osimage = Helper().convert_list_to_dict(osimages, 'id')
        switch = Helper().convert_list_to_dict(switches, 'id')
        cloud = Helper().convert_list_to_dict(clouds, 'id')
        bmcsetup = Helper().convert_list_to_dict(bmcsetups, 'id')
        biosconfig = {row['id']: row['name']
                      for row in Database().get_record(table='biosconfig') or []}
        monitoring = Helper().convert_list_to_dict(monitorings, 'tablerefid')
        cluster = Database().get_record(table='cluster')
        route_names = {r['id']: r['name'] for r in (Database().get_record(table='route') or [])}
        route_couplings = {}
        for coupling in Database().get_record(table='routemap') or []:
            route_name = route_names.get(coupling['routeid'])
            if route_name:
                route_couplings.setdefault((coupling['tableref'], coupling['tablerefid']), []).append(route_name)
        node_networks = {}
        for row in Database().get_record_join(
                ['nodeinterface.nodeid', 'ipaddress.networkid'],
                ['ipaddress.tablerefid=nodeinterface.id'],
                ['tableref="nodeinterface"']) or []:
            if row.get('networkid'):
                node_networks.setdefault(row['nodeid'], set()).add(row['networkid'])
        if nodes:
            response['config'] = {}
            response['config']['node'] = {}
            items = {
                'prescript': '<empty>',
                'partscript': '<empty>',
                'postscript': '<empty>',
                'setupbmc': False,
                'netboot': False,
                'bootmenu': False,
                'roles': None,
                'scripts': None,
                'profiles': None,
                'provision_method': 'torrent',
                'provision_fallback': 'http',
                'provision_interface': 'BOOTIF',
                'kerneloptions': None,
                'ipxe_kernel': 'default',
                'install_mode': 'legacy'
            }
            for node in nodes:
                node_name = node['name']
                nodeid = node['id']
                groupid = None
                osimageid = None
                node['_override'] = False
                if 'groupid' in node and node['groupid'] in group:
                    node['group'] = group[node['groupid']]['name']
                    groupid = node['groupid']
                    if node['osimageid']:
                        node['osimage'] = '!!Invalid!!'
                        if node['osimageid'] in osimage:
                            node['osimage'] = osimage[node['osimageid']]['name'] or None
                            osimageid = node['osimageid']
                            node['_override'] = True
                    elif 'osimageid' in group[groupid] and group[groupid]['osimageid'] in osimage:
                        node['osimage'] = osimage[group[groupid]['osimageid']]['name'] or None
                        osimageid = group[groupid]['osimageid']
                    else:
                        node['osimage'] = None
                    if node['bmcsetupid']:
                        node['bmcsetup'] = '!!Invalid!!'
                        if node['bmcsetupid'] in bmcsetup:
                            node['bmcsetup'] = bmcsetup[node['bmcsetupid']]['name'] or None
                            node['_override'] = True
                    elif 'bmcsetupid' in group[groupid] and group[groupid]['bmcsetupid'] in bmcsetup:
                        node['bmcsetup'] = bmcsetup[group[groupid]['bmcsetupid']]['name'] or None
                    else:
                        node['bmcsetup'] = None
                    node['redfishsetup'] = Database().name_by_id(
                        'redfishsetup',
                        node['redfishsetupid'] or group[groupid].get('redfishsetupid')) or None
                    node['biosconfig'] = biosconfig.get(
                        node['biosconfigid'] or group[groupid].get('biosconfigid')) or None
                else:
                    node['group'] = '!!Invalid!!'
                # -------------
                for key, value in items.items():
                    if cluster and key in cluster[0] and isinstance(value, bool):
                        cluster[0][key] = str(Helper().make_bool(cluster[0][key]))
                    if osimageid and key in osimage[osimageid] and isinstance(value, bool):
                        osimage[osimageid][key] = str(Helper().make_bool(osimage[osimageid][key]))
                    if groupid and key in group[groupid] and isinstance(value, bool):
                        group[groupid][key] = str(Helper().make_bool(group[groupid][key]))
                    if cluster and key in cluster[0] and ((not group) or (not groupid) or (not key in group[groupid]) or (not group[groupid][key])) and not node[key]:
                        node[key] = cluster[0][key] or value
                    else:
                        if osimageid and key in osimage[osimageid] and not node[key]:
                            node[key] = osimage[osimageid][key] or value
                        elif groupid and key in group[groupid] and not node[key]:
                            node[key] = group[groupid][key] or value
                        else:
                            if isinstance(value, bool):
                                node[key] = str(Helper().make_bool(node[key]))
                            node[key] = node[key] or value
                            node['_override'] = True
                for key in NODE_DOCUMENTS + ['osimagetagid', 'redfishsetupid', 'biosconfigid',
                                             'unmanaged_bmc_users']:
                    if node.get(key):
                        node['_override'] = True
                # -------------
                # strict override: node overrides group overrides the network base
                effective = route_couplings.get(('node', nodeid), [])
                route_source = 'node' if effective else None
                if not effective and groupid:
                    effective = route_couplings.get(('group', groupid), [])
                    route_source = 'group' if effective else None
                if not effective:
                    net_names = []
                    for networkid in node_networks.get(nodeid, ()):
                        for route_name in route_couplings.get(('network', networkid), []):
                            if route_name not in net_names:
                                net_names.append(route_name)
                    effective = net_names
                    route_source = 'network' if effective else None
                node['routes'] = ', '.join(effective) if effective else None
                if route_source:
                    node['_routes_source'] = route_source
                if route_source == 'node':
                    node['_override'] = True
                node['switch'] = None
                if node['switchid']:
                    node['switch'] = '!!Invalid!!'
                    if node['switchid'] in switch:
                        node['switch'] = switch[node['switchid']]['name'] or None
                node['cloud'] = None
                if node['cloudid']:
                    node['cloud'] = '!!Invalid!!'
                    if node['cloudid'] in cloud:
                        node['cloud'] = cloud[node['cloudid']]['name'] or None
                node['tpm_present'] = False
                if node['tpm_uuid'] or node['tpm_sha256'] or node['tpm_pubkey']:
                    node['tpm_present'] = True

                node['status'] = None
                if node['id'] in monitoring.keys():
                    node['status'], *_ = Monitor().installer_state(monitoring[node['id']]['state'])

                del node['id']
                del node['bmcsetupid']
                del node['redfishsetupid']
                del node['biosconfigid']
                del node['groupid']
                del node['osimageid']
                del node['switchid']
                del node['cloudid']

                node['bootmenu'] = Helper().make_bool(node['bootmenu'])
                node['netboot'] = Helper().make_bool(node['netboot'])
                node['service'] = Helper().make_bool(node['service'])
                node['setupbmc'] = Helper().make_bool(node['setupbmc'])
                node['setupredfish'] = Helper().make_bool(node.get('setupredfish'))
                node['hostname'] = node['name']
                node['interfaces']=[]
                all_node_interfaces_by_name = {}
                all_node_interfaces = Database().get_record(table='nodeinterface', where=f"nodeinterface.nodeid='{nodeid}'")
                if all_node_interfaces:
                    all_node_interfaces_by_name = Helper().convert_list_to_dict(all_node_interfaces, 'interface')
                node_interface = Database().get_record_join(
                    [
                        'nodeinterface.interface',
                        'ipaddress.ipaddress',
                        'ipaddress.ipaddress_ipv6',
                        'ipaddress.dhcp',
                        'nodeinterface.macaddress',
                        'nodeinterface.mtu',
                        'network.name as network',
                        'nodeinterface.vlanid',
                        'nodeinterface.vlan_parent',
                        'nodeinterface.bond_mode',
                        'nodeinterface.bond_slaves',
                        'nodeinterface.options',
                        'network.dhcp as networkdhcp',
                        'network.dhcp_nodes_in_pool'
                    ],
                    ['network.id=ipaddress.networkid', 'ipaddress.tablerefid=nodeinterface.id'],
                    ['tableref="nodeinterface"', f"nodeinterface.nodeid='{nodeid}'"]
                )
                if node_interface:
                    node['interfaces'] = []
                    for interface in node_interface:
                        interface_name, *_ = node['provision_interface'].split(' ') + [None]
                        # we skim off parts that we added for clarity in above section
                        # (e.g. (default)). also works if there's no additional info
                        if interface['interface'] == interface_name and interface['network']:
                            # if it is my prov interface then it will get that domain as a FQDN.
                            node['hostname'] = node['name'] + '.' + interface['network']
                        interface['dhcp'] = Helper().make_bool(interface['dhcp'])
                        for item in ['options','mtu','vlanid','vlan_parent','bond_mode','bond_slaves','ipaddress','ipaddress_ipv6']:
                            if not interface[item]:
                                del  interface[item]
                        if 'vlan_parent' in interface and 'vlanid' not in interface:
                            del interface['vlan_parent']
                        if interface['dhcp_nodes_in_pool'] and interface['networkdhcp'] and interface['dhcp']:
                            if 'ipaddress_ipv6' in interface:
                                del interface['ipaddress_ipv6']
                                interface['comment'] = 'ipaddress configured but ignored using dhcp and dhcp_nodes_in_pool set'
                            if 'ipaddress' in interface:
                                del interface['ipaddress']
                                interface['comment'] = 'ipaddress configured but ignored using dhcp and dhcp_nodes_in_pool set'
                        elif (not 'ipaddress' in interface) and (not 'ipaddress_ipv6' in interface):
                                interface['ipaddress'] = '!!Invalid!!'
                        if not interface['dhcp']:
                            del interface['dhcp']
                        elif not interface['networkdhcp']:
                            interface['comment'] = 'dhcp configured but ignored with network having dhcp disabled'
                        del interface['dhcp_nodes_in_pool']
                        del interface['networkdhcp']
                        node['interfaces'].append(interface)
                        if interface['interface'] in all_node_interfaces_by_name.keys():
                            del all_node_interfaces_by_name[interface['interface']]
                # for incomplete interfaces
                for empty_interface in all_node_interfaces_by_name.keys():
                    interface = all_node_interfaces_by_name[empty_interface]
                    del interface['id']
                    del interface['nodeid']
                    if not interface['options']:
                        del interface['options']
                    node['interfaces'].append(interface)

                # assignments hold ids; a human reading this wants the names, as
                # they are now rather than as they were when assigned
                node['profiles'] = ','.join(Profile().profile_names(node['profiles']))
                response['config']['node'][node_name] = node
            status = True
        else:
            self.logger.error('No nodes available.')
            response = 'No nodes available'
        return status, response


    def get_node(self, name=None):
        """
        This method will return requested node in detailed format.
        """
        status = False
        nodes = Access().visible('node', Database().get_record(table='node', where=f"name = '{name}'"))
        all_nodes = Database().get_record_join(
            [
                'node.*',
                'group.name AS group',
                'group.osimageid AS group_osimageid',
                'group.osimagetagid AS group_osimagetagid',
                'group.setupbmc AS group_setupbmc',
                'group.bmcsetupid AS group_bmcsetupid',
                'group.redfishsetupid AS group_redfishsetupid',
                'group.biosconfigid AS group_biosconfigid',
                'group.prescript AS group_prescript',
                'group.partscript AS group_partscript',
                'group.postscript AS group_postscript',
                'group.install_mode AS group_install_mode',
                'group.disklayout AS group_disklayout',
                'group.osimage_filter AS group_osimage_filter',
                'group.mounts AS group_mounts',
                'group.netboot AS group_netboot',
                'group.bootmenu AS group_bootmenu',
                'group.roles AS group_roles',
                'group.scripts AS group_scripts',
                'group.provision_method AS group_provision_method',
                'group.provision_fallback AS group_provision_fallback',
                'group.provision_interface AS group_provision_interface',
                'group.kerneloptions AS group_kerneloptions',
                'group.ipxe_kernel AS group_ipxe_kernel',
                'group.unmanaged_bmc_users AS group_unmanaged_bmc_users'
            ],
            ['group.id=node.groupid'],
            f"node.name='{name}'"
        )
        if all_nodes and nodes:
            # the join carries the stored ids; keep what visible() rendered
            rendered = {key: nodes[0][key] for key in ('owners', 'usergroups', 'access')}
            nodes[0].update(all_nodes[0])
            nodes[0].update(rendered)
        if nodes:
            node = nodes[0]
            response = {'config': {'node': {} }}
            nodename = node['name']
            nodeid = node['id']
            node['_override'] = False
            # effective routes follow strict override: node -> group -> network base
            node_route_names = Route().assigned_names('node', nodeid)
            group_route_names = Route().assigned_names('group', node['groupid']) if node.get('groupid') else []
            if node_route_names:
                node['routes'] = ', '.join(node_route_names)
                node['_routes_source'] = 'node'
                node['_override'] = True
            elif group_route_names:
                node['routes'] = ', '.join(group_route_names)
                node['_routes_source'] = 'group'
            else:
                network_route_names = Route().network_route_names(Route().network_ids_for_node(nodeid))
                if network_route_names:
                    node['routes'] = ', '.join(network_route_names)
                    node['_routes_source'] = 'network'
                else:
                    node['routes'] = None
            alt_source = {}
            if node['osimageid']:
                osimage = Database().get_record(table='osimage', where=f"id = '{node['osimageid']}'")
                if osimage:
                    node['osimage'] = osimage[0]['name']
                    node['osimage_kerneloptions'] = osimage[0]['kerneloptions']
                    if osimage[0]['imagefile'] and osimage[0]['imagefile'] == 'kickstart':
                        node['provision_method'] = 'kickstart'
                        alt_source['provision_method'] = 'osimage'
                        node['provision_fallback'] = None
                        alt_source['provision_fallback'] = 'osimage'
                else:
                    node['osimage'] = '!!Invalid!!'
                #node['osimage'] = Database().name_by_id('osimage',node['osimageid']) or '!!Invalid!!'
                node['_osimage_source'] = 'node'
                node['_override'] = True
            elif 'group_osimageid' in node and node['group_osimageid']:
                osimage = Database().get_record(table='osimage', where=f"id = '{node['group_osimageid']}'")
                if osimage:
                    node['osimage'] = osimage[0]['name']
                    node['osimage_kerneloptions'] = osimage[0]['kerneloptions']
                    if osimage[0]['imagefile'] and osimage[0]['imagefile'] == 'kickstart':
                        node['provision_method'] = 'kickstart'
                        alt_source['provision_method'] = 'osimage'
                        node['provision_fallback'] = None
                        alt_source['provision_fallback'] = 'osimage'
                else:
                    node['osimage'] = '!!Invalid!!'
                node['_osimage_source'] = 'group'
            else:
                node['osimage'] = None
            if 'group_osimageid' in node:
                del node['group_osimageid']
            #---
            bmcsetup = None
            effective_bmcsetupid = node['bmcsetupid'] or node.get('group_bmcsetupid')
            if effective_bmcsetupid:
                bmcsetup = Database().get_record(table='bmcsetup', where=f"id='{effective_bmcsetupid}'")
                if bmcsetup:
                    node['bmcsetup'] = bmcsetup[0]['name']
                else:
                    node['bmcsetup'] = '!!Invalid!!'
            else:
                node['bmcsetup'] = None
            if node['bmcsetupid']:
                node['_bmcsetup_source'] = 'node'
                node['_override'] = True
            elif 'group_bmcsetupid' in node and node['group_bmcsetupid']:
                node['_bmcsetup_source'] = 'group'
            if 'group_bmcsetupid' in node:
                del node['group_bmcsetupid']
            #---
            effective_redfishsetupid = node['redfishsetupid'] or node.get('group_redfishsetupid')
            node['redfishsetup'] = None
            if effective_redfishsetupid:
                node['redfishsetup'] = Database().name_by_id(
                    'redfishsetup', effective_redfishsetupid) or '!!Invalid!!'
            if node['redfishsetupid']:
                node['_redfishsetup_source'] = 'node'
                node['_override'] = True
            elif node.get('group_redfishsetupid'):
                node['_redfishsetup_source'] = 'group'
            if 'group_redfishsetupid' in node:
                del node['group_redfishsetupid']
            del node['redfishsetupid']
            #---
            effective_biosconfigid = node['biosconfigid'] or node.get('group_biosconfigid')
            node['biosconfig'] = None
            if effective_biosconfigid:
                node['biosconfig'] = Database().name_by_id(
                    'biosconfig', effective_biosconfigid) or '!!Invalid!!'
            if node['biosconfigid']:
                node['_biosconfig_source'] = 'node'
                node['_override'] = True
            elif node.get('group_biosconfigid'):
                node['_biosconfig_source'] = 'group'
            if 'group_biosconfigid' in node:
                del node['group_biosconfigid']
            del node['biosconfigid']
            # unmanaged_bmc_users inherits node -> group -> bmcsetup -> None
            unmanaged = node['unmanaged_bmc_users']
            unmanaged_source = 'node'
            if not unmanaged:
                unmanaged = node.get('group_unmanaged_bmc_users')
                unmanaged_source = 'group'
            if not unmanaged and effective_bmcsetupid:
                if bmcsetup:
                    unmanaged = bmcsetup[0]['unmanaged_bmc_users']
                    unmanaged_source = 'bmcsetup'
            node['unmanaged_bmc_users'] = unmanaged or None
            node['_unmanaged_bmc_users_source'] = unmanaged_source if unmanaged else 'default'
            if unmanaged and unmanaged_source == 'node':
                node['_override'] = True
            if 'group_unmanaged_bmc_users' in node:
                del node['group_unmanaged_bmc_users']
            #---
            if node['osimagetagid']:
                node['osimagetag'] = Database().name_by_id('osimagetag', node['osimagetagid']) or 'default'
                node['_osimagetag_source'] = 'node'
                node['_override'] = True
            elif 'group_osimagetagid' in node and node['group_osimagetagid']:
                node['osimagetag'] = Database().name_by_id('osimagetag', node['group_osimagetagid']) or 'default'
                node['_osimagetag_source'] = 'group'
            else:
                node['osimagetag'] = 'default'
                node['_osimagetag_source'] = 'default'
            if 'osimagetagid' in node:
                del node['osimagetagid']
            if 'group_osimagetagid' in node:
                del node['group_osimagetagid']
            #---
            node['switch'] = None
            if node['switchid']:
                node['switch'] = Database().name_by_id('switch', node['switchid'])
            node['cloud'] = None
            if node['cloudid']:
                node['cloud'] = Database().name_by_id('cloud', node['cloudid'])
            #---
            if not node['groupid']:
                node['group'] = '!!Invalid!!'
            elif not 'group' in node:
                node['group'] = '!!Invalid!!'

            cluster = Database().get_record(table='cluster')
            if cluster:
                node['cluster_provision_method'] = cluster[0]['provision_method']
                node['cluster_provision_fallback'] = cluster[0]['provision_fallback']
                node['cluster_install_mode'] = cluster[0]['install_mode']
                node['cluster_mounts'] = cluster[0]['mounts']

            # What's configured for the node, or the group, or a default fallback
            items = {
                # 'prescript': '<empty>',
                # 'partscript': '<empty>',
                # 'postscript': '<empty>',
                'setupbmc': False,
                'netboot': False,
                'bootmenu': False,
                'roles': None,
                'scripts': None,
                'profiles': None,
                'provision_method': 'torrent',
                'provision_fallback': 'http',
                'provision_interface': 'BOOTIF',
                'kerneloptions': None,
                'ipxe_kernel': 'default',
                # a node that predates the install-model, or never set it, must keep the
                # classic installer. every other install_mode value is an lpart mode.
                'install_mode': 'legacy'
            }
            for key, value in items.items():
                if 'cluster_'+key in node and isinstance(value, bool):
                    node['cluster_'+key] = str(Helper().make_bool(node['cluster_'+key]))
                if 'osimage_'+key in node and isinstance(value, bool):
                    node['osimage_'+key] = str(Helper().make_bool(node['osimage_'+key]))
                if 'group_'+key in node and isinstance(value, bool):
                    node['group_'+key] = str(Helper().make_bool(node['group_'+key]))
                if key in alt_source and alt_source[key] and key in node:
                    node['_'+key+'_source'] = alt_source[key]
                elif 'cluster_'+key in node and node['cluster_'+key] and ((not 'group_'+key in node) or (not node['group_'+key])) and not node[key]:
                    node[key] = node['cluster_'+key] or str(value)
                    node['_'+key+'_source'] = 'cluster'
                elif 'osimage_'+key in node and node['osimage_'+key] and not node[key]:
                    node[key] = node['osimage_'+key] or str(value)
                    node['_'+key+'_source'] = 'osimage'
                elif 'group_'+key in node and node['group_'+key] and not node[key]:
                    node[key] = node['group_'+key] or str(value)
                    node['_'+key+'_source'] = 'group'
                elif value is None and node[key] is None:
                    node['_'+key+'_source'] = 'default'
                elif node[key]:
                    if isinstance(value, bool):
                        node[key] = str(Helper().make_bool(node[key]))
                    node['_'+key+'_source'] = 'node'
                    node['_override'] = True
                else:
                    if isinstance(value, bool):
                        node[key] = str(Helper().make_bool(node[key]))
                    else:
                        node[key] = node[key] or str(value)
                    node['_'+key+'_source'] = 'default'
                if 'osimage_'+key in node:
                    del node['osimage_'+key]
                if 'group_'+key in node:
                    del node['group_'+key]
                if 'cluster_'+key in node:
                    del node['cluster_'+key]
            # same as above but now specifically base64
            b64items = {key: '' for key in ['prescript', 'partscript', 'postscript'] + NODE_DOCUMENTS}
            try:
                for key, value in b64items.items():
                    if 'group_'+key in node and node['group_'+key] and not node[key]:
                        node[key] = node['group_'+key]
                        node['_'+key+'_source'] = 'group'
                    elif 'cluster_'+key in node and node['cluster_'+key] and not node[key]:
                        node[key] = node['cluster_'+key]
                        node['_'+key+'_source'] = 'cluster'
                    elif node[key]:
                        node['_'+key+'_source'] = 'node'
                        node['_override'] = True
                    else:
                        default_str = str(value)
                        default_data = b64encode(default_str.encode())
                        default_data = default_data.decode("ascii")
                        node[key] = default_data
                        node['_'+key+'_source'] = 'default'
                    if 'group_'+key in node:
                        del node['group_'+key]
                    if 'cluster_'+key in node:
                        del node['cluster_'+key]
            except Exception as exp:
                self.logger.error(f"{exp}")

            for my_tpm in ['tpm_uuid','tpm_sha256','tpm_pubkey']:
                if not node[my_tpm]:
                    node[my_tpm]=None

            del node['id']
            del node['bmcsetupid']
            del node['groupid']
            del node['osimageid']
            del node['switchid']
            del node['cloudid']

            node['status'] = None
            monitoring = Database().get_record(table='monitor', where=f"tableref='node' AND tablerefid='{nodeid}'")
            if monitoring:
                node['status'], *_ = Monitor().installer_state(monitoring[0]['state'], reason=monitoring[0]['status'])
            node['service'] = Helper().make_bool(node['service'])
            node['setupbmc'] = Helper().make_bool(node['setupbmc'])
            node['setupredfish'] = Helper().make_bool(node.get('setupredfish'))
            node['hostname'] = nodename

            node['interfaces'] = []
            all_node_interfaces_by_name = {}
            all_node_interfaces = Database().get_record(table='nodeinterface', where=f"nodeinterface.nodeid='{nodeid}'")
            if all_node_interfaces:
                all_node_interfaces_by_name = Helper().convert_list_to_dict(all_node_interfaces, 'interface')
            node_interface = Database().get_record_join(
                [
                    'nodeinterface.interface',
                    'ipaddress.ipaddress',
                    'ipaddress.ipaddress_ipv6',
                    'ipaddress.dhcp',
                    'nodeinterface.macaddress',
                    'nodeinterface.mtu',
                    'network.name as network',
                    'nodeinterface.vlanid',
                    'nodeinterface.vlan_parent',
                    'nodeinterface.bond_mode',
                    'nodeinterface.bond_slaves',
                    'nodeinterface.options',
                    'network.dhcp as networkdhcp',
                    'network.dhcp_nodes_in_pool'
                ],
                ['network.id=ipaddress.networkid', 'ipaddress.tablerefid=nodeinterface.id'],
                ['tableref="nodeinterface"', f"nodeinterface.nodeid='{nodeid}'"]
            )
            if node_interface:
                for interface in node_interface:
                    interface_name, *_ = node['provision_interface'].split(' ') + [None]
                    # we skim off parts that we added for clarity in above section
                    # (e.g. (default)). also works if there's no additional info
                    if interface['interface'] == interface_name and interface['network']:
                        # if it is my prov interface then it will get that domain as a FQDN.
                        node['hostname'] = nodename + '.' + interface['network']
                    interface['dhcp'] = Helper().make_bool(interface['dhcp'])
                    for item in ['options','mtu','vlanid','vlan_parent','bond_mode','bond_slaves','ipaddress','ipaddress_ipv6']:
                        if not interface[item]:
                            del interface[item]
                    if 'vlan_parent' in interface and 'vlanid' not in interface:
                        del interface['vlan_parent']
                    if interface['dhcp_nodes_in_pool'] and interface['networkdhcp'] and interface['dhcp']:
                        if 'ipaddress_ipv6' in interface:
                            del interface['ipaddress_ipv6']
                            interface['comment'] = 'ipaddress configured but ignored using dhcp and dhcp_nodes_in_pool set'
                        if 'ipaddress' in interface:
                            del interface['ipaddress']
                            interface['comment'] = 'ipaddress configured but ignored using dhcp and dhcp_nodes_in_pool set'
                    elif (not 'ipaddress' in interface) and (not 'ipaddress_ipv6' in interface):
                        interface['ipaddress'] = '!!Invalid!!'
                    if not interface['dhcp']:
                        del interface['dhcp']
                    elif not interface['networkdhcp']:
                        interface['comment'] = 'dhcp configured but ignored with network having dhcp disabled'
                    del interface['dhcp_nodes_in_pool']
                    del interface['networkdhcp']
                    node['interfaces'].append(interface)
                    if interface['interface'] in all_node_interfaces_by_name.keys():
                        del all_node_interfaces_by_name[interface['interface']]
            # for incomplete interfaces
            for empty_interface in all_node_interfaces_by_name.keys():
                interface = all_node_interfaces_by_name[empty_interface]
                del interface['id']
                del interface['nodeid']
                if not interface['options']:
                    del interface['options']
                node['interfaces'].append(interface)

            node['profiles'] = ','.join(Profile().profile_names(node['profiles']))
            response['config']['node'][nodename] = node
            status = True
        else:
            response = f'Node {name} is not available'
        return status, response



    def _own_or_effective_mounts(self, name=None):
        """The node's own document, or, when it has none, what it resolves to and
        where that came from: an add on a node without a document starts from the
        entries it currently sees, so it keeps them, and owns the copy from then on."""
        nodes = Database().get_record(table='node', where=f"name = '{name}'")
        if not nodes:
            return None, None, f'Node {name} is not present in database'
        own = nodes[0].get('mounts') or ''
        if own:
            return own, None, None
        status, response = self.get_node(name)
        detail = ((response or {}).get('config', {}).get('node', {}) if status is True else {})
        detail = detail.get(name) or (next(iter(detail.values()), {}) if detail else {})
        effective = detail.get('mounts') or ''
        return effective, (detail.get('_mounts_source') if effective else None), None

    def _envelope(self, name=None, request_data=None):
        """What the caller sent for this node, out of the config envelope."""
        try:
            return request_data['config']['node'][name]
        except (KeyError, TypeError):
            return None

    def update_mount(self, name=None, request_data=None):
        """Add one entry to the node's mounts document, or replace the one at its
        path. Validation, the clash check and the render come from update_node."""
        data = self._envelope(name, request_data)
        if not data or not data.get('mount'):
            return False, 'Invalid request: a mount entry is needed'
        own, copied_from, error = self._own_or_effective_mounts(name)
        if error:
            return False, error
        try:
            value = upsert_entry(own, document_from_b64(data['mount']))
        except MountsInvalid as exp:
            return False, f'Invalid request: {exp}'
        if value == own:
            return True, 'Mounts document unchanged.'
        status, message = self.update_node(name, {'config': {'node': {name: {'mounts': value}}}})
        if status is True:
            # an add is a creation and answers with its message; a copied document is
            # the one thing the caller cannot see and is worth telling
            message = f"Mount {request_entry_path(data['mount'])} added to node {name}."
            if copied_from:
                message = f"{message} The {copied_from} mounts document was copied to node {name} first; it now deviates from it."
        return status, message

    def remove_mount(self, name=None, request_data=None):
        """Remove the entry at a path from the node's mounts document."""
        data = self._envelope(name, request_data)
        path = data.get('path') if data else None
        if not path:
            return False, 'Invalid request: a path is needed'
        own, copied_from, error = self._own_or_effective_mounts(name)
        if error:
            return False, error
        value, found = remove_entry(own, path)
        if not found:
            return False, f'Invalid request: no mount at {path} in the mounts document node {name} sees'
        status, message = self.update_node(name, {'config': {'node': {name: {'mounts': value}}}})
        if status is True:
            message = f"Mount {path} removed from node {name}."
            if copied_from:
                message = f"{message} The {copied_from} mounts document was copied to node {name} first; it now deviates from it."
        return status, message

    def assign_profile(self, name=None, request_data=None):
        """Add one profile to the node's own assignments. Profiles stack, so this
        never touches the group's."""
        return self._change_profiles(name, request_data, assign=True)

    def unassign_profile(self, name=None, request_data=None):
        """Take one profile out of the node's own assignments."""
        return self._change_profiles(name, request_data, assign=False)

    def _change_profiles(self, name=None, request_data=None, assign=True):
        data = self._envelope(name, request_data)
        profile = data.get('profile') if data else None
        if not profile:
            return False, 'Invalid request: a profile name is needed'
        nodes = Database().get_record(table='node', where=f"name = '{name}'")
        if not nodes:
            return False, f'Node {name} is not present in database'
        names = Profile().profile_names(nodes[0].get('profiles'))
        if assign and profile in names:
            return True, f'Profile {profile} is already assigned to node {name}.'
        if not assign and profile not in names:
            return False, f'Invalid request: profile {profile} is not assigned to node {name}'
        names = names + [profile] if assign else [known for known in names if known != profile]
        status, message = self.update_node(name, {'config': {'node': {name: {'profiles': ','.join(names)}}}})
        if status is True:
            message = f"Profile {profile} assigned to node {name}." if assign else f"Profile {profile} removed from node {name}."
        return status, message

    @body_checked('node', lists=('interfaces',))
    def update_node(self, name=None, request_data=None):
        """
        This method will return update requested node.
        """
        data = {}
        items = {
            # 'setupbmc': False,
            # 'netboot': False,
            # 'bootmenu': False,
            'service': False,
        }
        # minimal required items with defaults. we do inherit things from e.g. groups. but that's
        # real time and not here
        create, update = False, False
        status = False
        needs_rewrite = False
        response = "Internal error"
        if request_data:
            data = request_data['config']['node'][name]
            for item in ['disklayout','mounts','scripts','roles','profiles','provision_method','provision_fallback']:
                if item in data:
                    data[item] = Helper().make_text(data[item])
            # Validate a disklayout the operator is SETTING here, at store time,
            # before it can reach a node. This is the daemon half of the
            # two-location check (the node's Go validator is the other): a sound
            # subset that rejects the common authoring mistakes -- malformed JSON,
            # unknown keys, missing required fields, bad enums, non-/dev devices --
            # with a clear message. Only the incoming value is checked; inherited
            # or already-stored layouts are left untouched. The stored value is
            # base64, so decode first; a value we cannot decode is left to the node.
            if data.get('disklayout'):
                try:
                    disklayout_json = b64decode(data['disklayout']).decode('utf-8')
                except (ValueError, UnicodeDecodeError):
                    disklayout_json = None
                if disklayout_json:
                    try:
                        validate_disklayout(disklayout_json)
                    except DisklayoutInvalid as exp:
                        return False, f'Invalid request: {exp}'
            # same for a mounts document: the grammar is checked here, once, for every
            # client; an export may only name a controller or a node the stack knows
            mounts_changed = 'mounts' in data
            if data.get('mounts'):
                try:
                    validate_mounts(data['mounts'], MountsRender().server_names())
                except MountsInvalid as exp:
                    return False, f'Invalid request: {exp}'
                clash = MountsRender().clash(('node', name), data['mounts'])
                if clash:
                    return False, f'Invalid request: {clash}'
            node = Database().get_record(table='node', where=f"name = '{name}'")
            oldnodename, nodename_new = None, None
            if node:
                nodeid = node[0]['id']
                if 'newnodename' in data: # is mentioned as newhostname in design documents!
                    nodename_new = data['newnodename']
                    oldnodename = name
                    where = f"name = '{nodename_new}'"
                    node_check = Database().get_record(table='node', where=where)
                    if node_check:
                        return False, f'Invalid request: {nodename_new} already present in database'
                    data['name'] = data['newnodename']
                    del data['newnodename']
                    needs_rewrite = True
                update = True
            else:
                if 'newnodename' in data:
                    nodename_new = data['newnodename']
                    return False, 'Invalid request: newnodename is only allowed while update, rename or clone a node' 
                create = True

            for item in ['scripts','roles','provision_method','provision_fallback']:
                if item in data:
                    boot_plugins = Helper().plugin_finder(f'{self.plugins_path}/boot')
            for item in ['scripts','roles']:
                if item in data:
                    item_datas = data[item].replace(',,',',')
                    if item_datas:
                        for item_data in item_datas.split(','):
                            item_data = item_data.strip()
                            if item_data+'.py' not in boot_plugins['boot'][item]:
                                return False, f'Invalid request: plugin {item_data} does not exist'
            if 'profiles' in data and data['profiles']:
                known_profiles = [prof['name'] for prof in Database().get_record(table='profile') or []]
                for item_data in data['profiles'].replace(' ',',').split(','):
                    item_data = item_data.strip()
                    if item_data and item_data not in known_profiles:
                        return False, f'Invalid request: profile {item_data} does not exist'
                # a name is what a human types, and it is only true at the moment it is
                # typed. The assignment keeps the reference, so a profile renamed later
                # stays applied here
                data['profiles'] = Profile().to_profile_ids(data['profiles'].replace(' ', ','))
            for item in ['provision_method','provision_fallback']:
                if item in data and data[item]:
                    if data[item]+'.py' not in boot_plugins['boot']['provision']:
                        return False, f'Invalid request: provisioning plugin {data[item]} does not exist'
            if 'ipxe_kernel' in data and data['ipxe_kernel']:
                data['ipxe_kernel'] = str(data['ipxe_kernel']).strip().lower()
                if data['ipxe_kernel'] not in ['default', 'alternative']:
                    return False, 'Invalid request: ipxe_kernel must be default or alternative'
            if 'ipxe_kernel' in data:
                # the iPXE binary is named per host in the DHCP configuration, so the
                # change reaches the node only once that is rendered again - also when
                # cleared, which hands the node the group's choice
                needs_rewrite = True
            if 'install_mode' in data and data['install_mode']:
                data['install_mode'] = str(data['install_mode']).strip().lower()
                if data['install_mode'] not in ['auto', 'sync', 'full', 'local', 'memboot', 'sanitize', 'legacy']:
                    return False, 'Invalid request: install_mode must be one of auto, sync, full, local, memboot, sanitize or legacy'
            if 'unmanaged_bmc_users' in data:
                value = str(data['unmanaged_bmc_users']).strip().lower()
                if value in ('', 'none', 'skip'):
                    data['unmanaged_bmc_users'] = ''
                elif value in ('disable', 'delete'):
                    data['unmanaged_bmc_users'] = value
                else:
                    return False, 'Invalid request: unmanaged_bmc_users must be disable, delete or empty'

            for key, value in items.items():
                if key in data:
                    data[key] = data[key] or value
                    if isinstance(value, bool):
                        data[key] = str(Helper().bool_to_string(data[key]))
                elif create:
                    data[key] = value
                    if isinstance(value, bool):
                        data[key] = str(Helper().bool_to_string(data[key]))
                if key in data and (not data[key]) and (key not in items):
                    del data[key]

            # we reset to make sure we don't assing something that won't work
            if 'osimage' in data:
                if data['osimage'] == "":
                    data['osimagetagid'] = ""
                else:
                    data['osimagetagid'] = "default"

            for key, value in NAME_REFERENCES.items():
                if key in data:
                    check_name = data[key]
                    if data[key] == "" and value is False:
                        data[key+'id'] = ""
                    else:
                        data[key+'id'] = Database().id_by_name(key, check_name)
                        if not data[key+'id']:
                            return False, f'Invalid request: {key} {check_name} is not known or valid'
                    del data[key]

            interfaces = None
            if 'interfaces' in data:
                interfaces = data['interfaces']
                needs_rewrite = True
                del data['interfaces']

            if 'osimagetag' in data:
                osimagetag = data['osimagetag']
                del data['osimagetag']
                if osimagetag == "":
                    data['osimagetagid'] = ""
                else:
                    osimagetagids = None
                    if 'osimageid' in data:
                        osimagetagids = Database().get_record(table='osimagetag', where=f"osimageid = '{data['osimageid']}' AND name = '{osimagetag}'")
                    elif node and node[0].get('osimageid'):
                        osimagetagids = Database().get_record(table='osimagetag', where=f"osimageid = '{node[0]['osimageid']}' AND name = '{osimagetag}'")
                    else:
                        # there is a race condition where someone changes the group AND sets a tag at the same time. ... who will do such a thing?? - Antoine
                        osimagetagids = Database().get_record_join(['osimagetag.id'],['osimagetag.osimageid=group.osimageid','group.id=node.groupid'],[f"node.name='{name}'",f"osimagetag.name='{osimagetag}'"])
                    if osimagetagids:
                        data['osimagetagid'] = osimagetagids[0]['id']
                    else:
                        return False, 'Invalid request: Unknown tag or osimage and tag not related'

            if 'roles' in data:
                if len(data['roles']) > 0:
                    temp = data['roles']
                    temp = temp.replace(' ',',')
                    data['roles'] = temp.replace(',,',',')
                else:
                    data['roles'] = None
            if 'profiles' in data:
                if len(data['profiles']) > 0:
                    temp = data['profiles']
                    temp = temp.replace(' ',',')
                    data['profiles'] = temp.replace(',,',',')
                else:
                    data['profiles'] = None
            if 'scripts' in data:
                if len(data['scripts']) > 0:
                    temp = data['scripts']
                    temp = temp.replace(' ',',')
                    data['scripts'] = temp.replace(',,',',')
                else:
                    data['scripts'] = None

            has_routes = 'routes' in data
            node_routes = data.pop('routes', None)
            node_columns = Database().get_columns('node')
            columns_check = Helper().compare_list(data, node_columns)
            if columns_check:
                if update:
                    # an update of interfaces or routes alone has no node column to write
                    if data:
                        where = [{"column": "id", "value": nodeid}]
                        Database().update('node', Helper().make_rows(data), where)
                    response = f'Node {name} updated successfully' + node_warning(node[0], data)
                    status = True
                    if nodeid and 'groupid' in data and node and len(node)>0 and 'groupid' in node[0]:
                        Interface().update_node_group_interface(nodeid=nodeid, groupid=data['groupid'], oldgroupid=node[0]['groupid'])
                if create:
                    if 'groupid' not in data:
                        # ai, we DO need this for new nodes...... kind of.
                        # we agreed on this. pending?
                        return False, 'Invalid request: group name is required for new nodes'
                    data['name'] = name
                    row = Helper().make_rows(data)
                    nodeid = Database().insert('node', Access().created_row('node', row))
                    response = f'Node {name} created successfully'
                    status = True

                    if nodeid and 'groupid' in data and data['groupid']:
                        Interface().update_node_group_interface(nodeid=nodeid, groupid=data['groupid'])

                if has_routes:
                    Route().reconcile('node', nodeid, node_routes)

                if interfaces:
                    result, message = Interface().change_node_interface(nodeid=nodeid, data=interfaces)
                    if result is False:
                        return False, f'{message}'

                # For now i have the below two disabled. it's testing. -Antoine aug 8 2023
                #Service().queue('dhcp', 'restart')
                #Service().queue('dhcp6', 'restart')
                #Service().queue('dns', 'reload')
                # below might look as redundant but is added to prevent a possible race condition
                # when many nodes are added in a loop.
                # the below tasks ensures that even the last node will be included in dhcp/dns
                if needs_rewrite:
                    Queue().add_task_to_queue(task='restart', param='dhcp',
                                          subsystem='housekeeper', request_id='__node_update__')
                    Queue().add_task_to_queue(task='restart', param='dhcp6',
                                          subsystem='housekeeper', request_id='__node_update__')
                    Queue().add_task_to_queue(task='reload', param='dns',
                                          subsystem='housekeeper', request_id='__node_update__')

                # ---- we call the node plugin - maybe someone wants to run something after create/update?
                Queue().add_task_to_queue(task='run_bulk', param='node:master',
                                          subsystem='housekeeper', request_id='__node_update__')
                if mounts_changed:
                    Service().queue('mounts', 'render')
                Profile().queue_node(nodename_new or name)
                group_details = Database().get_record_join(['group.name'],
                                                           ['group.id=node.groupid'],
                                                           [f"node.name='{name}'"])
                node_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
                node_plugin=Helper().plugin_load(node_plugins,'hooks/config','node')
                try:
                    if oldnodename and nodename_new:
                        node_plugin().rename(name=oldnodename, newname=nodename_new)
                    elif group_details:
                        if create:
                            node_plugin().postcreate(name=name, group=group_details[0]['name'])
                        elif update:
                            node_plugin().postupdate(name=name, group=group_details[0]['name'])
                except Exception as exp:
                    self.logger.error(f"{exp}")
            else:
                response = 'Invalid request: Columns are incorrect'
                status = False
        else:
            response = 'Invalid request: Did not receive data'
            status = False
        return status, response


    @body_checked('node', lists=('interfaces',))
    def clone_node(self, name=None, request_data=None):
        """This method will clone a node."""
        data = {}
        items = {'service': False}
        status=False
        response="Internal error"
        if request_data:
            if 'node' not in request_data['config'].keys():
                return False, 'Invalid Request'

            newnodename=None
            data = request_data['config']['node'][name]
            node = Database().get_record(table='node', where=f"name = '{name}'")
            if node:
                nodeid = node[0]['id']
                if 'newnodename' in data:
                    newnodename = data['newnodename']
                    where = f"name = '{newnodename}'"
                    node_check = Database().get_record(table='node', where=where)
                    if node_check:
                        return False, f'Invalid request: {newnodename} already present in database'
                    else:
                        data['name'] = data['newnodename']
                        del data['newnodename']
                else:
                    return False, 'Invalid request: Destination node name not supplied'
            else:
                return False, f'Invalid request: Source node {name} does not exist'

            del node[0]['id']
            del node[0]['status']
            # the key is that of the source's own TPM: the clone registers its own
            del node[0]['tpm_pubkey']
            for item in node[0]:
                if not item in data:  # we copy from another node unless we supply
                    data[item] = node[0][item]
                    if item in items and isinstance(items[item], bool):
                        data[item] = str(Helper().bool_to_string(data[item]))
                elif item in items:
                    data[item] = items[item]
                    if isinstance(items[item], bool):
                        data[item] = str(Helper().bool_to_string(data[item]))
                if (not data[item]) and (item not in items):
                    del data[item]

            for key, value in NAME_REFERENCES.items():
                if key in data:
                    check_name = data[key]
                    if data[key] == "" and value is False:
                        data[key+'id']=""
                    else:
                        data[key+'id'] = Database().id_by_name(key, check_name)
                        if not data[key+'id']:
                            return False, f'Invalid request: {key} {check_name} is not known or valid'
                    del data[key]
            interfaces = None
            if 'interfaces' in data:
                interfaces = data['interfaces']
                del data['interfaces']
            node_columns = Database().get_columns('node')
            columns_check = Helper().compare_list(data, node_columns)
            if columns_check:
                new_nodeid=None
                row = Helper().make_rows(data)
                new_nodeid = Database().insert('node', Access().created_row('node', row))
                if not new_nodeid:
                    return False, f'Internal error: Node {newnodename} is not created due to possible property clash'
                response = f'Node {newnodename} created successfully'
                status=True

                # ------ route couplings ------
                Route().copy_couplings('node', nodeid, new_nodeid)

                # ------ secrets ------
                secrets = Database().get_record(table='nodesecrets', where=f"nodeid = '{nodeid}'")
                for secret in secrets:
                    del secret['id']
                    secret['nodeid'] = new_nodeid
                    row = Helper().make_rows(secret)
                    result = Database().insert('nodesecrets', row)
                    if not result:
                        self.delete_node(new_nodeid)
                        return False, f'Internal error: Secrets copy for {newnodename} failed'

                # ------ interfaces -------
                node_interfaces = Database().get_record_join(
                    [
                        'nodeinterface.interface',
                        'ipaddress.ipaddress',
                        'ipaddress.ipaddress_ipv6',
                        'ipaddress.dhcp',
                        'nodeinterface.macaddress',
                        'nodeinterface.mtu',
                        'network.name as network',
                        'nodeinterface.vlanid',
                        'nodeinterface.vlan_parent',
                        'nodeinterface.bond_mode',
                        'nodeinterface.bond_slaves',
                        'nodeinterface.options'
                    ],
                    ['network.id=ipaddress.networkid', 'ipaddress.tablerefid=nodeinterface.id'],
                    ['tableref="nodeinterface"', f"nodeinterface.nodeid='{nodeid}'"]
                )
                # supplied by API
                if interfaces:
                    for interface in interfaces:
                        # Antoine
                        interface_name = interface['interface']
                        index = 0
                        for node_interface in node_interfaces:
                            # delete interfaces we overwrite
                            if interface_name == node_interface['interface']:
                                del node_interfaces[index]
                            index += 1
                        macaddress, networkname, options, mtu = None, None, None, None
                        ipaddress, dhcp, set_dhcp, vlanid = None, None, False, None
                        vlan_parent, bond_mode, bond_slaves = None, None, None
                        if 'macaddress' in interface.keys():
                            macaddress = interface['macaddress']
                        if 'mtu' in interface.keys():
                            mtu = interface['mtu']
                        if 'options' in interface.keys():
                            options = interface['options']
                        if 'network' in interface.keys():
                            networkname = interface['network']
                        if 'ipaddress' in interface.keys():
                            ipaddress = interface['ipaddress']
                        if 'vlanid' in interface.keys():
                            vlanid = interface['vlanid']
                        if 'vlan_parent' in interface.keys():
                            vlan_parent = interface['vlan_parent']
                        if 'bond_mode' in interface.keys():
                            bond_mode = interface['bond_mode']
                        if 'bond_slaves' in interface.keys():
                            bond_slaves = interface['bond_slaves']
                            bond_slaves = bond_slaves.replace(' ',',')
                            bond_slaves = bond_slaves.replace(',,',',')
                        if 'dhcp' in interface.keys():
                            dhcp = Helper().bool_to_string(interface['dhcp'])
                            set_dhcp = True
                        result, message = Config().node_interface_config(
                            nodeid=new_nodeid,
                            interface_name=interface_name,
                            macaddress=macaddress,
                            mtu=mtu,
                            vlanid=vlanid,
                            vlan_parent=vlan_parent,
                            bond_mode=bond_mode,
                            bond_slaves=bond_slaves,
                            options=options
                        )
                        if result:
                            if networkname and not ipaddress:
                                where = f"name = '{networkname}'"
                                network = Database().get_record(table='network', where=where)
                                if network:
                                    if network[0]['dhcp'] and network[0]['dhcp_nodes_in_pool']:
                                        dhcp = 1 # forced!
                                        set_dhcp = True
                                    else:
                                        if network[0]['network']:
                                            ips = Config().get_all_occupied_ips_from_network(networkname)
                                            avail = Helper().get_available_ip(
                                                network[0]['network'],
                                                network[0]['subnet'],
                                                ips, ping=True
                                            )
                                            if avail:
                                                ipaddress = avail
                                        # IPv6 as alternative
                                        if network[0]['network_ipv6']:
                                            ips = Config().get_all_occupied_ips_from_network(networkname,'ipv6')
                                            avail = Helper().get_available_ip(
                                                network[0]['network_ipv6'],
                                                network[0]['subnet_ipv6'],
                                                ips, ping=True
                                            )
                                            if avail:
                                                ipaddress = avail

                            if networkname and set_dhcp:
                                result, message = Config().node_interface_dhcp_config(
                                    new_nodeid,
                                    interface_name,
                                    dhcp,
                                    networkname
                                )

                            if networkname and (ipaddress or dhcp):
                                if ipaddress:
                                    result, message = Config().node_interface_ipaddress_config(
                                        new_nodeid,
                                        interface_name,
                                        ipaddress,
                                        networkname
                                    )
                            else:
                                self.delete_node(new_nodeid)
                                return False, f"Invalid request: Interface {interface_name} creation failed. Network and/or ip address missing or incorrect"
                        if result is False:
                            self.delete_node(new_nodeid)
                            return False, f'{message}'

                # what we have in the database
                for node_interface in node_interfaces:
                    interface_name = node_interface['interface']
                    interface_mtu = node_interface['mtu']
                    interface_vlanid = node_interface['vlanid']
                    interface_vlan_parent = node_interface['vlan_parent']
                    interface_bond_mode = node_interface['bond_mode']
                    interface_bond_slaves = node_interface['bond_slaves']
                    interface_options = node_interface['options']
                    interface_dhcp = node_interface['dhcp']
                    result, message = Config().node_interface_config(
                        nodeid=new_nodeid,
                        interface_name=interface_name,
                        macaddress=None,
                        mtu=interface_mtu,
                        vlanid=interface_vlanid,
                        vlan_parent=interface_vlan_parent,
                        bond_mode=interface_bond_mode,
                        bond_slaves=interface_bond_slaves,
                        options=interface_options
                    )
                    if result and 'ipaddress' in node_interface.keys():
                        if 'network' in node_interface.keys():
                            networkname = node_interface['network']
                            where = f"name = '{networkname}'"
                            network = Database().get_record(table='network', where=where)
                            if network:
                                if network[0]['dhcp'] and network[0]['dhcp_nodes_in_pool']:
                                    interface_dhcp = 1
                                else:
                                    if network[0]['network']:
                                        ips = Config().get_all_occupied_ips_from_network(networkname)
                                        avail = Helper().get_next_ip(node_interface['ipaddress'], ips, ping=True)
                                        if not avail:
                                            avail = Helper().get_available_ip(
                                                network[0]['network'],
                                                network[0]['subnet'],
                                                ips, ping=True
                                            )

                                        if avail:
                                            result, message = Config().node_interface_ipaddress_config(
                                                new_nodeid,
                                                interface_name,
                                                avail,
                                                networkname
                                            )
                                            if result is False:
                                                self.delete_node(new_nodeid)
                                                return False, f'{message}'
                                    # IPv6
                                    if network[0]['network_ipv6']:
                                        ips = Config().get_all_occupied_ips_from_network(networkname,'ipv6')
                                        avail = Helper().get_next_ip(node_interface['ipaddress_ipv6'], ips, ping=True)
                                        if not avail:
                                            avail = Helper().get_available_ip(
                                                network[0]['network_ipv6'],
                                                network[0]['subnet_ipv6'],
                                                ips, ping=True
                                            )

                                        if avail:
                                            result, message = Config().node_interface_ipaddress_config(
                                                new_nodeid,
                                                interface_name,
                                                avail,
                                                networkname
                                            )
                                            if result is False:
                                                self.delete_node(new_nodeid)
                                                return False, f'{message}'
                                # DHCP
                                if interface_dhcp:
                                    result, message = Config().node_interface_dhcp_config(
                                        new_nodeid,
                                        interface_name,
                                        interface_dhcp,
                                        networkname
                                    )
                                    if result is False:
                                        self.delete_node(new_nodeid)
                                        return False, f'{message}'
                    if result is False:
                        self.delete_node(new_nodeid)
                        if isinstance(message, str):
                            return False, f'Invalid request: Interface {interface_name} creation failed: {message}'
                        return False, f'Invalid request: Interface {interface_name} creation failed'
                # Service().queue('dhcp','restart')
                # Service().queue('dhcp6','restart')
                # do we need dhcp restart? MAC is wiped on new NIC so no real need i guess. pending
                #Service().queue('dns','reload')
                #Queue().add_task_to_queue(task='restart', param='dhcp',
                #                          subsystem='housekeeper', request_id='__node_clone__')
                #Queue().add_task_to_queue(task='restart', param='dhcp6',
                #                          subsystem='housekeeper', request_id='__node_clone__')
                Queue().add_task_to_queue(task='reload', param='dns',
                                          subsystem='housekeeper', request_id='__node_clone__')

                # ---- we call the node plugin - maybe someone wants to run something after clone?
                Queue().add_task_to_queue(task='run_bulk', param='node:master',
                                          subsystem='housekeeper', request_id='__node_clone__')
                group_details = Database().get_record_join(['group.name'],
                                                           ['group.id=node.groupid'],
                                                           [f"node.name='{newnodename}'"])
                if group_details:
                    node_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
                    node_plugin=Helper().plugin_load(node_plugins,'hooks/config','node')
                    try:
                        node_plugin().postcreate(name=newnodename, group=group_details[0]['name'])
                    except Exception as exp:
                        self.logger.error(f"{exp}")
            else:
                response = 'Invalid request: Columns are incorrect'
                status=False
        else:
            response = 'Invalid request: Did not receive data'
            status=False
        return status, response


    def delete_node_by_name(self, name=None):
        """
        This method will delete a node by name.
        """
        status=False
        response = f'Node {name} not present in database'
        node = Database().get_record(table='node', where=f"name = '{name}'")
        if node:
            status, response=self.delete_node(node[0]['id'])
        return status, response


    def delete_node(self, nodeid=None):
        """
        This method will delete a node.
        """
        status=False
        response="Internal error"
        node = Database().get_record(table='node', where=f"id = '{nodeid}'")
        if node:
            name = node[0]['name']
            Database().delete_row('node', [{"column": "id", "value": nodeid}])
            ipaddress = Database().get_record_join(
                ['ipaddress.id'],
                ['ipaddress.tablerefid=nodeinterface.id'],
                ['tableref="nodeinterface"',f"nodeinterface.nodeid='{nodeid}'"]
            )
            if ipaddress:
                for node_ip in ipaddress:
                    Database().delete_row('ipaddress', [{"column": "id", "value": node_ip['id']}])
            Database().delete_row('nodeinterface', [{"column": "nodeid", "value": nodeid}])
            Database().delete_row('nodesecrets', [{"column": "nodeid", "value": nodeid}])
            Profile().clear_outcome(nodeid)
            Database().delete_row('rackinventory', [{"column": "tablerefid", "value": nodeid},
                                                    {"column": "tableref", "value": "node"}])
            Database().delete_row('nodeinventory', [{"column": "nodeid", "value": nodeid}])
            Database().delete_row('nodeinventorydisk', [{"column": "nodeid", "value": nodeid}])
            Database().delete_row('nodeinventorygpu', [{"column": "nodeid", "value": nodeid}])
            Database().delete_row('nodeinventorynic', [{"column": "nodeid", "value": nodeid}])
            Route().delete_couplings('node', nodeid)
            # for now i have disabled the below two lines for testing purposes. Antoine Aug 8 2023
            #Service().queue('dns', 'resload')
            #Service().queue('dhcp', 'restart')
            #Service().queue('dhcp6', 'restart')
            # below might look redundant but is added to prevent a possible race condition
            # when many nodes are added in a loop.
            # the below tasks ensures that even the last node will be included in dhcp/dns
            Queue().add_task_to_queue(task='restart', param='dhcp',
                                      subsystem='housekeeper', request_id='__node_delete__')
            Queue().add_task_to_queue(task='restart', param='dhcp6',
                                      subsystem='housekeeper', request_id='__node_delete__')
            Queue().add_task_to_queue(task='reload', param='dns',
                                      subsystem='housekeeper', request_id='__node_delete__')
            response = f'Node {name} with all its interfaces removed'
            status=True
            # ---- we call the node plugin - maybe someone wants to run something after delete?
            Queue().add_task_to_queue(task='run_bulk', param='node:master',
                                      subsystem='housekeeper', request_id='__node_delete__')
            node_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
            node_plugin=Helper().plugin_load(node_plugins,'hooks/config','node')
            try:
                node_plugin().delete(name=name)
            except Exception as exp:
                self.logger.error(f"{exp}")
        else:
            response = f'Node not present in database'
            status=False
        return status, response
