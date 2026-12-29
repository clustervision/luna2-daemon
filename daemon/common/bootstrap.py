#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2025  ClusterVision Solutions b.v.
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
This File is responsible to Check & Perform all bootstrap-related activity.
"""

__author__ = 'Sumit Sharma'
__copyright__ = 'Copyright 2025, Luna2 Project'
__license__ = 'GPL'
__version__ = '2.0'
__maintainer__ = 'Sumit Sharma'
__email__ = 'sumit.sharma@clustervision.com'
__status__ = 'Development'

import subprocess
import threading
import sys
from configparser import RawConfigParser
import os
import time
import hostlist
from common.constant import CONSTANT
from utils.helper import Helper
from utils.osimagefilter import DEFAULT_B64 as DEFAULT_OSIMAGE_FILTER

configParser = RawConfigParser()

def db_status():
    """
    A validation method to check which db is configured.
    """
    sqlite, read, write = False, False, False
    code = 503
    if CONSTANT['DATABASE']['DRIVER'] == "SQLite3" or CONSTANT['DATABASE']['DRIVER'] == "SQLite":
        sqlite = True
    if sqlite and os.path.isfile(CONSTANT['DATABASE']['DATABASE']):
        if os.access(CONSTANT['DATABASE']['DATABASE'], os.R_OK):
            read = True
            code = 500
            try:
                file = open(CONSTANT['DATABASE']['DATABASE'], "a", encoding='utf-8')
                if file.writable():
                    write = True
                    code = 200
                    file.close()
                    sys.stderr.write("db_status: I can read the database file.\n")
            except Exception as exp:
                sys.stderr.write(f"{CONSTANT['DATABASE']['DATABASE']} has exception {exp}.\n")

            with open(CONSTANT['DATABASE']['DATABASE'],'r', encoding = "ISO-8859-1") as dbfile:
                header = dbfile.read(100)
                if header.startswith('SQLite format 3'):
                    read, write = True, True
                    code = 200
                    sys.stderr.write("db_status: I see SQLite3 header.\n")
                else:
                    read, write = False, False
                    code = 503
                    sys.stderr.write(f"db_status: {CONSTANT['DATABASE']['DATABASE']} is not SQLite3.\n")
        else:
            sys.stderr.write(f"db_status: DATABASE {CONSTANT['DATABASE']['DATABASE']} is not readable.\n")
    else:
        code = 501
        sys.stderr.write(f"db_status: {CONSTANT['DATABASE']['DATABASE']} does not exist.\n")
    if not sqlite:
        try:
            from utils.database import Database
            Database().get_cursor()
            read, write = True, True
            code = 200
            sys.stderr.write("db_status: Successfully tried to test a non-sqlite database\n")
        except Exception as error:
            sys.stderr.write(f"{CONSTANT['DATABASE']['DATABASE']} connection error: {error}.\n")
    response = {
        "driver": CONSTANT['DATABASE']['DRIVER'],
        "database": CONSTANT['DATABASE']['DATABASE'],
        "read": read,
        "write": write
    }
    sys.stderr.write(f"db_status: returning code = [{code}]\n")
    return response, code


def check_db():
    """
    some incredibly ugly stuff happens here
    for now only sqlite is supported as mysql requires a bit more work.... quite a bit.
    """
    status, code = db_status()
    sys.stderr.write(f"Got this back from db_status: {code} {status}\n")
    if code == 200:
        return True
    if code == 501: # means DB does not exist and we will create it
        sys.stderr.write(f"Will try to create {status['database']} with {status['driver']}\n")
        kill = lambda process: process.kill()
        output = None
        if status["driver"] == "SQLite" or status["driver"] == "SQLite3":
            command = f"sqlite3 {status['database']} \"create table init (id int); drop table init;\""
            my_process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
            my_timer = threading.Timer(10,kill,[my_process])
            try:
                my_timer.start()
                output = my_process.communicate()
                exit_code = my_process.wait()
            finally:
                my_timer.cancel()

            if exit_code == 0:
                return True
    return False

# --------------------------------------------------------------------------------
# Key call as we cannot import anything until we know for sure we have a database!
# --------------------------------------------------------------------------------
if check_db():
    from utils.dbstructure import DBStructure
    from utils.helper import Helper
    from utils.database import Database
    from utils.log import Log
    LOGGER = Log.get_logger()
else:
    sys.stderr.write("ERROR: i cannot initialize my database. This is fatal.\n")
    exit(127)


# --------------------------------------------------------------------------------
def verify_and_set_beacon():
    """
    We must be backwards compatible, where 'older' setups
    have hardcoded 'controller' as controller hostname.
    If we update the daemon, we do add the beacon column but
    we do not automatically set beacon=1 where needed.
    We do that here
    """
    beacon = Database().get_record(table="controller", where="beacon=1")
    if not beacon:
        controller_name="controller"
        controllers = Database().get_record(table="controller")
        if controllers and len(controllers) == 1:
            controller_name = controllers[0]['hostname']
        LOGGER.info(f"Beacon controller not configured. Setting default controller {controller_name} as beacon")
        row = [{'column': 'beacon', 'value': 1}]
        where = [{'column': 'hostname', 'value': controller_name}]
        Database().update('controller', row, where)
    

def cleanup_queue_and_status():
    """
    This method will clean the Queue
    """
    Database().clear('queue',"subsystem!='housekeeper' AND subsystem!='osimage'") # we exclude housekeeper tasks being removed
    Database().clear('status')

def cleanup_and_init_ping():
    Database().clear('ping')
    ping = [{'column': 'updated', 'value': 'NOW'}]
    Database().insert('ping', ping)

def legacy_and_forward_fixes():
    ha_data = Database().get_record(table="ha")
    if ha_data:
      if ha_data[0]['sharedip'] is None:
        fix = {'sharedip': 1}
        row = Helper().make_rows(fix)
        result=Database().update('ha', row)


def migrate_switch_interfaces():
    """Unify the switch interface model. Historically a switch's management IP lived on the switch
    row (ipaddress tableref='switch') and was surfaced as a synthetic 'eth0'. Move it into a real
    switchinterface row flagged mgmt=1, so every interface is uniform and which one is the prime is
    an explicit flag rather than its name or its storage location. Idempotent: a switch that already
    has a mgmt=1 interface is skipped, so this is safe to run on every startup and converges each
    controller independently.
    """
    switches = Database().get_record(table="switch")
    for switch in (switches or []):
        swid = switch['id']
        if Database().get_record(table="switchinterface", where=f"switchid='{swid}' AND mgmt=1"):
            continue
        primary = Database().get_record(table="ipaddress",
                                        where=f"tableref='switch' AND tablerefid='{swid}'")
        mac = switch.get('macaddress')
        if not primary and not mac:
            continue
        name = 'eth0'
        if Database().get_record(table="switchinterface", where=f"switchid='{swid}' AND interface='{name}'"):
            name = 'mgmt0'
        row = [{'column': 'switchid', 'value': swid},
               {'column': 'interface', 'value': name},
               {'column': 'mgmt', 'value': 1}]
        if mac:
            row.append({'column': 'macaddress', 'value': mac})
        ifid = Database().insert('switchinterface', row)
        for ip in (primary or []):
            Database().update('ipaddress',
                              [{'column': 'tableref', 'value': 'switchinterface'},
                               {'column': 'tablerefid', 'value': ifid}],
                              [{'column': 'id', 'value': ip['id']}])
        if mac:
            Database().update('switch', [{'column': 'macaddress', 'value': None}],
                              [{'column': 'id', 'value': swid}])
        LOGGER.info(f"Migrated switch {switch.get('name', swid)} management IP/MAC to "
                    f"interface '{name}' (mgmt=1)")


def get_config(filename=None):
    """
    From ini file Section Name is a section here, Option Name is an
    option here and Option Value is an item here.
    Example: sections[HOSTS, NETWORKS], options[HOSTNAME, NODELIST],
    and values of options are item(10.141.255.254, node[001-004])
    CONTROLLER  = controller.cluster:10.141.255.251  <---- virtual IP
    CONTROLLER1 = controller1.cluster:10.141.255.254
    CONTROLLER2 = controller1.cluster:10.141.255.253:shadow
    CONTROLLER3 = None
    """
    status=True
    messages=[]
    default_network=None
    configParser.read(filename)
    Helper().check_section(filename, BOOTSTRAP)
    for section in configParser.sections():
        for (option, item) in configParser.items(section):
            globals()[option.upper()] = item
            if section in list(BOOTSTRAP.keys()):
                # commented out as it doesn't work as intended. pending
                #Helper().check_option(filename, section, option.upper(), BOOTSTRAP)
                LOGGER.debug(f"SECTION: {section.upper()}, OPTION: {option.upper()}, ITEM: {item}")
                if option.upper() == 'CONTROLLER':
                    hostname,ip,*_=item.split(':')+[None]
                    hostname,*_=hostname.split('.')+[None]
                    if hostname and not ip and '.' in hostname:
                        # i guess we only have an IP and no hostname?
                        ip=hostname
                        hostname=option.lower()
                    if Helper().check_ip(ip):
                        BOOTSTRAP[section]['CONTROLLER'] = {}
                        BOOTSTRAP[section]['CONTROLLER']['IP'] = ip
                        BOOTSTRAP[section]['CONTROLLER']['HOSTNAME'] = hostname
                        LOGGER.info(f"CONTROLLER: {BOOTSTRAP[section]['CONTROLLER']}")
                elif option.upper() == 'NODELIST':
                    ### TODO Nodelist also check for the length
                    try:
                        item = hostlist.expand_hostlist(item)
                        BOOTSTRAP[section][option.upper()] = item
                    except Exception:
                        LOGGER.error(f'Invalid node list range: {item}, kindly use the numbers in incremental order.')
                elif 'NETWORKS' in section:
                    function,nwtype,network,dhcp,dhcprange,shared,*_ = item.split(':')+[None]+[None]+[None]+[None]+[None]
                    #Helper().get_netmask(item)  # <-- not used?
                    BOOTSTRAP[section][option.lower()]={}
                    BOOTSTRAP[section][option.lower()]['NETWORK'] = network
                    BOOTSTRAP[section][option.lower()]['TYPE'] = nwtype
                    BOOTSTRAP[section][option.lower()]['FUNCTION'] = function
                    if dhcp:
                        dhcp_start,dhcp_end,*_ = dhcprange.split('-')+[None]
                        # ------ verification
                        if ((not Helper().check_ip_range(dhcp_start, network)) 
                                or (not Helper().check_ip_range(dhcp_end, network))):
                            status=False
                            messages.append(f"Network {option} with {network} has invalid DHCP config {dhcprange}")
                        BOOTSTRAP[section][option.lower()]['DHCP'] = 1
                        if dhcprange:
                            BOOTSTRAP[section][option.lower()]['RANGE'] = dhcprange
                    if shared:
                        BOOTSTRAP[section][option.lower()]['SHARED'] = shared
                    if function == "default":
                        default_network = network
                else:
                    skip=False
                    for num in range(1, 10):
                        if 'CONTROLLER'+str(num) in option.upper():
                            skip=True
                            if 'HA' not in BOOTSTRAP.keys():
                                BOOTSTRAP['HA']={}
                            BOOTSTRAP['HA']['ENABLED']=True
                            BOOTSTRAP[section]['CONTROLLER'+str(num)]={}
                            hostname,ip,network,role,*_=item.split(':')+[None]+[None]+[None]
                            hostname,*_=hostname.split('.')+[None]
                            # we don't expect a fqdn anywhere in the code!
                            # we generally look for 'controller'. BEWARE!
                            if hostname and not ip and '.' in hostname:
                                # i guess we only have an IP and no hostname?
                                ip=hostname
                                hostname=option.lower()
                            if Helper().check_ip(ip):
                                BOOTSTRAP[section]['CONTROLLER'+str(num)]['IP'] = ip
                                BOOTSTRAP[section]['CONTROLLER'+str(num)]['HOSTNAME'] = hostname
                                LOGGER.info(f"CONTROLLER{num}: {BOOTSTRAP[section]['CONTROLLER'+str(num)]}")
                            if role and role.upper() == 'SHADOW':
                                BOOTSTRAP[section]['CONTROLLER'+str(num)]['SHADOW'] = 1
                            if network:
                                BOOTSTRAP[section]['CONTROLLER'+str(num)]['NETWORK'] = network
                    if not skip:
                        BOOTSTRAP[section][option.upper()] = item
            else:
                BOOTSTRAP[section] = {}
                BOOTSTRAP[section][option.upper()] = item
    # ------ verification
    if 'CONTROLLER' in BOOTSTRAP['HOSTS'].keys():  # the virtual host+ip
        defaultserver_ip=BOOTSTRAP['HOSTS']['CONTROLLER']['IP']
        if not Helper().check_ip_range(defaultserver_ip, default_network):
            messages.append(f"Controller IP {defaultserver_ip} not within default network {default_network} range")
        for num in range(1, 10):
            if 'CONTROLLER'+str(num) in BOOTSTRAP['HOSTS'].keys():
                server_ip=BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)]['IP']
                if not Helper().check_ip_range(server_ip, default_network):
                    messages.append(f"Controller{num} IP {server_ip} not within default network {default_network} range")
    if not status:
        for message in messages:
            LOGGER.error(f"{message}")
        return False
    elif len(messages) > 0:
        for message in messages:
            LOGGER.warning(f"{message}")
    return status


def bootstrap(bootstrapfile=None):
    """
    Insert default data into the database.
    """

    plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]
    hooks_plugins = Helper().plugin_finder(f'{plugins_path}/hooks')
    group_plugin=Helper().plugin_load(hooks_plugins,'hooks/config','group')
    node_plugin=Helper().plugin_load(hooks_plugins,'hooks/config','node')

    is_true = [True,'True','true','TRUE','1','yes']
    ha_enabled, sharedip = 0, 1
    if 'HA' in BOOTSTRAP.keys():
        if BOOTSTRAP['HA']['ENABLED'] in is_true:
            ha_enabled = 1
        if 'NO_SHAREDIP' in BOOTSTRAP['HA'].keys() and BOOTSTRAP['HA']['NO_SHAREDIP'] in is_true:
            sharedip = 0
    ha_state = [{'column': 'enabled', 'value': ha_enabled},
                {'column': 'syncimages', 'value': '1'},
                {'column': 'insync', 'value': '0'},
                {'column': 'sharedip', 'value': sharedip},
                {'column': 'overrule', 'value': '0'},
                {'column': 'master', 'value': '0'}]
    Database().insert('ha', ha_state)

    defaultserver_ip=None
    if 'CONTROLLER' in BOOTSTRAP['HOSTS'].keys():  # the virtual host+ip
        defaultserver_ip=BOOTSTRAP['HOSTS']['CONTROLLER']['IP']
    domain_search, forwardserver_ip, install_mode=None, None, None
    bind_legacy=0
    if 'CLUSTER' in BOOTSTRAP.keys():
        if 'DOMAIN_SEARCH' in BOOTSTRAP['CLUSTER']:
            domain_search=BOOTSTRAP['CLUSTER']['DOMAIN_SEARCH']
            domain_search=domain_search.replace(' ',',') 
            domain_search=domain_search.replace(',,',',') 
        if 'FORWARDSERVER_IP' in BOOTSTRAP['CLUSTER']:
            forwardserver_ip=BOOTSTRAP['CLUSTER']['FORWARDSERVER_IP']
            forwardserver_ip=forwardserver_ip.replace(' ',',')
            forwardserver_ip=forwardserver_ip.replace(',,',',')
        if 'BIND_LEGACY' in BOOTSTRAP['CLUSTER']:
            bind_legacy=1 if BOOTSTRAP['CLUSTER']['BIND_LEGACY'] in is_true else 0
        install_mode=default_install_mode(BOOTSTRAP['CLUSTER'])
    default_cluster = [
            {'column': 'name', 'value': 'mycluster'},
            {'column': 'technical_contacts', 'value': 'root@localhost'},
            {'column': 'provision_method', 'value': 'torrent'},
            {'column': 'provision_fallback', 'value': 'http'},
            {'column': 'security', 'value': '0'},
            {'column': 'debug', 'value': '0'},
            {'column': 'packing_bootpause', 'value': '1'},
            {'column': 'createnode_ondemand', 'value': '1'},
            {'column': 'createnode_macashost', 'value': '0'},
            {'column': 'nextnode_discover', 'value': '0'},
            {'column': 'bind_legacy', 'value': bind_legacy},
            {'column': 'nameserver_ip', 'value': defaultserver_ip},
            {'column': 'forwardserver_ip', 'value': forwardserver_ip},
            {'column': 'domain_search', 'value': domain_search},
            {'column': 'ntp_server', 'value': defaultserver_ip}
        ]
    if install_mode:
        default_cluster.append({'column': 'install_mode', 'value': install_mode})
    Database().insert('cluster', default_cluster)
    cluster = Database().get_record(table='cluster')
    clusterid = cluster[0]['id']
    network_functions={}
    for nwkx in BOOTSTRAP['NETWORKS'].keys():
        if BOOTSTRAP['NETWORKS'][nwkx] is None:
            continue
        nwtype = BOOTSTRAP['NETWORKS'][nwkx]['TYPE']
        network_functions[BOOTSTRAP['NETWORKS'][nwkx]['FUNCTION']] = nwkx
        network_details=Helper().get_network_details(BOOTSTRAP['NETWORKS'][nwkx]['NETWORK'])
        defaultgw_ip=None
        defaultgw_metric=None
        valid_ip = Helper().check_ip_range(
            defaultserver_ip,
            f"{network_details['network']}/{network_details['subnet']}"
        )
        if valid_ip:
            defaultgw_ip=defaultserver_ip
            defaultgw_metric="101"
        dhcp,dhcp_range_begin,dhcp_range_end=0,None,None
        if 'DHCP' in BOOTSTRAP['NETWORKS'][nwkx]:
            dhcp=1
            if 'RANGE' in BOOTSTRAP['NETWORKS'][nwkx]:
                dhcp_range_begin,dhcp_range_end,*_=BOOTSTRAP['NETWORKS'][nwkx]['RANGE'].split('-')+[None]
                if dhcp_range_end is None:
                    dhcp_range_begin=''
                    dhcp_range_end=''
        shared=None
        if 'SHARED' in BOOTSTRAP['NETWORKS'][nwkx]:
            shared=BOOTSTRAP['NETWORKS'][nwkx]['SHARED']
        default_network = [
                {'column': 'name', 'value': str(nwkx)},
                {'column': 'network', 'value': network_details['network']},
                {'column': 'subnet', 'value': network_details['subnet']},
                {'column': 'dhcp', 'value': dhcp},
                {'column': 'dhcp_nodes_in_pool', 'value': '0'},
                {'column': 'dhcp_range_begin', 'value': dhcp_range_begin},
                {'column': 'dhcp_range_end', 'value': dhcp_range_end},
                {'column': 'gateway', 'value': defaultgw_ip},
                {'column': 'gateway_metric', 'value': defaultgw_metric},
                {'column': 'shared', 'value': shared},
                {'column': 'zone', 'value': 'internal'},
                {'column': 'type', 'value': nwtype}
            ]
        Database().insert('network', default_network)

    networkid, networkname, bmcnetworkid, bmcnetworkname = None, 'cluster', None, 'ipmi'
    networks = Database().get_record(table='network')
    networks_byname = Helper().convert_list_to_dict(networks, 'name')

    if 'default' in network_functions:
        networkname = network_functions['default']
        networkid = networks_byname[networkname]['id']
    if networkname in networks_byname:
        networkid = networks_byname[networkname]['id']
    if 'bmc' in network_functions:
        bmcnetworkname = network_functions['bmc']
    if bmcnetworkname in networks_byname:
        bmcnetworkid = networks_byname[bmcnetworkname]['id']

    # -------------------
    # section here to add the virtual controller named "controller"
    # Added. we are very flexible, as long as at least one host is called 'controller'(.cluster?)
    # ------------------
    """
    CONTROLLER  = controller.cluster:10.141.255.251  <---- virtual IP
    CONTROLLER1 = controller1.cluster:10.141.255.254
    CONTROLLER2 = None
    """
    taken_ips=[]
    bmctaken_ips=[]
    if 'CONTROLLER' in BOOTSTRAP['HOSTS'].keys():  # the virtual host+ip
        hostname=BOOTSTRAP['HOSTS']['CONTROLLER']['HOSTNAME']
        ip=BOOTSTRAP['HOSTS']['CONTROLLER']['IP']
        taken_ips.append(ip)
        default_controller = [
            {'column': 'hostname', 'value': hostname},
            {'column': 'beacon', 'value': 1},
            {'column': 'serverport', 'value': BOOTSTRAP['HOSTS']['SERVERPORT']},
            {'column': 'clusterid', 'value': clusterid}
        ]
        controller_id=Database().insert('controller', default_controller)
        if controller_id:
            controller_ip = [
                {'column': 'tableref', 'value': 'controller'},
                {'column': 'tablerefid', 'value': controller_id},
                {'column': 'ipaddress', 'value': ip},
                {'column': 'networkid', 'value': networkid}
            ]
            Database().insert('ipaddress', controller_ip)
    for num in range(1, 10):
        if 'CONTROLLER'+str(num) in BOOTSTRAP['HOSTS'].keys():
            hostname=BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)]['HOSTNAME']
            ip=BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)]['IP']
            shadow, network, ctrl_networkid = 0, networkname, networkid
            if 'SHADOW' in BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)].keys():
                shadow=BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)]['SHADOW']
            if (not sharedip or sharedip == 0) and ip == defaultserver_ip:
                # we skip as we already have that very same ip for the beacon controller
                continue
            if 'NETWORK' in BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)].keys():
                network=BOOTSTRAP['HOSTS']['CONTROLLER'+str(num)]['NETWORK']
                if network and network != networkname:
                    if network in networks_byname.keys():
                        ctrl_networkid=networks_byname[network]['id']
            taken_ips.append(ip)
            other_controller = [
                {'column': 'hostname', 'value': hostname},
                {'column': 'beacon', 'value': 0},
                {'column': 'shadow', 'value': shadow},
                {'column': 'serverport', 'value': BOOTSTRAP['HOSTS']['SERVERPORT']},
                {'column': 'clusterid', 'value': clusterid}
            ]
            controller_id=Database().insert('controller', other_controller)
            if controller_id:
                controller_ip = [
                    {'column': 'tableref', 'value': 'controller'},
                    {'column': 'tablerefid', 'value': controller_id},
                    {'column': 'ipaddress', 'value': ip},
                    {'column': 'networkid', 'value': ctrl_networkid}
                ]
                Database().insert('ipaddress', controller_ip)

    osimage_path,osimage_kernelversion=None,None
    if 'PATH' in BOOTSTRAP['OSIMAGE']:
        osimage_path=BOOTSTRAP['OSIMAGE']['PATH']
        osimage_kernelversion, exit_code = Helper().runcommand(f"ls -tr {osimage_path}/lib/modules/|tail -n1")
        osimage_kernelversion=osimage_kernelversion.strip()
        osimage_kernelversion=osimage_kernelversion.decode('utf-8')
    default_osimage = [
        {'column': 'name', 'value': str(BOOTSTRAP['OSIMAGE']['NAME'])},
        {'column': 'grab_filesystems', 'value': '/, /boot, /var'},
        {'column': 'grab_exclude', 'value': '/proc/*, /sys/*, /dev/*, /tmp/*, /run/*, /opt/*, /var/log/*, /trinity/shared/*, /boot/*, /cm/*, /data/*, /fhgfs/*, /local/*, /scratch/*, /media/*, lost+found/, /tftpboot/*, /etc/aliases.db, /etc/blkid/*, /etc/exports, /etc/fstab, /etc/HOSTNAME, /etc/hostname, /etc/hosts, /etc/lvm/cache/*, /etc/lvm/archive/*, /etc/lvm/backup/*, /etc/mtab, /etc/ntp.conf, /etc/ntp/*, /etc/chrony.conf, /etc/chrony.keys, /etc/chrony/*, /etc/openvpn/*, /etc/postfix/main.cf, /etc/resolv.conf, /etc/sysconfig/network, /etc/sysconfig/network-scripts/*, /etc/NetworkManager/system-connections/*, /etc/network/interfaces.d/*, /etc/udev/rules.d/*-persistent-*, /var/cache/*, /var/lib/dhclient/*, /var/lib/dhcpcd/*, /var/lib/ldap/*, /var/lib/logrotate.status, /var/lib/mlocate/*, /var/lib/nfs/*, /var/lib/ntp/*, /var/lib/chrony/*, /var/lib/rpm/__db.*, /var/lib/sss/*, /var/lib/systemd/random-seed, /var/spool/*, /var/tmp/*'},
        {'column': 'kernelversion', 'value': f'{osimage_kernelversion}'},
        {'column': 'kerneloptions', 'value': '_net.ifnames=0 _biosdevname=0'},
        {'column': 'path', 'value': f'{osimage_path}'},
        {'column': 'kernelmodules', 'value': 'ipmi_devintf, ipmi_si, ipmi_msghandler'},
        {'column': 'distribution', 'value': 'redhat'}
     ]
    osimage = Database().insert('osimage', default_osimage)
#    ubuntu_path = None
#    if 'FILES' in CONSTANT and 'IMAGE_DIRECTORY' in CONSTANT['FILES']:
#        ubuntu_path = CONSTANT['FILES']['IMAGE_DIRECTORY'] + '/ubuntu'
#    ubuntu_osimage = [
#        {'column': 'name', 'value': 'ubuntu'},
#        {'column': 'grab_filesystems', 'value': '/, /boot'},
#        {'column': 'grab_exclude', 'value': '/proc/*, /sys/*, /dev/*, /tmp/*, /run/*, /opt/*, /var/log/*, /trinity/shared/*'},
#        {'column': 'kernelversion', 'value': ''},
#        {'column': 'path', 'value': f'{ubuntu_path}'},
#        {'column': 'kernelmodules', 'value': 'ipmi_devintf, ipmi_si, ipmi_msghandler'},
#        {'column': 'distribution', 'value': 'ubuntu'}
#     ]
#    ubuntu = Database().insert('osimage', ubuntu_osimage)

    default_group = [
            {'column': 'name', 'value': str(BOOTSTRAP['GROUPS']['NAME'])},
            {'column': 'setupbmc', 'value': '1'},
            {'column': 'bmcsetupid', 'value': '1'},
            {'column': 'domain', 'value': 'cluster'},
            {'column': 'netboot', 'value': '1'},
            {'column': 'bootmenu', 'value': '0'},
            {'column': 'osimageid', 'value': osimage},
            {'column': 'osimage_filter', 'value': DEFAULT_OSIMAGE_FILTER}
        ]
    if install_mode in (None, 'legacy'):
        # the classic installer's diskless root. lpart mounts its own and writes its own fstab
        default_group += [
            {'column': 'partscript', 'value': "bW91bnQgLW8gbXBvbD1pbnRlcmxlYXZlIC10IHRtcGZzIHRtcGZzIC9zeXNyb290Cg=="},
            {'column': 'postscript', 'value': "ZWNobyAndG1wZnMgLyB0bXBmcyBtcG9sPWludGVybGVhdmUgMCAwJyA+PiAvc3lzcm9vdC9ldGMvZnN0YWIK"}]
    if default_redfishsetup()[0]:
        # the default profile is row 1, the way the bmcsetup one is; the flag is
        # what lets Luna create its accounts on the nodes' BMCs
        default_group += [{'column': 'redfishsetupid', 'value': '1'},
                          {'column': 'setupredfish', 'value': '1'}]
    Database().insert('group', default_group)

    # we call create plugin after group creation
    try:
        all_nodes_data = Helper().nodes_and_groups()
        group_plugin().postcreate(name=str(BOOTSTRAP['GROUPS']['NAME']), nodes=[])
        group_plugin().bulk(fullset=all_nodes_data)
    except Exception as exp:
        LOGGER.error(f"{exp}")
    # ------------------------------------------

#    ubuntu_group = [
#            {'column': 'name', 'value': 'ubuntu'},
#            {'column': 'setupbmc', 'value': '1'},
#            {'column': 'bmcsetupid', 'value': '1'},
#            {'column': 'domain', 'value': 'cluster'},
#            {'column': 'netboot', 'value': '1'},
#            {'column': 'bootmenu', 'value': '0'},
#            {'column': 'osimageid', 'value': ubuntu},
#            {'column': 'partscript', 'value': "bW91bnQgLXQgdG1wZnMgdG1wZnMgIiRyb290bW50Igo="},
#            {'column': 'postscript', 'value': "ZWNobyB0bXBmcyAvIHRtcGZzIGRlZmF1bHRzIDAgMCA+PiAiJHJvb3RtbnQiL2V0Yy9mc3RhYgo="}
#        ]
#    Database().insert('group', ubuntu_group)
#
#    # we call create plugin after group creation
#    try:
#        all_nodes_data = Helper().nodes_and_groups()
#        group_plugin().postcreate(name='ubuntu', nodes=[])
#        group_plugin().bulk(fullset=all_nodes_data)
#    except Exception as exp:
#        LOGGER.error(f"{exp}")
#    # ------------------------------------------

    group = Database().get_record(table='group')
    groupid = group[0]['id']
    groupname = group[0]['name']
    for nodex in BOOTSTRAP['HOSTS']['NODELIST']:
        default_node = [
            {'column': 'name', 'value': str(nodex)},
            {'column': 'groupid', 'value': str(groupid)},
            {'column': 'service', 'value': '0'},
        ]
        node_id = Database().insert('node', default_node)

        # we call create plugin after node creation
        try:
            all_nodes_data = Helper().nodes_and_groups()
            node_plugin().postcreate(name=str(nodex), group=groupname)
            node_plugin().bulk(fullset=all_nodes_data)
        except Exception as exp:
            LOGGER.error(f"{exp}")
        # ------------------------------------------

        network_details=Helper().get_network_details(BOOTSTRAP['NETWORKS'][networkname]['NETWORK'])
        avail_ip = Helper().get_available_ip(network_details['network'],
                                             network_details['subnet'],
                                             taken_ips)
        taken_ips.append(avail_ip)
        default_int = [
            {'column': 'nodeid', 'value': str(node_id)},
            {'column': 'interface', 'value': 'BOOTIF'}
        ]
        if_id = Database().insert('nodeinterface', default_int)
        default_ip = [
            {'column': 'tableref', 'value': 'nodeinterface'},
            {'column': 'tablerefid', 'value': str(if_id)},
            {'column': 'ipaddress', 'value': str(avail_ip)},
            {'column': 'networkid', 'value': networkid}
        ]
        #ip_id = Database().insert('ipaddress', default_ip)
        Database().insert('ipaddress', default_ip)

        bmcnetwork_details = Helper().get_network_details(BOOTSTRAP['NETWORKS'][bmcnetworkname]['NETWORK'])
        avail_ip = Helper().get_available_ip(bmcnetwork_details['network'],network_details['subnet'],bmctaken_ips)
        bmctaken_ips.append(avail_ip)
        bmc_int = [
            {'column': 'nodeid', 'value': str(node_id)},
            {'column': 'interface', 'value': 'BMC'}
        ]
        bmcif_id = Database().insert('nodeinterface', bmc_int)
        bmc_ip = [
            {'column': 'tableref', 'value': 'nodeinterface'},
            {'column': 'tablerefid', 'value': str(bmcif_id)},
            {'column': 'ipaddress', 'value': str(avail_ip)},
            {'column': 'networkid', 'value': bmcnetworkid}
        ]
        Database().insert('ipaddress', bmc_ip)

    default_group_interface = [
        {'column': 'groupid', 'value': '1'},
        {'column': 'interface', 'value': 'BOOTIF'},
        {'column': 'networkid', 'value': networkid}
    ]
    bmc_group_interface = [
        {'column': 'groupid', 'value': '1'},
        {'column': 'interface', 'value': 'BMC'},
        {'column': 'networkid', 'value': bmcnetworkid}
    ]

    bmcsetup_name='compute'
    if 'NAME' in BOOTSTRAP['BMCSETUP'] and BOOTSTRAP['BMCSETUP']['NAME']:
        bmcsetup_name=str(BOOTSTRAP['BMCSETUP']['NAME'])
    default_bmcsetup = [
        {'column': 'name', 'value': bmcsetup_name},
        {'column': 'userid', 'value': '2'},
        {'column': 'netchannel', 'value': '1'},
        {'column': 'mgmtchannel', 'value': '1'},
        {'column': 'username', 'value': str(BOOTSTRAP['BMCSETUP']['USERNAME'])},
        {'column': 'password', 'value': str(BOOTSTRAP['BMCSETUP']['PASSWORD'])}
    ]

    default_switch = [
        {'column': 'name', 'value': 'switch01'},
        {'column': 'oid', 'value': '.1.3.6.1.2.1.17.7.1.2.2.1.2'},
        {'column': 'read', 'value': 'public'},
        {'column': 'rw', 'value': 'trusted'}
    ]

    Database().insert('groupinterface', default_group_interface)
    Database().insert('groupinterface', bmc_group_interface)
    Database().insert('bmcsetup', default_bmcsetup)
    redfishsetup, redfishaccount = default_redfishsetup()
    if redfishsetup:
        Database().insert('redfishsetup', redfishsetup)
        Database().insert('redfishaccount', redfishaccount)
    Database().insert('switch', default_switch)
    current_time = str(time.time()).replace('.', '')
    new_bootstrapfile = f'/trinity/local/luna/daemon/config/bootstrap-{current_time}.ini'
    os.rename(bootstrapfile, new_bootstrapfile)
    return True


def default_install_mode(section=None):
    """
    The cluster-wide install_mode from an optional INSTALL_MODE in [CLUSTER]. Only a
    fresh cluster is bootstrapped, so an existing one keeps its value; absent means
    unset, which nodes and groups resolve to legacy.
    """
    mode = str((section or {}).get('INSTALL_MODE') or '').strip().lower()
    if not mode:
        return None
    if mode not in ['auto', 'sync', 'full', 'local', 'memboot', 'sanitize', 'legacy']:
        LOGGER.error(f'[CLUSTER] INSTALL_MODE {mode} is not one of auto, sync, full, local, '
                     'memboot, sanitize or legacy; install_mode left unset (legacy)')
        return None
    return mode


def default_redfishsetup(parser=None):
    """
    The default Redfish profile, from an optional [REDFISHSETUP] section: one
    account with the role a site wants Luna to work with. Optional so that a
    bootstrap.ini written before the section existed still starts a daemon; the
    installer renders it, with a generated password, the way it renders BMCSETUP.

    Returns the redfishsetup row and its account row, or (None, None).
    """
    parser = parser or configParser
    if not parser.has_section('REDFISHSETUP'):
        return None, None
    section = {key.upper(): value for key, value in parser.items('REDFISHSETUP')}
    username = section.get('USERNAME')
    password = section.get('PASSWORD')
    if not username or not password:
        LOGGER.warning('[REDFISHSETUP] needs USERNAME and PASSWORD; no default Redfish profile made')
        return None, None
    name = section.get('NAME') or 'default-redfishsetup'
    role = section.get('ROLE') or 'Administrator'
    redfishsetup = [
        {'column': 'name', 'value': name},
        {'column': 'scheme', 'value': 'https'},
        {'column': 'verify', 'value': '0'}
    ]
    redfishaccount = [
        {'column': 'redfishsetupid', 'value': '1'},
        {'column': 'name', 'value': 'default-redfishaccount'},
        {'column': 'username', 'value': username},
        {'column': 'password', 'value': password},
        {'column': 'role', 'value': role}
    ]
    return redfishsetup, redfishaccount


def restrict_database_files():
    """
    SQLite gives the wal and shm the mode of the database only when it creates them.
    """
    if CONSTANT['DATABASE']['DRIVER'] not in ('SQLite', 'SQLite3'):
        return
    for suffix in ('', '-wal', '-shm'):
        try:
            os.chmod(f"{CONSTANT['DATABASE']['DATABASE']}{suffix}", 0o600)
        except FileNotFoundError:
            pass
        except OSError as exp:
            LOGGER.error(f'Could not set the mode of the database file: {exp}')


def validate_bootstrap():
    """
    The main method should be called from outside.
    To perform and check the bootstrap.
    """
    LOGGER.info('########################## Main startup init ##########################')
    bootstrapfile = '/trinity/local/luna/daemon/config/bootstrap.ini'
    global BOOTSTRAP
    BOOTSTRAP = {
        'HOSTS': {'HOSTNAME': None, 'CONTROLLER': None, 'NODELIST': None, 'PRIMARY_DOMAIN': None},
        'NETWORKS': {'cluster': None, 'ipmi': None, 'ib': None},
        'GROUPS': {'NAME': None},
        'OSIMAGE': {'NAME': None},
        'BMCSETUP': {'USERNAME': None, 'PASSWORD': None}
    }
    bootstrapfile_check = Helper().check_path_state(bootstrapfile)
    LOGGER.info('########################### DB/TABLE check ############################')
    db_check=check_db()
    db_tables_check = False
    if db_check is True:
        db_tables_check=DBStructure().check_db_tables()
    LOGGER.info(f'db_check = [{db_check}], db_tables_check = [{db_tables_check}]')

    LOGGER.info('########################## Bootstrap checks ###########################')
    if bootstrapfile_check is True and db_check is True:
        if db_tables_check is False:
            LOGGER.warning('Initial config not present in database. Proceeding with bootstrapping')
            LOGGER.info('########################### Bootstrap Start ###########################')
            LOGGER.info('---------------> Parsing Config')
            if not get_config(bootstrapfile):
                LOGGER.info('---------------> STOP !!!')
                return False
            LOGGER.info('---------------> Setting up shop')
            if not bootstrap(bootstrapfile):
                LOGGER.info('---------------> STOP !!!')
                return False
            LOGGER.info('########################## Bootstrap Finish ###########################')
        else:
            LOGGER.warning(f'{bootstrapfile} is still present. Please remove the file')
    elif db_check is False:
        LOGGER.error('Database is unavailable.')
        return False
    elif db_tables_check is False:
        LOGGER.error('Database requires initialization but bootstrap.ini file is missing')
        return False

    LOGGER.info('######################### Other startup checks ########################')
    restrict_database_files()
    verify_and_set_beacon()
    legacy_and_forward_fixes()
    migrate_switch_interfaces()
    cleanup_queue_and_status()
    cleanup_and_init_ping()
    LOGGER.info('################################ Done #################################')
    return True
