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
Group Class have all kind of group operations.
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
from utils.osimagefilter import DEFAULT_B64 as DEFAULT_OSIMAGE_FILTER
from utils.mountsrender import MountsRender
from utils.service import Service
from concurrent.futures import ThreadPoolExecutor
from utils.database import Database
from utils.log import Log
from utils.config import Config
from utils.queue import Queue
from utils.helper import Helper
from utils.installmode import group_warning
from base.profile import Profile
from base.route import Route
from common.constant import CONSTANT
from utils.access import Access
from common.validate_body import body_checked

# The fields a group can hold in its own right rather than inherit, and which
# therefore mean the group deviates from what it would otherwise be given.
# One list: the listing and the single read must answer the same question.
OVERRIDABLE = ['provision_interface', 'provision_method', 'provision_fallback',
               'kerneloptions', 'ipxe_kernel', 'unmanaged_bmc_users', 'mounts',
               'install_mode']

# The named things a group points at: the key the payload carries, the table that
# name belongs to, how that table is spelled when we have to say it is missing, and
# whether a supplied value may be empty.
# True means: cannot be empty if supplied. False means: can only be empty or correct
# The payload key carries a 'name' suffix where the column does not, so the table is
# named here rather than guessed from the key.
NAME_REFERENCES = {
    'bmcsetupname':     ('bmcsetup', 'BMC Setup', True),
    'redfishsetupname': ('redfishsetup', 'Redfish Setup', False),
    'osimage':          ('osimage', 'OSimage', True),
    'biosconfig':       ('biosconfig', 'BIOS Configuration', False),
}


