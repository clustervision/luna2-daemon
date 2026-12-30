#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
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

This endpoint can be contacted to obtain service status.
"""

__author__      = "Sumit Sharma"
__copyright__   = "Copyright 2025, Luna2 Project"
__license__     = "GPL"
__version__     = "2.2"
__maintainer__  = "Sumit Sharma"
__email__       = "sumit.sharma@clustervision.com"
__status__      = "Development"


import re
from common.constant import CONSTANT
from utils.log import Log
from utils.service import Service
from utils.helper import Helper
from utils.database import Database
from utils.monitor import Monitor as monitor
from utils.status import Status
from utils.audit import Audit
from utils.queue import Queue
from utils.redfish import RedfishAccess
from utils.redfish_accounts import RedfishAccounts

# How long after a node says its BMC is configured before we try to read it. Long
# enough for a BMC to finish applying a static address and bring its HTTP service
# up, short enough that the inventory is there by the time anyone looks.
COLLECT_DELAY = '5m'


try:
    PLUGIN_PATH = CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]
    HOOKS_PLUGINS = Helper().plugin_finder(f'{PLUGIN_PATH}/hooks/monitor')
    NodeMonitorPlugin = Helper().plugin_load(HOOKS_PLUGINS,'hooks/monitor','node')
except Exception as exp:
    LOGGER = Log.get_logger()
    LOGGER.error(f"Problems encountered while pre-loading detection plugin: {exp}")


class Monitor():
    """
    This class is responsible to monitor all the services.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()


    def service_monitor(self, name=None):
        """
        This method will check the status of a service
        """
        status=False
        if name == "luna2":
            # response, code = Helper().checkdbstatus()
            response, status = 'Helper Method checkdbstatus is missing', True
            self.logger.info(f'Database status is: {response}.')
        returned = Service().luna_service(name, 'status')
        status=returned[0]
        response=returned[1]
        return status, response


    def get_nodestatus(self, node=None):
        """
        This method will check the status of a node
        """
        status=False
        response = {"monitor": {"status": { node: { } } } }
        db_node = Database().get_record_join(['monitor.*'],['monitor.tablerefid=node.id'],
                                             ["monitor.tableref='node'",f"node.name='{node}'"])
        if db_node:
            status = True
            state,servicestatus=monitor().installer_state(db_node[0]['state'],db_node[0]['status'])
            response['monitor']['status'][node]['status'] = servicestatus
            response['monitor']['status'][node]['state'] = db_node[0]['state']
        else:
            response = None
            status = False
        return status, response


    def get_itemstatus(self, item=None, name=None):
        """
        This method will check the status of an item by the supplied name
        """
        status=False
        if not name:
            return status, "Invalid request: name not provided"
        response = {"monitor": {"status": { name: { } } } }
        tablerefid = 0
        if item:
            tablename = item
            where = f"id='{name}' OR name='{name}';"
            if item in ['ha', 'mother']:
                tablename = 'reference'
                where = f"tableref='{item}' and tablerefname='{name}'"
            elif item == 'sync':
                tablename = 'osimage'
            db_item = Database().get_record(table=tablename, where=where)
            if db_item:
                tablerefid = db_item[0]['id']
        elif name:
            item = name

        where = f"tableref='{item}' AND tablerefid='{tablerefid}'"
        db_item = Database().get_record(table='monitor', where=where)
        if db_item:
            status = True
            response['monitor']['status'][name]['status'] = db_item[0]['status']
            response['monitor']['status'][name]['state'] = db_item[0]['state'] or name+" ok"
        else:
            response = None
            status = False
        return status, response


    def get_itemsstatus(self,item=None):
        """
        This method return a generic state of all called for item. item could be osimage or sync
        """
        status=False
        if not item:
            return status, "Invalid request: item not provided"
        response = {"monitor": {"status": { item: { } } } }
        tablerefid = 0
        tablename = item
        tableref = ''
        if item in ['ha', 'mother']:
            tablename = 'reference'
            tableref = 'tableref'
        elif item == 'sync':
            tablename = 'osimage'
        db_items = Database().get_record_join([f'{tablename}.{tableref}name','monitor.state','monitor.status',
                                               'monitor.updated'],
                                              [f'monitor.tablerefid={tablename}.id'],
                                              [f"monitor.tableref='{item}'"])
        if db_items:
            status = True
            for db_item in db_items:
                servicestatus = db_item['status']
                if item == "node":
                    _,servicestatus=monitor().installer_state(db_item['state'],db_item['status'])
                state = db_item['state'] or "ok"
                entry = {"state": db_item[tableref+'name']+" "+state,
                         "status": f"{servicestatus}"}
                if item == "node":
                    # when the node last reported, which is what separates the nodes
                    # in the boot happening now from the ones that booted last month
                    entry['updated'] = db_item['updated']
                response['monitor']['status'][item][db_item[tableref+'name']] = entry
        else:
            response = None
            status = False
        return status, response


    def update_nodestatus(self, node=None, request_data=None):
        """
        This method will update the status of a node
        """
        status=False
        response = 'Bad Request'
        if request_data:
            try:
                state = request_data['monitor']['status'][node]['state']
                node_status = None
                if 'status' in request_data['monitor']['status'][node].keys():
                    node_status = request_data['monitor']['status'][node]['status']
                where = f"id = '{node}' OR name = '{node}';"
                node_db = Database().get_record(table='node', where=where)
                if node_db:
                    self.logger.info(f"node {node}: {state}, {node_status or 'ok'}")
                    row = [{"column": "tableref", "value": "node"},
                           {"column": "tablerefid", "value": node_db[0]['id']},
                           {"column": "state", "value": state},
                           # when, so one boot can be told from the last one. A node
                           # that finished reports install.booted and is otherwise
                           # indistinguishable from a node that booted a month ago.
                           {"column": "updated", "value": "NOW"}]
                    if state == 'install.refused' and not node_status:
                        # the installer reports a refusal again when it parks, without the reason: keep it
                        kept = Database().get_record(table='monitor', where=f"tableref='node' AND tablerefid='{node_db[0]['id']}' AND state='install.refused'")
                        node_status = kept and kept[0]['status']
                    if node_status:
                        row.append({"column": "status", "value": node_status})
                    result = Database().insert('monitor',row,replace=True)
                    if result:
                        status=True
                        response = f'Node {node} updated'
                        self.redfish_on_setupbmc(nodename=node_db[0]['name'], state=state)
                        try:
                            function_name = state.replace('.','_')
                            function_name = function_name.replace(' ','_')
                            if function_name and function_name in vars(NodeMonitorPlugin):
                                plugin_function = getattr(NodeMonitorPlugin,function_name)
                                result, message = plugin_function(NodeMonitorPlugin,name=node)
                            else:
                                self.logger.debug(f"function {function_name} not found in node monitor plugin")
                        except Exception as exp:
                            self.logger.error(f"{exp}")
                    else:
                        status=False
                        response = f'Node {node} update not succesful'
                else:
                    response = 'Node is not present'
                    status=False
            except KeyError:
                response = 'Invalid request: URL Node is not matching with requested node'
                status=False
        return status, response


    def redfish_on_setupbmc(self, nodename=None, state=None):
        """
        This method queues an out-of-band inventory collection when a node reports
        that its BMC has just been configured (TRIX-2028).

        Event-driven, and it has to be. install.setupbmc lasts about as long as it
        takes ipmitool to write a few LAN settings, so anything sampling node state
        on a timer would see it on a handful of nodes and miss it on the rest -
        which is worse than missing it everywhere, because it looks like it works.
        This runs at the moment the node reports.

        It only queues. The collection is somebody else's turn - draining it here
        would make a node's status update wait on its BMC answering, and the node
        is mid-install.

        Deliberately not in the monitor plugin, though that plugin already declares
        an install_setupbmc hook and is called just below. That file is a site's to
        replace, and a plugin here is dumb by contract - this is daemon behaviour
        and belongs in the daemon. The hook stays theirs.
        """
        if str(state or '') != 'install.setupbmc':
            return False
        # a firmware flash that reset this BMC left a restore owed; setupbmc has just
        # given the BMC its address back, and the node is holding its install for
        # this, so it goes first and is not deferred (TRIX-2035)
        from utils.firmware_push import FirmwarePush
        FirmwarePush().queue_restore(nodename=nodename)
        status, reason = RedfishAccess().for_node(nodename=nodename)
        if not status:
            # a node nobody configured Redfish for would have every collection
            # refused, so queueing four thousand of them is work and log noise for
            # a foregone answer. Said out loud rather than skipped quietly
            self.logger.info(f'{nodename} reported its BMC configured, but no '
                             f'inventory was queued: {reason}')
            return False
        # deferred, not retried. Luna has just given this BMC its address with
        # ipmitool and the node is still installing; the BMC is not necessarily
        # answering Redfish yet, and a collection fired now would mostly fail.
        #
        # The queue already does this: next_task_in_queue selects on
        # created <= now, so a task created in the future is invisible until then
        # and remains selectable for the hour after. A delay costs one column and
        # replaces a retry loop, a backoff and a give-up count - none of which have
        # to be written, tuned or explained.
        #
        # The fifteen-minute duplicate collapse is unaffected: a future created
        # time is still inside its window, so a node reporting twice queues once.
        provision = RedfishAccounts().wanted(nodename=nodename)
        if provision:
            # the accounts first: the collection below authenticates as one of
            # them, and on a fresh BMC none exists until this has run. Same
            # subsystem and the same delay, drained in one sweep on the master
            Queue().add_task_to_queue(task='provision_redfish_accounts', param=nodename,
                                      subsystem='redfish', when=COLLECT_DELAY)
        Queue().add_task_to_queue(task='collect_redfish_inventory', param=nodename,
                                  subsystem='redfish', when=COLLECT_DELAY)
        self.logger.info(f'{nodename} reported its BMC configured; '
                         f"{'account provisioning and ' if provision else ''}an out-of-band "
                         f'inventory collection is queued for {COLLECT_DELAY} from now')
        return True


    def update_itemstatus(self, item=None, name=None, request_data=None):
        """
        This method will update the status of a an item
        """
        status=False
        response = 'Bad Request'
        if request_data:
            try:
                state = request_data['monitor']['status'][name]['state']
                item_status = False
                if 'status' in  request_data['monitor']['status'][name]:
                    item_status = request_data['monitor']['status'][name]['status']
                if 'item' in  request_data['monitor']['status'][name]:
                    item = request_data['monitor']['status'][name]['item']
                if isinstance(item_status, bool):
                    state,item_status=monitor().item_state(state,item_status)
                self.logger.info(f"item {item}/{name}: {state}, {item_status}")
                tablerefid = 0
                if item:
                    tablename = item
                    where = f"id = '{name}' OR name = '{name}';"
                    if item in ['ha', 'mother']:
                        tablename = 'reference'
                        where = f"tableref='{item}' and tablerefname='{name}'"
                    elif item == 'sync':
                        tablename = 'osimage'
                    item_db = Database().get_record(table=tablename, where=where)
                    if item_db:
                        tablerefid = item_db[0]['id']
                    elif item in ['ha', 'mother']:
                        row = [{"column": "tableref", "value": item},
                               {"column": "tablerefname", "value": name}]
                        result = Database().insert('reference',row)
                        if result:
                            tablerefid = result
                   
                elif name:
                    item = name
                else:
                    status = False
                    return status, "Invalid request: Neither item or name provided"
                row = [{"column": "tableref", "value": item},
                       {"column": "tablerefid", "value": tablerefid},
                       {"column": "state", "value": state}]
                if item_status:
                    row.append({"column": "status", "value": item_status})
                result = Database().insert('monitor',row,replace=True)
                if result:
                    status=True
                    response = f'Item {item} updated'
                else:
                    status=False
                    response = f'Item {item} update not succesful'
            except KeyError:
                response = 'Invalid request: URL item Name is not matching with requested name'
                status=False
            except Exception as exp:
                self.logger.info(f"EXP: {exp}")
                response = 'Invalid request: {exp}'
                status=False
        return status, response


    def get_queue(self):
        """
        This method generates a list of tasks in the queue
        """
        status=True
        response = []
        queue = Database().get_record(table='queue', orderby='created')
        if queue:
            status=True
            for task in queue:
                details={}
                details['level']='maintask'
                if task['noeof']:
                    details['level']='subtask'
                for item in ['id','request_id','username_initiator','created','subsystem','task','status']:
                    if item == 'id':
                        details['queue_id']=task[item]
                    else:
                        details[item]=task[item]
                details['task']+=f" {task['param']}"
                response.append(details)
        return status, response


    def get_audit(self, limit='100', since=''):
        """
        This method reads the audit trail, newest first: at most limit lines, from since on
        """
        if not str(limit).isdecimal():
            return False, 'Invalid request: limit must be a whole number'
        return True, Audit.read(int(limit), since)


    def get_status(self):
        """
        This method generates a list of messages in the status table
        """
        status=True
        response = []
        statuslist = Database().get_record(table='status', orderby='created')
        if statuslist:
            status=True
            for line in statuslist:
                details={}
                for item in ['request_id','username_initiator','created','read','message']:
                    details[item]=line[item]
                response.append(details)
        return status, response


    def insert_status_messages(self, request_data=None):
        status=False
        response = 'Bad Request'
        if request_data:
            data=request_data['monitor']['status']
            self.logger.debug(f"RESPONSE RECEIVED: {request_data}")
            if 'request_id' in data:
                status=True
                response="success"
                if 'remote_request_id' in data and 'remote_host' in data:
                    Status().add_message(data['request_id'], '__remote__', 'message on remote host', data['remote_request_id'], data['remote_host'])
                elif 'messages' in data:
                    for record in data['messages']:
                        if 'message' in record:
                            Status().add_message(data['request_id'], '__remote__', record['message'], record.get('remote_request_id'), record.get('remote_host'), record.get('status', 200))
        return status, response

