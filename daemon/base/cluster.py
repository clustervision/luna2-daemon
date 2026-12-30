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
Cluster Class will handle all Cluster operations.
"""

__author__      = 'Sumit Sharma'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Sumit Sharma'
__email__       = 'sumit.sharma@clustervision.com'
__status__      = 'Development'


import json
from common.constant import CONFIGFILE
from utils.log import Log
from utils.database import Database
from utils.service import Service
from utils.helper import Helper
from utils.installmode import cluster_warning
from utils.tables import Tables
from utils.controller import Controller
from utils.mounts import validate_b64 as validate_mounts, MountsInvalid, upsert_entry, remove_entry, document_from_b64, request_entry_path
from utils.mountsrender import MountsRender
from common.constant import CONSTANT
from utils.access import Access


class Cluster():
    """
    This class is responsible for all operations for Cluster.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()
        self.plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]


    def information(self):
        """
        This method will return all the cluster info in detailed format.
        """
        status=False
        cluster = Access().visible('cluster', Database().get_record(table='cluster'))
        if cluster:
            cluster_id = cluster[0]['id']
            del cluster[0]['id']
            for item in ['debug','security','createnode_ondemand','createnode_macashost',
                         'nextnode_discover','packing_bootpause','bind_legacy',
                         'dnssec_enable','dnssec_validation']:
                cluster[0][item] = Helper().make_bool(cluster[0][item],empty_is_none=True)
            if not cluster[0]['bind_legacy']:
                cluster[0]['dnssec_enable'] = 'N/A'
            elif cluster[0]['dnssec_enable'] is False:
                # named.conf carries no dnssec-validation once dnssec-enable is no
                cluster[0]['dnssec_validation'] = 'N/A'

            response = {'config': {'cluster': cluster[0] }}
            controllers = Database().get_record_join(
                ['controller.*', 'ipaddress.ipaddress'],
                ['ipaddress.tablerefid=controller.id', 'cluster.id=controller.clusterid'],
                ['tableref="controller"', f"cluster.id='{cluster_id}'"]
            )
            for controller in controllers:
                del controller['id']
                del controller['clusterid']
                controller['luna_config'] = CONFIGFILE
                controller['shadow'] = Helper().make_bool(controller['shadow'])
                if not controller['shadow']:
                    del controller['shadow']
                if controller['beacon']:
                    response['config']['cluster']['controller'] = controller
                else:
                    response['config']['cluster'][controller['hostname']] = controller
                del controller['beacon']
                status=True
        else:
            self.logger.error('No cluster available.')
            response = 'No cluster available'
            status=False
        return status, response


    def export_config(self):
        """
        This method will export all database data. Used for backups.
        """
        status=False
        response="Internal error"
        tables = Tables().get_tables()+['ha']
        if tables:
            status=True
            response={}
            for table in tables:
                data=Tables().export_table(table,sequence=True,structure=True)
                # a table we could not read is not an empty table. a backup that quietly leaves one
                # out restores clean and without the customer's data, which is the worst thing this
                # can do - so fail the whole export rather than hand back a plausible one.
                if data is None:
                    self.logger.error(f"export of table {table} failed. not returning an incomplete backup")
                    return False, f"Internal error: table {table} could not be exported"
                response[table]=data
        return status, response


    def import_config(self,data=None):
        """
        This method will import exported database config. Used importing backups.
        """
        status=False
        response="Invalid request. No suitable data provided"
        if data:
            try:
                self.logger.debug(f"DATA: {data} ::: {type(data)}")
                status, backup=self.export_config()
                if status and backup:
                    for table in data.keys():
                        status=Tables().import_table(table,data[table],emptyok=True,fixtable=False)
                        if not status:
                            response=f"Error importing table {table}. Rolling back config import"
                            for table in backup:
                                Tables().import_table(table,backup[table],emptyok=True)
                            return status, response
                    response="Successfully imported config"
                else:
                    response="Could not make config backup before importing. Rolling back config import"
            except Exception as exp:
                status=False
                response="Unknown problem encountered importing config. Rolling back config import"
                self.logger.error(f"Error during config import: {exp}")
        return status, response



    def update_mount(self, request_data=None):
        """Add one entry to the cluster's mounts document, or replace the one at its
        path. Validation, the clash check and the render come from update_cluster."""
        try:
            data = request_data['config']['cluster']
        except (KeyError, TypeError):
            data = None
        if not data or not data.get('mount'):
            return False, 'Invalid request: a mount entry is needed'
        cluster = Database().get_record(table='cluster')
        own = (cluster[0].get('mounts') or '') if cluster else ''
        try:
            value = upsert_entry(own, document_from_b64(data['mount']))
        except MountsInvalid as exp:
            return False, f'Invalid request: {exp}'
        if value == own:
            return True, 'Mounts document unchanged.'
        status, message = self.update_cluster({'config': {'cluster': {'mounts': value}}})
        if status is True:
            message = f"Mount {request_entry_path(data['mount'])} added to the cluster."
        return status, message

    def remove_mount(self, request_data=None):
        """Remove the entry at a path from the cluster's mounts document."""
        try:
            path = request_data['config']['cluster'].get('path')
        except (KeyError, TypeError, AttributeError):
            path = None
        if not path:
            return False, 'Invalid request: a path is needed'
        cluster = Database().get_record(table='cluster')
        own = (cluster[0].get('mounts') or '') if cluster else ''
        value, found = remove_entry(own, path)
        if not found:
            return False, f'Invalid request: no mount at {path} in the cluster mounts document'
        status, message = self.update_cluster({'config': {'cluster': {'mounts': value}}})
        if status is True:
            message = f"Mount {path} removed from the cluster."
        return status, message

    def security_warning(self):
        """The nodes that are refused, or still sign in on their TPM string, once security is on."""
        nodes = Database().get_record(['tpm_pubkey', 'tpm_sha256'], 'node') or []
        strings = len([node for node in nodes if not node['tpm_pubkey'] and node['tpm_sha256']])
        neither = len([node for node in nodes if not node['tpm_pubkey'] and not node['tpm_sha256']])
        warning = ''
        if neither:
            warning += (f'; warning: {neither} of {len(nodes)} nodes have no TPM key stored and will be refused'
                        ' unless they prove one when they sign in')
        if strings:
            warning += f'; warning: {strings} of {len(nodes)} nodes sign in on their stored TPM string only'
        return warning


    def update_cluster(self, request_data=None):
        """
        This method will update the cluster information.
        """
        status=False
        response="Internal error"
        items = {'debug': False, 'security': False, 'createnode_ondemand': True,
                 'createnode_macashost': True, 'nextnode_discover': False,
                 'bind_legacy': False}
        if request_data:
            data = request_data['config']['cluster']
            if (len(data.keys()) < 1):
                response = 'Invalid request: Did not receive data'
                return False, response

            # renumbering controllers prepare. this could be tricky. - Antoine
            # for H/A things should be taken in consideration....
            if 'controller' in data:
                controller_hostname = Controller().get_beacon()
                # aargh! python arg_parser replaces - to _ "to be complaint".... :( -Antoine
                controller_hostname = controller_hostname.replace('-','_')
                if controller_hostname != 'controller':
                    data[controller_hostname] = data['controller']
                    del data['controller']
            controller_ips=[]
            networks = Database().get_record(table='network')
            networks_dict = Helper().convert_list_to_dict(networks, 'name')
            controllers = Database().get_record_join(
                ['controller.hostname','ipaddress.ipaddress','ipaddress.ipaddress_ipv6',
                 'ipaddress.id as ipid','network.name as networkname','network.id as networkid',
                 'network.network','network.network_ipv6','network.subnet','network.subnet_ipv6'],
                ['ipaddress.tablerefid=controller.id','ipaddress.networkid=network.id'],
                ['tableref="controller"']
            )
            if controllers:
                for controller in controllers:
                    controller_details = None
                    # aargh! python arg_parser replaces - to _ "to be complaint".... :( -Antoine
                    controller_hostname = controller['hostname'].replace('-','_')
                    if controller_hostname in data:
                        if controller['ipaddress'] == data[controller_hostname] or controller['ipaddress_ipv6'] == data[controller_hostname]:
                            self.logger.info(f"Not using new ip address {data[controller_hostname]} for controller {controller['hostname']}")
                        else:
                            controller_network = controller['networkname']
                            if 'controller_network' in data:
                                if data['controller_network'] in networks_dict:
                                    if Helper().check_if_ipv6(data[controller_hostname]):
                                        controller_details = Helper().check_ip_range(data[controller_hostname],
                                            networks_dict[data['controller_network']]['network_ipv6'] + '/' + networks_dict[data['controller_network']]['subnet_ipv6'])
                                    else:
                                        controller_details = Helper().check_ip_range(data[controller_hostname],
                                            networks_dict[data['controller_network']]['network'] + '/' + networks_dict[data['controller_network']]['subnet'])
                                    if controller_details:
                                        controller_network = data['controller_network']
                                else:
                                    status=False
                                    ret_msg = f"Invalid request: Network {data['controller_network']} does not exist"
                                    return status, ret_msg
                            else:
                                if Helper().check_if_ipv6(data[controller_hostname]):
                                    controller_details = Helper().check_ip_range(data[controller_hostname], controller['network_ipv6'] + '/' + controller['subnet_ipv6'])
                                else:
                                    controller_details = Helper().check_ip_range(data[controller_hostname], controller['network'] + '/' + controller['subnet'])
                            if not controller_details:
                                status=False
                                ret_msg = f"Invalid request: Controller address mismatch with network {controller['networkname']} address/subnet. "
                                ret_msg += f"Please provide valid ip address for controller {controller['hostname']}"
                                return status, ret_msg
                            controller_ips.append({'ipaddress': data[controller_hostname],
                                                   'networkname': controller_network,
                                                   'id': controller['ipid'],
                                                   'hostname': controller['hostname']})
                            self.logger.info(f"Using new ip address {data[controller_hostname]} for controller {controller['hostname']}")
                        del data[controller_hostname]
            if 'controller_network' in data:
                del data['controller_network']

            for controller in controller_ips:
                where = f"ipaddress='{controller['ipaddress']}' OR ipaddress_ipv6='{controller['ipaddress']}'"
                claship = Database().get_record(table='ipaddress', where=where)
                if claship:
                    status=False
                    ret_msg = f"Invalid request: Clashing ip address for controller {controller['hostname']} with existing ip address {controller['ipaddress']}"
                    return status, ret_msg
                row={}
                row['networkid'] = networks_dict[controller['networkname']]['id']
                if Helper().check_if_ipv6(controller['ipaddress']):
                    row['ipaddress_ipv6'] = controller['ipaddress']
                else:
                    row['ipaddress'] = controller['ipaddress']
                rows = Helper().make_rows(row)
                self.logger.debug(f"rows for changing controller ips: {rows}")
                where = [{"column": "id", "value": controller['id']}]
                status=Database().update('ipaddress', rows, where)
                if not status:
                    status=False
                    ret_msg = f"Error updating ip address for controller {controller['hostname']}"
                    return status, ret_msg
                Service().queue('dns','reload')
                Service().queue('dns','restart')

            for item in ['provision_method','provision_fallback']:
                if item in data:
                    boot_plugins = Helper().plugin_finder(f'{self.plugins_path}/boot')
            for item in ['provision_method','provision_fallback']:
                if item in data and data[item]:
                    if data[item]+'.py' not in boot_plugins['boot']['provision']:
                        status = False
                        return status, f'provisioning plugin {data[item]} does not exist'
            if 'install_mode' in data and data['install_mode']:
                data['install_mode'] = str(data['install_mode']).strip().lower()
                if data['install_mode'] not in ['auto', 'sync', 'full', 'local', 'memboot', 'sanitize', 'legacy']:
                    status = False
                    return status, 'install_mode must be one of auto, sync, full, local, memboot, sanitize or legacy'
            mounts_changed = 'mounts' in data
            if data.get('mounts'):
                try:
                    validate_mounts(data['mounts'], MountsRender().server_names())
                except MountsInvalid as exp:
                    return False, f'Invalid request: {exp}'
                clash = MountsRender().clash(('cluster', None), data['mounts'])
                if clash:
                    return False, f'Invalid request: {clash}'

            cluster_columns = Database().get_columns('cluster')
            cluster_check = Helper().compare_list(data, cluster_columns)
            if cluster_check:
                cluster = Database().get_record(table='cluster')
                if cluster:
                    if 'ntp_server' in data:
                        if data['ntp_server']:
                            temp = data['ntp_server']
                            temp = temp.replace(' ',',')
                            temp = temp.replace(',,',',')
                            for ipaddress in temp.split(','):
                                if not Helper().check_ip(ipaddress):
                                    status=False
                                    return status, f'{ipaddress} is an invalid NTP server IP'
                                # this renders into dhcpd.conf as a global option, where an IPv6
                                # address is a parse error that costs the entire file. check_ip
                                # accepts both families, so it cannot be the only check here. the
                                # IPv6 side of this is served by the dhcp6 config, not by this field.
                                if Helper().check_if_ipv6(ipaddress):
                                    status=False
                                    return status, f'{ipaddress} is an invalid NTP server IP: an IPv4 address is expected'
                            data['ntp_server'] = temp
                        else:
                            data['ntp_server'] = None
                    if 'nameserver_ip' in data:
                        if data['nameserver_ip']:
                            temp = data['nameserver_ip']
                            temp = temp.replace(' ',',')
                            temp = temp.replace(',,',',')
                            for ipaddress in temp.split(','):
                                if not Helper().check_ip(ipaddress):
                                    status=False
                                    return status, f'{ipaddress} is an invalid name server IP'
                                # same as ntp_server above: this is the IPv4 name server, rendered as
                                # a global option in dhcpd.conf. its IPv6 counterpart is a separate
                                # value that the dhcp6 config takes from the controller.
                                if Helper().check_if_ipv6(ipaddress):
                                    status=False
                                    return status, f'{ipaddress} is an invalid name server IP: an IPv4 address is expected'
                            data['nameserver_ip'] = temp
                        else:
                            data['nameserver_ip'] = None
                    if 'forwardserver_ip' in data:
                        if data['forwardserver_ip']:
                            temp = data['forwardserver_ip']
                            temp = temp.replace(' ',',')
                            temp = temp.replace(',,',',')
                            for ipaddress in temp.split(','):
                                if not Helper().check_ip(ipaddress):
                                    status=False
                                    return status, f'{ipaddress} is an invalid forwarder IP'
                            data['forwardserver_ip'] = temp
                        else:
                            data['forwardserver_ip'] = None
                    if 'domain_search' in data:
                        if data['domain_search']:
                            temp = data['domain_search']
                            temp = temp.replace(' ',',')
                            temp = temp.replace(',,',',')
                            data['domain_search'] = temp
                        else:
                            data['domain_search'] = None

                    for item in ['bind_legacy', 'dnssec_enable', 'dnssec_validation']:
                        if item in data:
                            data[item] = Helper().bool_to_string(data[item],empty_is_none=True)
                    for key, value in items.items():
                        if key in data:
                            data[key] = str(data[key]) or value
                            if isinstance(value, bool):
                                data[key] = str(Helper().bool_to_string(data[key]))

                    where = [{"column": "id", "value": cluster[0]['id']}]
                    if len(data.keys()) > 0:
                        row = Helper().make_rows(data)
                        Database().update('cluster', row, where)
                        Service().queue('dns','reload')
                        Service().queue('dns','restart')
                        if mounts_changed:
                            Service().queue('mounts', 'render')
                        response = 'Cluster updated'
                        if 'install_mode' in data:
                            response += cluster_warning(cluster[0]['install_mode'], data['install_mode'])
                        if data.get('security') == '1' and not cluster[0]['security']:
                            response += self.security_warning()
                    elif len(controller_ips) > 0:
                        response = 'Controllers updated'
                    else:
                        response = 'No changes made'
                    status=True
                else:
                    response = 'No cluster is available to update'
                    status=False
            else:
                response = 'Invalid request: Columns are incorrect'
                status=False
        else:
            response = 'Invalid request: Did not receive data'
            status=False
        return status, response