class Group():
    """
    This class is responsible for all operations on groups.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()
        self.plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]


    def get_all_group(self):
        """
        This method will return all the groups in detailed format.
        """
        osimages = Database().get_record(table='osimage')
        bmcsetups = Database().get_record(table='bmcsetup')
        osimage = Helper().convert_list_to_dict(osimages, 'id')
        bmcsetup = Helper().convert_list_to_dict(bmcsetups, 'id')
        groups = Access().visible('group', Database().get_record(table='group', orderby='name'))
        if groups:
            response = {'config': {'group': {} }}
            for group in groups:
                name = group['name']
                group_id = group['id']
                group_route_names = Route().assigned_names('group', group_id)
                if group_route_names:
                    group['routes'] = ', '.join(group_route_names)
                    group['_routes_source'] = 'group'
                else:
                    network_route_names = Route().network_route_names(Route().network_ids_for_group(group_id))
                    if network_route_names:
                        group['routes'] = ', '.join(network_route_names)
                        group['_routes_source'] = 'network'
                    else:
                        group['routes'] = None
                group['_override'] = False
                if group.get('_routes_source') == 'group':
                    group['_override'] = True
                for key in OVERRIDABLE:
                    if key in group and group[key]:
                        group['_override'] = True
                group_interface = Database().get_record_join(
                    ['groupinterface.interface','network.name as network',
                     'groupinterface.vlanid', 'groupinterface.vlan_parent',
                     'groupinterface.bond_mode', 'groupinterface.bond_slaves',
                     'groupinterface.options', 'groupinterface.dhcp',
                     'groupinterface.mtu', 'network.dhcp as networkdhcp'],
                    ['network.id=groupinterface.networkid'],
                    [f"groupid = '{group_id}'"]
                )
                if group_interface:
                    group['interfaces'] = []
                    for interface in group_interface:
                        for item in ['options','mtu','vlanid','vlan_parent','bond_mode','bond_slaves']:
                            if not interface[item]:
                                del interface[item]
                        interface['dhcp'] = Helper().make_bool(interface['dhcp']) or False
                        if not interface['dhcp']:
                            del interface['dhcp']
                        elif not interface['networkdhcp']:
                            interface['comment'] = 'dhcp configured but ignored with network having dhcp disabled'
                        del interface['networkdhcp']
                        group['interfaces'].append(interface)
                del group['id']
                group['setupbmc'] = Helper().make_bool(group['setupbmc'])
                group['setupredfish'] = Helper().make_bool(group.get('setupredfish'))
                group['netboot'] = Helper().make_bool(group['netboot'])
                group['bootmenu'] = Helper().make_bool(group['bootmenu'])
                group['osimage'] = None
                if group['osimageid'] and group['osimageid'] in osimage:
                    group['osimage'] = osimage[group['osimageid']]['name']
                    if not group['kerneloptions']:
                        group['kerneloptions'] = osimage[group['osimageid']]['kerneloptions']
                del group['osimageid']
                group['bmcsetupname'] = None
                if group['bmcsetupid'] and group['bmcsetupid'] in bmcsetup:
                    group['bmcsetupname'] = bmcsetup[group['bmcsetupid']]['name']
                    group['unmanaged_bmc_users'] = group['unmanaged_bmc_users'] or bmcsetup[group['bmcsetupid']]['unmanaged_bmc_users']
                del group['bmcsetupid']
                group['redfishsetupname'] = Database().name_by_id(
                    'redfishsetup', group['redfishsetupid']) or None
                del group['redfishsetupid']
                group['biosconfig'] = Database().name_by_id(
                    'biosconfig', group['biosconfigid']) or None
                del group['biosconfigid']
                # assignments hold ids; a human reading this wants the names, as
                # they are now rather than as they were when assigned
                group['profiles'] = ','.join(Profile().profile_names(group['profiles']))
                response['config']['group'][name] = group
        else:
            return False, 'No groups available'
        return True,response


    def get_group(self, name=None):
        """
        This method will return requested group in detailed format.
        """
        # things we have to set for a group
        items = {
            # 'prescript': '<empty>',
            # 'partscript': '<empty>',
            # 'postscript': '<empty>',
            'setupbmc':False,
            'netboot':False,
            'bootmenu':False,
            'provision_interface':'BOOTIF',
            'provision_method': 'torrent',
            'provision_fallback': 'http',
            'kerneloptions': None,
            'ipxe_kernel': 'default',
            'unmanaged_bmc_users': None,
            # a group that predates the install-model, or never set it, must keep the
            # classic installer. every other install_mode value is an lpart mode.
            'install_mode': 'legacy'
        }
        # same as above but now specifically base64
        b64items = {'prescript': '', 'partscript': '', 'postscript': '',
                    'disklayout': '', 'osimage_filter': '', 'mounts': ''}
        cluster = Database().get_record(table='cluster')
        groups = Access().visible('group', Database().get_record(table='group', where=f"name = '{name}'"))
        if groups:
            response = {'config': {'group': {} }}
            group = groups[0]
            group_id = group['id']
            group_route_names = Route().assigned_names('group', group_id)
            if group_route_names:
                group['routes'] = ', '.join(group_route_names)
                group['_routes_source'] = 'group'
            else:
                network_route_names = Route().network_route_names(Route().network_ids_for_group(group_id))
                if network_route_names:
                    group['routes'] = ', '.join(network_route_names)
                    group['_routes_source'] = 'network'
                else:
                    group['routes'] = None
            osimage = None
            group['_override'] = False
            if group.get('_routes_source') == 'group':
                group['_override'] = True
            group['osimage'] = None
            if group['osimageid']:
                osimage = Database().get_record(table='osimage', where=f"id = '{group['osimageid']}'")
                if osimage:
                    group['osimage'] = osimage[0]['name']
            group['bmcsetupname'] = None
            bmcsetup = None
            if group['bmcsetupid']:
                bmcsetup = Database().get_record(table='bmcsetup', where=f"id = '{group['bmcsetupid']}'")
                if bmcsetup:
                    group['bmcsetupname'] = bmcsetup[0]['name']
                else:
                    group['bmcsetupname'] = '!!Invalid!!'
            group['redfishsetupname'] = None
            if group['redfishsetupid']:
                group['redfishsetupname'] = Database().name_by_id(
                    'redfishsetup', group['redfishsetupid']) or '!!Invalid!!'
            group['biosconfig'] = None
            if group['biosconfigid']:
                group['biosconfig'] = Database().name_by_id(
                    'biosconfig', group['biosconfigid']) or '!!Invalid!!'

            group_interface = Database().get_record_join(
                [
                    'groupinterface.interface',
                    'network.name as network',
                    'groupinterface.mtu',
                    'groupinterface.vlanid',
                    'groupinterface.vlan_parent',
                    'groupinterface.bond_mode',
                    'groupinterface.bond_slaves',
                    'groupinterface.options',
                    'groupinterface.dhcp',
                    'network.dhcp as networkdhcp'
                ],
                ['network.id=groupinterface.networkid'],
                [f"groupid = '{group_id}'"]
            )
            if group_interface:
                group['interfaces'] = []
                for interface in group_interface:
                    for item in ['options','mtu','vlanid','vlan_parent','bond_mode','bond_slaves']:
                        if not interface[item]:
                            del interface[item]
                    interface['dhcp'] = Helper().make_bool(interface['dhcp']) or False
                    if not interface['dhcp']:
                        del interface['dhcp']
                    elif not interface['networkdhcp']:
                        interface['comment'] = 'dhcp configured but ignored with network having dhcp disabled'
                    del interface['networkdhcp']
                    group['interfaces'].append(interface)
            del group['id']
            for key, value in items.items():
                if key in cluster[0] and ((not key in group) or (not group[key])):
                    if isinstance(value, bool):
                        cluster[0][key] = str(Helper().make_bool(cluster[0][key]))
                    group[key] = str(cluster[0][key])
                    group['_'+key+'_source'] = 'cluster'
                elif osimage and key in osimage[0] and ((not key in group) or (not group[key])):
                    if isinstance(value, bool):
                        osimage[0][key] = str(Helper().make_bool(osimage[0][key]))
                    group[key] = str(osimage[0][key])
                    group['_'+key+'_source'] = 'osimage'
                elif bmcsetup and key in bmcsetup[0] and ((not key in group) or (not group[key])):
                    if isinstance(value, bool):
                        bmcsetup[0][key] = str(Helper().make_bool(bmcsetup[0][key]))
                    group[key] = str(bmcsetup[0][key])
                    group['_'+key+'_source'] = 'bmcsetup'
                elif key in group and group[key]:
                    if isinstance(value, bool):
                        group[key] = str(Helper().make_bool(group[key]))
                    group['_'+key+'_source'] = 'group'
                    group[key] = group[key] or str(value)
                    if key in OVERRIDABLE:
                        group['_override'] = True
                else:
                    group[key] = str(value)
                    group['_'+key+'_source'] = 'default'
            try:
                for key, value in b64items.items():
                    default_str = str(value)
                    default_data = b64encode(default_str.encode())
                    default_data = default_data.decode("ascii")
                    if key in group and group[key]:
                        group[key] = group[key] or default_data
                        group['_'+key+'_source'] = 'group'
                        if key in OVERRIDABLE:
                            group['_override'] = True
                    elif cluster and cluster[0].get(key):
                        group[key] = cluster[0][key]
                        group['_'+key+'_source'] = 'cluster'
                    else:
                        group[key] = default_data
                        group['_'+key+'_source'] = 'default'
            except Exception as exp:
                self.logger.error(f"{exp}")

            if osimage and osimage[0]['imagefile'] and osimage[0]['imagefile'] == 'kickstart':
                group['provision_method'] = 'kickstart'
                group['_provision_method_source'] = 'osimage'
                group['provision_fallback'] = None
                group['_provision_fallback_source'] = 'osimage'
            del group['osimageid']
            del group['bmcsetupid']
            del group['redfishsetupid']
            del group['biosconfigid']
            # ---
            if group['osimagetagid']:
                group['osimagetag'] = Database().name_by_id('osimagetag', group['osimagetagid']) or 'default'
            else:
                group['osimagetag'] = 'default'
            del group['osimagetagid']
            group['_osimage_source'] = 'group'
            group['_bmcsetupname_source'] = 'group'
            group['_redfishsetupname_source'] = 'group'
            group['_biosconfig_source'] = 'group'
            group['_osimagetag_source'] = 'group'
            if group['osimagetag'] == 'default':
                group['_osimagetag_source'] = 'default'
            # ---
            group['profiles'] = ','.join(Profile().profile_names(group['profiles']))
            response['config']['group'][name] = group
        else:
            response = f'No group {name} available'
            return False,response
        return True,response


    def get_group_member(self, name=None):
        """
        This method will return all the list of all the member node names for a group.
        """
        status=False
        groups = Database().get_record(table='group', where=f"name = '{name}'")
        if groups:
            group = groups[0]
            groupid = group['id']
            response = {'config': {'group': {name: {'members': []}} }}
            node_list = Database().get_record(table='node', where=f"groupid = '{groupid}'")
            if node_list:
                nodes = []
                for node in node_list:
                    nodes.append(node['name'])
                nodes = Access().visible_names('node', nodes)
                response['config']['group'][name]['members'] = nodes
                status=True
            else:
                self.logger.error(f'Group {name} has no member node.')
                response = f'Group {name} has no member node'
                status=False
        else:
            self.logger.error(f'Group {name} is not available.')
            response = f'Group {name} is not available'
            status=False
        return status, response


    def resolve_references(self, data=None):
        """
        This method turns the names a group points at into the ids its columns hold,
        and returns why it could not when one of them does not resolve.

        Update and clone ask the same question of the same payload, so they ask it
        here: a reference that only one of them knows about is a reference the other
        one writes as a null.
        """
        for key, (table, label, required) in NAME_REFERENCES.items():
            if key not in data:
                continue
            supplied = data[key]
            if supplied == "" and not required:
                data[table + 'id'] = ""
            else:
                data[table + 'id'] = Database().id_by_name(table, supplied)
                if not data[table + 'id']:
                    return f'Invalid request: {label} {supplied} does not exist'
            del data[key]
        return None



    def _own_or_effective_mounts(self, name=None):
        """The group's own document, or, when it has none, what it resolves to and
        where that came from: an add on a group without a document starts from the
        entries it currently sees, so it keeps them, and owns the copy from then on."""
        nodes = Database().get_record(table='group', where=f"name = '{name}'")
        if not nodes:
            return None, None, f'Group {name} is not present in database'
        own = nodes[0].get('mounts') or ''
        if own:
            return own, None, None
        status, response = self.get_group(name)
        detail = ((response or {}).get('config', {}).get('group', {}) if status is True else {})
        detail = detail.get(name) or (next(iter(detail.values()), {}) if detail else {})
        effective = detail.get('mounts') or ''
        return effective, (detail.get('_mounts_source') if effective else None), None

    def _envelope(self, name=None, request_data=None):
        """What the caller sent for this group, out of the config envelope."""
        try:
            return request_data['config']['group'][name]
        except (KeyError, TypeError):
            return None

    def update_mount(self, name=None, request_data=None):
        """Add one entry to the group's mounts document, or replace the one at its
        path. Validation, the clash check and the render come from update_group."""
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
        status, message = self.update_group(name, {'config': {'group': {name: {'mounts': value}}}})
        if status is True:
            # an add is a creation and answers with its message; a copied document is
            # the one thing the caller cannot see and is worth telling
            message = f"Mount {request_entry_path(data['mount'])} added to group {name}."
            if copied_from:
                message = f"{message} The {copied_from} mounts document was copied to group {name} first; it now deviates from it."
        return status, message

    def remove_mount(self, name=None, request_data=None):
        """Remove the entry at a path from the group's mounts document."""
        data = self._envelope(name, request_data)
        path = data.get('path') if data else None
        if not path:
            return False, 'Invalid request: a path is needed'
        own, copied_from, error = self._own_or_effective_mounts(name)
        if error:
            return False, error
        value, found = remove_entry(own, path)
        if not found:
            return False, f'Invalid request: no mount at {path} in the mounts document group {name} sees'
        status, message = self.update_group(name, {'config': {'group': {name: {'mounts': value}}}})
        if status is True:
            message = f"Mount {path} removed from group {name}."
            if copied_from:
                message = f"{message} The {copied_from} mounts document was copied to group {name} first; it now deviates from it."
        return status, message

    def assign_profile(self, name=None, request_data=None):
        """Add one profile to the group's own assignments. Profiles stack, so this
        never touches the cluster's."""
        return self._change_profiles(name, request_data, assign=True)

    def unassign_profile(self, name=None, request_data=None):
        """Take one profile out of the group's own assignments."""
        return self._change_profiles(name, request_data, assign=False)

    def _change_profiles(self, name=None, request_data=None, assign=True):
        data = self._envelope(name, request_data)
        profile = data.get('profile') if data else None
        if not profile:
            return False, 'Invalid request: a profile name is needed'
        nodes = Database().get_record(table='group', where=f"name = '{name}'")
        if not nodes:
            return False, f'Group {name} is not present in database'
        names = Profile().profile_names(nodes[0].get('profiles'))
        if assign and profile in names:
            return True, f'Profile {profile} is already assigned to group {name}.'
        if not assign and profile not in names:
            return False, f'Invalid request: profile {profile} is not assigned to group {name}'
        names = names + [profile] if assign else [known for known in names if known != profile]
        status, message = self.update_group(name, {'config': {'group': {name: {'profiles': ','.join(names)}}}})
        if status is True:
            message = f"Profile {profile} assigned to group {name}." if assign else f"Profile {profile} removed from group {name}."
        return status, message

    @body_checked('group', lists=('interfaces',))
    def update_group(self, name=None, request_data=None):
        """
        This method will create or update a group.
        """
        data = {}
        status=False
        response="Internal error"
        # things we have to set for a group
        items = {
            'prescript': '',
            'partscript': 'bW91bnQgLW8gbXBvbD1pbnRlcmxlYXZlIC10IHRtcGZzIHRtcGZzIC9zeXNyb290Cg==',
            'postscript': 'ZWNobyAndG1wZnMgLyB0bXBmcyBtcG9sPWludGVybGVhdmUgMCAwJyA+PiAvc3lzcm9vdC9ldGMvZnN0YWIK',
            'osimage_filter': DEFAULT_OSIMAGE_FILTER,
            'setupbmc': False,
            'netboot': True,
            'bootmenu': False,
        }
        create, update = False, False
        if request_data:
            data = request_data['config']['group'][name]
            for item in ['disklayout','mounts','scripts','roles','profiles','provision_method','provision_fallback']:
                if item in data:
                    data[item] = Helper().make_text(data[item])
            # Validate a disklayout the operator is SETTING on the group, at store
            # time, before it can cascade to any node (the daemon half of the
            # two-location check; the node's Go validator is the other). Sound
            # subset, incoming value only; stored value is base64 -> decode first.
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
            mounts_changed = 'mounts' in data
            if data.get('mounts'):
                try:
                    validate_mounts(data['mounts'], MountsRender().server_names())
                except MountsInvalid as exp:
                    return False, f'Invalid request: {exp}'
                clash = MountsRender().clash(('group', name), data['mounts'])
                if clash:
                    return False, f'Invalid request: {clash}'
            oldgroupname = None
            group = Database().get_record(table='group', where=f"name = '{name}'")
            if group:
                group_id = group[0]['id']
                if 'newgroupname' in data:
                    newgroupname = data['newgroupname']
                    oldgroupname = name
                    where = f"name = '{newgroupname}'"
                    check_group = Database().get_record(table='group', where=where)
                    if check_group:
                        return False, f'Invalid request: {newgroupname} Already present in database'
                    else:
                        data['name'] = data['newgroupname']
                        del data['newgroupname']
                update = True
            else:
                if 'newgroupname' in data:
                    return False, 'Invalid request: newgroupname is not allowed while creating a new group'
                elif 'setupbmc' in data and data['setupbmc']:
                    if not 'bmcsetupname' in data:
                        return False, 'Invalid request creating group: enabling setupbmc requires a bmcsetup'
                controller = Database().get_record_join(
                    ['network.name as network'],
                    ['ipaddress.tablerefid=controller.id','network.id=ipaddress.networkid'],
                    ['tableref="controller"', 'controller.beacon=1']
                )
                if ('interfaces' not in data) or (not isinstance(data['interfaces'], list)):
                    data['interfaces']=[]
                if not any(interface.get('interface') == 'BOOTIF' for interface in data['interfaces']):
                    if controller:
                        data['interfaces'].append(
                        {
                            'interface': 'BOOTIF',
                            'network': controller[0]['network']
                        })
                    else:
                        return False, 'Invalid request creating group: BOOTIF interface not defined and could not be determined'
                if 'bmcsetupname' in data:
                    if not any(interface.get('interface') == 'BMC' for interface in data['interfaces']):
                        return False, 'Invalid request creating group: using a bmcsetup requires a BMC interface'
                    data['setupbmc'] = True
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
            # every node in the group is named in the DHCP configuration with the iPXE
            # binary the group gives it, so a change here is a rewrite of all of them
            needs_rewrite = 'ipxe_kernel' in data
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

            # we reset to make sure we don't add something that won't work
            if 'osimage' in data:
                data['osimagetagid'] = "default"

            if create:
                mode = data.get('install_mode')
                if not mode:
                    cluster = Database().get_record(table='cluster')
                    mode = cluster[0]['install_mode'] if cluster else None
                if mode and mode != 'legacy':
                    # the diskless part/post are the classic installer's; lpart mounts the root
                    # and writes fstab itself, and runs whatever a group carries before it
                    items['partscript'], items['postscript'] = '', ''

            for key, value in items.items():
                if key in data:
                    data[key] = data[key]
                    if isinstance(value, bool):
                        data[key] = str(Helper().bool_to_string(data[key]))
                elif create:
                    data[key] = value
                    if isinstance(value, bool):
                        data[key] = str(Helper().bool_to_string(data[key]))
                if key in data and (not data[key]) and (key not in items):
                    del data[key]

            problem = self.resolve_references(data)
            if problem:
                return False, problem

            new_interface = None
            if 'interfaces' in data:
                new_interface = data['interfaces']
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
                    elif group and 'osimageid' in group[0]:
                        osimagetagids = Database().get_record(table='osimagetag', where=f"osimageid = '{group[0]['osimageid']}' AND name = '{osimagetag}'")
                    if osimagetagids:
                        data['osimagetagid'] = osimagetagids[0]['id']
                    else:
                        return False, 'Invalid request: Unknown tag, or osimage and tag not related'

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
            group_routes = data.pop('routes', None)
            group_columns = Database().get_columns('group')
            column_check = Helper().compare_list(data, group_columns)
            if column_check:
                if update:
                    where = [{"column": "id", "value": group_id}]
                    row = Helper().make_rows(data)
                    # a change of the routes alone leaves no column to write
                    if not row or Database().update('group', row, where):
                        response = f'Group {name} updated successfully' + group_warning(group[0], data)
                        status=True
                elif create:
                    data['name'] = name
                    row = Helper().make_rows(data)
                    group_id = Database().insert('group', Access().created_row('group', row))
                    if group_id:
                        response = f'Group {name} created successfully'
                        status=True
                if status and has_routes:
                    Route().reconcile('group', group_id, group_routes)
                if status and new_interface:
                    for ifx in new_interface:
                        if not 'interface' in ifx:
                            return False, 'Invalid request: interface name is required for this operation'
                        interface_name = ifx['interface']

                        where_interface = f"groupid = '{group_id}' AND interface = '{interface_name}'"
                        check_interface = Database().get_record(table='groupinterface', where=where_interface)

                        network, bond_mode, bond_slaves = None, None, None
                        vlanid, vlan_parent, dhcp, options, mtu = None, None, None, None, None
                        if 'network' in ifx:
                            network = ifx['network']
                        if 'bond_mode' in ifx:
                            bond_mode = ifx['bond_mode']
                        if 'bond_slaves' in ifx:
                            bond_slaves  = ifx['bond_slaves']
                        if 'vlanid' in ifx:
                            vlanid = ifx['vlanid']
                        if 'vlan_parent' in ifx:
                            vlan_parent = ifx['vlan_parent']
                        if 'dhcp' in ifx:
                            dhcp = ifx['dhcp']
                        if 'mtu' in ifx:
                            mtu = ifx['mtu']
                        if 'options' in ifx:
                            options = ifx['options']
                        
                        result, if_response = Config().group_interface_config(groupid=group_id,
                                                                interface_name=interface_name,
                                                                network=network, vlanid=vlanid, mtu=mtu,
                                                                vlan_parent=vlan_parent, bond_mode=bond_mode,
                                                                bond_slaves=bond_slaves, dhcp=dhcp,
                                                                options=options)

                        # below section takes care(in the background) the adding/renaming/deleting.
                        # for adding next free ip-s will be selected. time consuming there for
                        # background
                        if result:
                            queue_id = None
                            if check_interface:
                                response += f', Interface {interface_name} updated'
                                queue_id, _ = Queue().add_task_to_queue(
                                    task='update_interface_for_group_nodes',
                                    param=f'{name}:{interface_name}',
                                    subsystem='group_interface'
                                )
                            else:
                                response += f', Interface {interface_name} created'
                                queue_id, _ = Queue().add_task_to_queue(
                                    task='add_interface_to_group_nodes',
                                    param=f'{name}:{interface_name}',
                                    subsystem='group_interface'
                                )

                            next_id = Queue().next_task_in_queue('group_interface')
                            if queue_id == next_id:
                                executor = ThreadPoolExecutor(max_workers=1)
                                executor.submit(Config().update_interface_on_group_nodes,name)
                                executor.shutdown(wait=False)
                                # Config().update_interface_on_group_nodes(name)
                        else:
                            if create and group_id:
                                self.delete_group(group_id)
                            return False, f"Invalid request for group: {if_response} for {interface_name} interface"

                if needs_rewrite:
                    Queue().add_task_to_queue(task='restart', param='dhcp',
                                              subsystem='housekeeper', request_id='__group_update__')
                    Queue().add_task_to_queue(task='restart', param='dhcp6',
                                              subsystem='housekeeper', request_id='__group_update__')
                # ---- we call the group plugin - maybe someone wants to run something after create/update?
                Queue().add_task_to_queue(task='run_bulk', param='group:master', 
                                          subsystem='housekeeper', request_id='__group_update__')
                if mounts_changed:
                    Service().queue('mounts', 'render')
                # profiles are assigned on the group, so a change here changes what every
                # node in it should hold
                Profile().queue_group(name)
                all_nodes_data = Helper().nodes_and_groups()
                nodes_in_group = []
                for row in all_nodes_data:
                    if row['group'] == name:
                        nodes_in_group.append(row['name'])
                group_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
                group_plugin=Helper().plugin_load(group_plugins,'hooks/config','group')
                try:
                    if oldgroupname and newgroupname:
                        group_plugin().rename(name=oldgroupname, newname=newgroupname)
                    elif create:
                        group_plugin().postcreate(name=name, nodes=nodes_in_group)
                    elif update:
                        group_plugin().postupdate(name=name, nodes=nodes_in_group)
                except Exception as exp:
                    self.logger.error(f"{exp}")

            else:
                status=False
                response = 'Invalid request: Columns are incorrect'
        else:
            status=False
            response = 'Invalid request: Did not receive data'
        return status, response


    @body_checked('group', lists=('interfaces',))
    def clone_group(self, name=None, request_data=None):
        """
        This method will clone a group.
        """
        data = {}
        status=False
        response="Internal error"
        # things we have to set for a group
        items = {
            'prescript': '',
            'partscript': '',
            'postscript': '',
            'setupbmc': False,
            'netboot': True,
            'bootmenu': False,
        }
        if request_data:
            newgroupname = None
            data = request_data['config']['group'][name]
            grp = Database().get_record(table='group', where=f"name = '{name}'")
            if grp:
                group_id = grp[0]['id']
                if 'newgroupname' in data:
                    newgroupname = data['newgroupname']
                    where = f"name = '{newgroupname}'"
                    check_group = Database().get_record(table='group', where=where)
                    if check_group:
                        return False, f'Invalid request: {newgroupname} Already present in database'
                    data['name'] = data['newgroupname']
                    del data['newgroupname']
                else:
                    return False, 'Invalid request: Destination group name not supplied'
            else:
                return False, f'Source group {name} does not exist'

            del grp[0]['id']
            for item in grp[0]:
                if item in data:
                    data[item] = data[item]
                    if item in items and isinstance(items[item], bool):
                        data[item]=str(Helper().bool_to_string(data[item]))
                else:
                    data[item] = grp[0][item]
                    if item in items and isinstance(items[item], bool):
                        data[item]=str(Helper().bool_to_string(data[item]))
                if item in items:
                    data[item] = data[item] or items[item]
                    if item in items and isinstance(items[item], bool):
                        data[item]=str(Helper().bool_to_string(data[item]))
                if (not data[item]) and (item not in items):
                    del data[item]
            problem = self.resolve_references(data)
            if problem:
                return False, problem
            new_interface = None
            if 'interfaces' in data:
                new_interface = data['interfaces']
                del data['interfaces']
            group_columns = Database().get_columns('group')
            column_check = Helper().compare_list(data, group_columns)
            if column_check:
                row = Helper().make_rows(data)
                new_group_id = Database().insert('group', Access().created_row('group', row))
                if not new_group_id:
                    return False, f'Internal error: Group {newgroupname} is not created due to possible property clash'
                # response = f'Group {name} created successfully'
                response = f'Group {name} cloned as {newgroupname} successfully'
                status=True
                # ------ route couplings ------
                Route().copy_couplings('group', Database().id_by_name('group', name), new_group_id)
                group_interfaces_byname = None
                group_interfaces = Database().get_record_join(
                    [
                        'groupinterface.interface',
                        'network.name as network',
                        'network.id as networkid',
                        'groupinterface.mtu',
                        'groupinterface.vlanid',
                        'groupinterface.vlan_parent',
                        'groupinterface.bond_mode',
                        'groupinterface.bond_slaves',
                        'groupinterface.options',
                        'groupinterface.dhcp'
                    ],
                    ['network.id=groupinterface.networkid'],
                    [f"groupid = '{group_id}'"]
                )
                if group_interfaces:
                    group_interfaces_byname = Helper().convert_list_to_dict(group_interfaces, 'interface')

                # ------ secrets ------
                secrets = Database().get_record(table='groupsecrets', where=f"groupid = '{group_id}'")
                for secret in secrets:
                    del secret['id']
                    secret['groupid'] = new_group_id
                    row = Helper().make_rows(secret)
                    result = Database().insert('groupsecrets', row)
                    if not result:
                        self.delete_group(new_group_id)
                        return False, f'Internal error: Secrets copy for {newgroupname} failed'

                # ------ interfaces -------
                skip_interface = []
                if new_interface:
                    for ifx in new_interface:
                        if not 'interface' in ifx:
                            status=False
                            response='Invalid request: interface name is required for this operation'
                            break
                        interface_name = ifx['interface']

                        network, networkid, bond_mode, bond_slaves = None, None, None, None
                        vlanid, vlan_parent, dhcp, options, mtu = None, None, None, None, None
                        if group_interfaces_byname and interface_name in group_interfaces_byname.keys():
                            networkid = group_interfaces_byname[interface_name]['networkid']
                            network = group_interfaces_byname[interface_name]['network']
                            bond_mode = group_interfaces_byname[interface_name]['bond_mode']
                            bond_slaves = group_interfaces_byname[interface_name]['bond_slaves']
                            vlanid = group_interfaces_byname[interface_name]['vlanid']
                            vlan_parent = group_interfaces_byname[interface_name]['vlan_parent']
                            dhcp = group_interfaces_byname[interface_name]['dhcp']
                            mtu = group_interfaces_byname[interface_name]['mtu']
                            options = group_interfaces_byname[interface_name]['options']
                            skip_interface.append(interface_name)

                        if 'network' in ifx:
                            network = ifx['network']
                            networkid = None
                        if 'bond_mode' in ifx:
                            bond_mode = ifx['bond_mode']
                        if 'bond_slaves' in ifx:
                            bond_slaves  = ifx['bond_slaves']
                        if 'vlanid' in ifx:
                            vlanid = ifx['vlanid']
                        if 'vlan_parent' in ifx:
                            vlan_parent = ifx['vlan_parent']
                        if 'dhcp' in ifx:
                            dhcp = ifx['dhcp']
                        if 'mtu' in ifx:
                            mtu = ifx['mtu']
                        if 'options' in ifx:
                            options = ifx['options']
                        
                        result, response = Config().group_interface_config(groupid=new_group_id,
                                                                interface_name=interface_name,
                                                                network=network, vlanid=vlanid, mtu=mtu,
                                                                vlan_parent=vlan_parent, bond_mode=bond_mode,
                                                                bond_slaves=bond_slaves, dhcp=dhcp,
                                                                options=options)
                        if not result:
                            status = False
                            break

                if status is False:
                    # rollback
                    self.delete_group(new_group_id)
                    return False, response

                if group_interfaces:
                    for ifx in group_interfaces:
                        if ifx['interface'] in skip_interface:
                            continue
                        ifx['groupid'] = new_group_id
                        del ifx['network']
                        row = Helper().make_rows(ifx)
                        Database().insert('groupinterface', row)

                # ---- we call the group plugin - maybe someone wants to run something after clone?
                Queue().add_task_to_queue(task='run_bulk', param='group:master', 
                                          subsystem='housekeeper', request_id='__group_clone__')
                all_nodes_data = Helper().nodes_and_groups()
                nodes_in_group = []
                for row in all_nodes_data:
                    if row['group'] == name:
                        nodes_in_group.append(row['name'])
                group_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
                group_plugin=Helper().plugin_load(group_plugins,'hooks/config','group')
                try:
                    group_plugin().postcreate(name=newgroupname, nodes=nodes_in_group)
                except Exception as exp:
                    self.logger.error(f"{exp}")
            else:
                response = 'Invalid request: Columns are incorrect'
                status=False
        else:
            response = 'Invalid request: Did not receive data'
            status=False
        return status, response


    def delete_group_by_name(self, name=None):
        """
        This method will delete a group by name.
        """
        status=False
        response=f'Group {name} not present in database'
        group = Database().get_record(table='group', where=f"name = '{name}'")
        if group:
            status, response=self.delete_group(group[0]['id'])
        return status, response


    def delete_group(self, groupid=None):
        """
        This method will delete a group.
        """
        status=False
        group = Database().get_record(table='group', where=f"id='{groupid}'")
        if group:
            name=group[0]['name']
            inuse = Database().get_record(table='node', where=f"groupid='{groupid}'")
            if inuse:
                inuseby=[]
                while len(inuse) > 0 and len(inuseby) < 11:
                    node=inuse.pop(0)
                    inuseby.append(node['name'])
                return False, f"Invalid request: group {name} currently in use by "+', '.join(inuseby)+" ..."
            where = [{"column": "id", "value": groupid}]
            Database().delete_row('group', where)
            where = [{"column": "groupid", "value": group[0]['id']}]
            Database().delete_row('groupinterface', where)
            Database().delete_row('groupsecrets', where)
            Route().delete_couplings('group', groupid)
            response = f'Group {name} removed'
            status=True
            # ---- we call the group plugin - maybe someone wants to run something after delete?
            Queue().add_task_to_queue(task='run_bulk', param='group:master', 
                                      subsystem='housekeeper', request_id='__group_delete__')
            group_plugins = Helper().plugin_finder(f'{self.plugins_path}/hooks')
            group_plugin=Helper().plugin_load(group_plugins,'hooks/config','group')
            try:
                group_plugin().delete(name=name)
            except Exception as exp:
                self.logger.error(f"{exp}")
        else:
            response = 'Group not present in database'
            status=False
        return status, response
