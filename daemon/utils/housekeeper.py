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
This Is a class to assist in housekeeping related items. e.g. the cleanup thread lives here.

"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import concurrent.futures
from time import sleep
import os
import sys
from utils.log import Log
from utils.database import Database
from common.constant import CONSTANT
from utils.helper import Helper
# below are needed to accomodate for the housekeeper
from utils.queue import Queue
from utils.osimage import OsImage
from utils.service import Service
from base.monitor import Monitor
from base.node import Node
# H/A and journal funcs
from utils.ha import HA
from utils.journal import Journal
from utils.tables import Tables

try:
    PLUGIN_PATH = CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]
    CONFIG_PLUGINS = Helper().plugin_finder(f'{PLUGIN_PATH}/hooks/config')
    NodeConfigPlugin = Helper().plugin_load(CONFIG_PLUGINS,'hooks/config','node')
    GroupConfigPlugin = Helper().plugin_load(CONFIG_PLUGINS,'hooks/config','group')
    DETECTION_PLUGINS = Helper().plugin_finder(f'{PLUGIN_PATH}/boot/detection')
    DetectionPlugin = Helper().plugin_load(DETECTION_PLUGINS,'boot/detection','switchport')
except Exception as exp:
    LOGGER = Log.get_logger()
    LOGGER.error(f"Problems encountered while pre-loading detection plugin: {exp}")


class Housekeeper(object):

    def __init__(self):
        self.logger = Log.get_logger()

    def tasks_mother(self,event):
        counter=1
        self.logger.info("Starting tasks thread")
        prev_mother_status=None
        ha_object=HA()
        if (not ha_object.get_hastate()) or ha_object.get_role():
            counter=3
        while True:
            try:
                counter+=1
                if counter > 3:
                    counter=0
                    while next_id := Queue().next_task_in_queue('housekeeper'):
                        Queue().log_tasks_in_queue(subsystem='housekeeper')
                        remove_from_queue=True
                        self.logger.info(f"tasks_mother sees job in queue as next: {next_id}")
                        details=Queue().get_task_details(next_id)
                        request_id=None
                        request_id=details['request_id']
                        task = details['task']
                        first,second,*_=details['param'].split(':')+[None]+[None]
                        self.logger.info(f"tasks_mother will work on {task} {first}")

                        match task:
                            case 'restart'|'reload'|'only_start':
                                service=first
                                if service in ['dhcp','dhcp6','dns']:
                                    # off the queue before the render reads the DB, so a change made meanwhile queues its own run
                                    Queue().remove_task_from_queue(next_id)
                                    response, code = Service().luna_service(service, task)
                            case 'run_bulk':
                                run_bulk = True
                                if second and second == 'master':
                                    if ha_object.get_hastate():
                                        if not ha_object.get_role():
                                            run_bulk = False
                                if run_bulk:
                                    ret,mesg = False, "invalid or non-existing method called"
                                    all_nodes_data = Helper().nodes_and_groups()
                                    if first == 'node':
                                        ret,mesg=NodeConfigPlugin().bulk(fullset=all_nodes_data)
                                    elif first == 'group':
                                        ret,mesg=GroupConfigPlugin().bulk(fullset=all_nodes_data)
                                    if not ret:
                                        self.logger.error(f"bulk {first} operation: {mesg}")
                            case 'cleanup_old_file':
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                returned=OsImage().cleanup_file(first)
                                status=returned[0]
                                if status is False and len(returned)>1:
                                    self.logger.error(f"cleanup_file: {returned[1]}")
                            case 'cleanup_old_provisioning':
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                returned=OsImage().cleanup_provisioning(first)
                                status=returned[0]
                                if status is False and len(returned)>1:
                                    self.logger.error(f"cleanup_provisioning: {returned[1]}")
                            case 'remove_osimage_path':
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                if first and len(first) > 2 and first.startswith('/'):
                                    if os.path.exists(first):
                                        self.logger.info(f"Removing path {first}")
                                        returned=OsImage().remove_image_path(first)
                                        if returned[0] is False:
                                            self.logger.error(f"remove_osimage_path: {returned[1]}")
                                    else:
                                        self.logger.error(f"Path {first} does not exist. Cannot remove")
                                else:
                                    self.logger.error(f"Path {first} is not safe. Cannot remove")
                            case 'check_removed_osimage':
                                name,path=details['param'].split(':',1)
                                leftover=os.path.exists(path) and not Database().id_by_name('osimage', name)
                                new_state = f'osimage {name} removed, but still on disk'
                                status,current=Monitor().get_itemstatus(item='mother', name='journal')
                                current=current['monitor']['status']['journal'] if status else {}
                                state = None
                                # only over an ok entry: a journal_mother problem or another image stays on show
                                if leftover and str(current.get('status')) == '200':
                                    state = {'state': new_state, 'status': '501'}
                                elif not leftover and current.get('state') == new_state:
                                    state = {'state': 'journal_mother ok', 'status': '200'}
                                if state:
                                    Monitor().update_itemstatus(item='mother', name='journal',
                                                                request_data={'monitor': {'status': {'journal': state}}})
                                if leftover:
                                    # forced: this run is still in the queue and would count as the same task
                                    Queue().add_task_to_queue(task=task, param=details['param'], subsystem='housekeeper',
                                                              request_id=request_id, force=True, when='5m')
                            case 'remove_osimage_on_remote':
                                if ha_object.get_hastate():
                                    osimage=first
                                    self.logger.info(f"Removing remote osimage {osimage}")
                                    ret,mesg=Journal().add_request(function='OsImager.remove_osimage',object=osimage,keeptrying=60)
                            case 'sync_osimage_with_master':
                                osimage=first
                                master=second
                                # Not 'success': nothing has been fetched yet. The calls below only
                                # queue the work, and 'ret' tracks whether the journal accepted the
                                # request - never whether a byte arrived, which happens later and
                                # elsewhere. Downloader.report_sync_outcome overwrites this with the
                                # real result once the transfer has actually run.
                                new_state = f'Image sync queued for {osimage}'
                                state = {'monitor': {'status': {osimage: {'state': new_state, 'status': '200'} } } }
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                ret,mesg=Journal().add_request(function='OsImager.schedule_cleanup',object=osimage,keeptrying=60)
                                if ret is True:
                                    osimage_data=Database().get_record(table='osimage', where=f"name='{osimage}'")
                                    if osimage_data:
                                        payload={'config':{'osimage':{osimage: {}}}}
                                        for file in ['kernelfile','initrdfile','imagefile']:
                                            payload['config']['osimage'][osimage][file]=osimage_data[0][file]
                                        ret,mesg=Journal().add_request(function='OSImage.update_osimage',object=osimage,payload=payload)
                                    if ret is True:
                                        ret,mesg=Journal().add_request(function='Downloader.pull_image_files',object=osimage,param=master)
                                    if ret is True:
                                        ret,mesg=Journal().add_request(function='OsImager.schedule_provision',object=osimage,param='housekeeper')
                                    if ret is True and HA().get_syncimages() is True:
                                        ret,mesg=Journal().add_request(function='Queue.add_task_to_queue_legacy',object=f'unpack_osimage:{osimage}',param='housekeeper')
                                    elif HA().get_syncimages() is False:
                                        self.logger.warning("Sync images is set to false, skipping remote controller image content syncing to image path")
                                if not ret and mesg:
                                    self.logger.warning(f"While working on sync_osimage_with_master task {next_id}, adding to journal returned: {mesg}")
                                    new_state = f'Image sync failed for {osimage}: {mesg}'
                                    state = {'monitor': {'status': {osimage: {'state': new_state, 'status': '501'} } } }
                                    Queue().update_task_status_in_queue(next_id,'stuck')
                                    remove_from_queue=False
                                Monitor().update_itemstatus(item='sync', name=osimage, request_data=state)
                            case 'provision_osimage':
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                OsImage().provision_osimage(next_id,request_id)
                            case 'unpack_osimage':
                                details=Queue().get_task_details(next_id)
                                osimage=details['param']
                                new_state = 'image unpack success'
                                state = {'monitor': {'status': {osimage: {'state': new_state, 'status': '200'} } } }
                                Queue().update_task_status_in_queue(next_id,'in progress')
                                status = OsImage().unpack_osimage(next_id,request_id)
                                if not status:
                                    sleep(5)
                                    self.logger.warning("first attempt to unpack osimage failed. Retrying one more time")
                                    status = OsImage().unpack_osimage(next_id,request_id)
                                    if not status:
                                        new_state = f'image unpack failed'
                                        state = {'monitor': {'status': {osimage: {'state': new_state, 'status': '501'} } } }
                                Monitor().update_itemstatus(item='sync', name=osimage, request_data=state)
                            case _:
                                self.logger.warning(f"tasks_mother doesn't know how to handle task {task} {first} {second}")

                        if remove_from_queue:
                            Queue().remove_task_from_queue(next_id)
                mother_status = True

            except Exception as exp:
                exc_type, exc_obj, exc_tb = sys.exc_info()
                self.logger.error(f"tasks_mother up thread encountered problem: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
                exp = str(exp).replace("'",'').replace("'",'')
                mother_status = False
                mother_state = {'monitor': {'status': {'tasks': {'state': f"tasks_mother execution problems detected: {exp}", 'status': '500'} }}}

            if prev_mother_status is None or prev_mother_status != mother_status:
                if mother_status:
                    mother_state = {'monitor': {'status': {'tasks': {'state': 'tasks_mother ok', 'status': '200'} }}}
                Monitor().update_itemstatus(item='mother', name='tasks', request_data=mother_state)
            prev_mother_status = mother_status

            if event.is_set():
                return
            sleep(5)


    def osimage_tasks_mother(self,event):
        self.logger.info("Starting osimage pending tasks thread")
        try:
            ha_object=HA()
            if ha_object.get_hastate(): # we're part of an HA setup
                insync_check=0
                sleep(3) # we sleep a tiny bit to ensure journal mother has time to set in_sync to False
                while ha_object.get_insync() is False:
                    if insync_check < 1:
                        self.logger.info(f"osimage_tasks_mother is waiting for controller to get insync...")
                        insync_check=40
                    insync_check-=1
                    if event.is_set():
                        return
                    sleep(5)
                if not ha_object.get_role(): # not master
                    self.logger.warning(f"osimage_tasks_mother will clear queued osimage tasks as I am no longer master")
                    Queue().remove_task_from_queue_by_subsystem('osimage')
                    return
            tasks=Queue().get_expired_tasks(subsystem='osimage')
            if tasks:
                Queue().log_tasks_in_queue(subsystem='osimage')
            for task in tasks:
                details=Queue().get_task_details(task)
                action=details['task']
                first,second,third,*_=details['param'].split(':')+[None]+[None]+[None]
                self.logger.warning(f"removing expired queued osimage task {task}: {action} {first}")
                Queue().remove_task_from_queue(task)
            Queue().log_tasks_in_queue(subsystem='osimage')
            self.logger.info("Spawning osimage pending tasks worker")
            with concurrent.futures.ProcessPoolExecutor(max_workers=1) as executor:
                future = executor.submit(OsImage().osimage_mother_wrapper)
                future.result()
            #executor = concurrent.futures.ProcessPoolExecutor(max_workers=1)
            #executor.submit(OsImage().osimage_mother_wrapper)
        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"osimage_tasks_mother up thread encountered problem: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            self.logger.warning(f"osimage_tasks_mother will clear queued osimage tasks to prevent blockage of new tasks")
            Queue().remove_task_from_queue_by_subsystem('osimage')
        self.logger.info("Exiting osimage pending tasks thread")


    def cleanup_mother(self,event):
        clean_counter=0
        reap_counter=0
        self.logger.info("Starting cleanup thread")
        prev_mother_status=None
        ha_object=HA()
        while True:
            try:
                clean_counter+=1
                reap_counter+=1
                # runtime safety net for osimage, master only, on a ~30s cadence (this loop sleeps 5s,
                # so every 6th pass): abort chains whose worker died so the queue empties. The mother is
                # the primary EOF/cleanup path; this only catches what a hard-killed or never-spawned
                # process cannot do for itself, so it does not need to run every few seconds. HA gate
                # lives here (the housekeeper owns HA); the osimage logic itself stays HA-free in OsImage.
                if reap_counter >= 6:
                    reap_counter=0
                    if (not ha_object.get_hastate()) or ha_object.get_role():
                        OsImage().reap_osimage_queue()
                if clean_counter > 120:
                    clean_counter=0
                    records=Database().get_record_query("select id,message from status where created<datetime('now','-1 hour')") # only sqlite compliant. rest pending
                    for record in records:
                        self.logger.info(f"cleaning up status id {record['id']} : {record['message']}")
                        where = [{"column": "id", "value": record['id']}]
                        Database().delete_row('status', where)
                    records=Database().get_record_query("select id,peer from tracker where updated<datetime('now','-6 hour')") # only sqlite compliant. rest pending
                    for record in records:
                        self.logger.info(f"cleaning up tracker id {record['id']} : {record['peer']}")
                        where = [{"column": "id", "value": record['id']}]
                        Database().delete_row('tracker', where)
                    records=Database().get_record_query("select ipaddress from reservedipaddress where created<datetime('now','-10 minute')") # only sqlite compliant. rest pending
                    for record in records:
                        self.logger.info(f"cleaning up reserved ipaddress {record['ipaddress']}")
                        where = [{"column": "ipaddress", "value": record['ipaddress']}]
                        Database().delete_row('reservedipaddress', where)
                    self.report_incomplete_osimages(ha_object)
                mother_status = True

            except Exception as exp:
                self.logger.error(f"clean up thread encountered problem: {exp}")
                exp = str(exp).replace("'",'').replace("'",'')
                mother_status = False
                mother_state = {'monitor': {'status': {'cleanup': {'state': f"cleanup_mother execution problems detected: {exp}", 'status': '500'} }}}

            if prev_mother_status is None or prev_mother_status != mother_status:
                if mother_status:
                    mother_state = {'monitor': {'status': {'cleanup': {'state': 'cleanup_mother ok', 'status': '200'} }}}
                Monitor().update_itemstatus(item='mother', name='cleanup', request_data=mother_state)
            prev_mother_status = mother_status

            if event.is_set():
                return
            sleep(5)


    def report_incomplete_osimages(self,ha_object):
        """
        Say so when this controller does not hold what its own configuration names.

        Reporting only. It deliberately does not repair: a fetch that failed is
        retried where it failed, in pull_image_files, which is the only place that
        knows. What is left over here is the case no retry can fix - an artefact
        that is not on this controller and is not coming, because the sync
        happened while it was down, because someone removed the file, or because
        the configuration names something that exists nowhere at all. Every one of
        those needs a person, not another fetch.

        That is not hypothetical: the first run of this found an osimage whose
        three artefacts are present on neither controller. Nothing could have
        fetched those. Saying so is the whole value.

        Runs on both roles. A master that cannot serve an artefact to nodes or to
        a peer is worse off than a slave missing one, not better.
        """
        try:
            if not ha_object.get_hastate():
                return
            for osimage, files in OsImage().artefacts_missing_locally().items():
                state = f"Image incomplete on {ha_object.get_me()}: {', '.join(files)} missing"
                self.logger.error(state)
                Monitor().update_itemstatus(item='sync', name=osimage,
                                            request_data={'monitor':{'status':{osimage:{'state':state,'status':'501'}}}})
        except Exception as exp:
            self.logger.error(f"checking osimage artefacts encountered a problem: {exp}")


    def switchport_scan(self,event):
        counter=118
        self.logger.info("Starting switch port scan thread")
        while True:
            try:
                counter+=1
                if counter > 120:
                    counter=0
                    # the management IP lives on the switch's mgmt=1 interface (unify model); feed
                    # that address to the SNMP port-detection plugin.
                    switches = Database().get_record_join(
                        ['switch.*', 'ipaddress.ipaddress'],
                        ['ipaddress.tablerefid=switchinterface.id', 'switchinterface.switchid=switch.id'],
                        ['ipaddress.tableref="switchinterface"', 'switchinterface.mgmt=1'])
                    self.logger.debug(f"switches {switches}")
                    if switches:
                        DetectionPlugin().clear()
                        for switch in switches:
                            uplinkports = []
                            if switch['uplinkports']:
                                uplinkportsstring = switch['uplinkports'].replace(' ','')
                                uplinkports = uplinkportsstring.split(',')
                            DetectionPlugin().scan(name=switch['name'], ipaddress=switch['ipaddress'],
                                                   oid=switch['oid'], read=switch['read'], rw=switch['rw'],
                                                   uplinkports=uplinkports)
            except Exception as exp:
                exc_type, exc_obj, exc_tb = sys.exc_info()
                self.logger.error(f"switch port scan thread encountered problem: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            if event.is_set():
                return
            sleep(5)


    def invalid_config_mother(self, event):
        loop_counter=57
        node_log_counter=30
        osimage_log_counter=50
        self.logger.info("Starting invalid config thread")
        files_path = CONSTANT['FILES']['IMAGE_FILES']
        prev_mother_status=None
        while True:
            try:
                loop_counter+=1
                if loop_counter > 60:
                    loop_counter=0
                    node_log_counter+=1
                    all_nodes = Database().get_record(table='node')
                    if all_nodes:
                        for node in all_nodes:
                            status, node_response = Node().get_node(node['name'])
                            if status:
                                OK=True
                                for key, value in node_response['config']['node'][node['name']].items():
                                    if value == '!!Invalid!!':
                                        OK=False
                                        if node_log_counter > 30:
                                            self.logger.warning(f"Node {node['name']} has invalid config: {key} is {value}")
                                        new_state = f'Node configuration for {key} is invalid'
                                        state = {'monitor': {'status': {node['name']: {'state': new_state, 'status': '501'} } } }
                                        status, monitor_response = Monitor().get_nodestatus(node['name'])
                                        if status:
                                            current_state = monitor_response['monitor']['status'][node['name']]['state']
                                            if current_state != new_state:
                                                self.logger.info(f"{node['name']} current state: {current_state} transition to {new_state}")
                                                Monitor().update_nodestatus(node['name'], state)
                                        else:
                                            Monitor().update_nodestatus(node['name'], state)
                                if OK:
                                    status, monitor_response = Monitor().get_nodestatus(node['name'])
                                    if status:
                                        current_status = monitor_response['monitor']['status'][node['name']]['status']
                                        if current_status == '501':
                                            self.logger.warning(f"Node {node['name']} had invalid config but has been corrected")
                                            state = {'monitor': {'status': {node['name']: {'state': None, 'status': '200'} } } }
                                            Monitor().update_nodestatus(node['name'], state)
                            else:
                                self.logger.error(f"Node {node['name']} lookup returned {status}")
                        if node_log_counter > 30:
                            node_log_counter=0

                    osimage_log_counter+=1
                    all_images = Database().get_record(table='osimage')
                    if all_images:
                        for image in all_images:
                            current_status, current_state, new_state, OK = None, None, None, True
                            status, monitor_response = Monitor().get_itemstatus(item='osimage', name=image['name'])
                            if status:
                                current_status = monitor_response['monitor']['status'][image['name']]['status']
                                current_state = monitor_response['monitor']['status'][image['name']]['state']
                            for item in ['imagefile','kernelfile','initrdfile']:
                                if image[item] is None:
                                    if new_state is None:
                                        new_state=''
                                    new_state+=f'{item} defined as {image[item]};'
                                    OK=False
                                elif not os.path.isfile(files_path+'/'+image[item]):
                                    if new_state is None:
                                        new_state=''
                                    new_state+=f'non existent {item} {image[item]};'
                                    OK=False
                                if not OK:
                                    if osimage_log_counter > 50:
                                        self.logger.warning(f"OsImage {image['name']} has non existing {item} {image[item]}")
                            if OK:
                                if current_status == '501':
                                    self.logger.warning(f"OsImage {image['name']} had invalid config but has been corrected")
                                    state = {'monitor': {'status': {image['name']: {'state': new_state, 'status': '200'} } } }
                                    Monitor().update_itemstatus(item='osimage', name=image['name'], request_data=state)
                            else:
                                if current_status == '200':
                                    if current_state is None or current_state != new_state:
                                        self.logger.info(f"{image['name']} current state: {current_state} transition to {new_state}")
                                    state = {'monitor': {'status': {image['name']: {'state': new_state, 'status': '501'} } } }
                                    Monitor().update_itemstatus(item='osimage', name=image['name'], request_data=state)
                            if current_status is None:
                                state = {'monitor': {'status': {image['name']: {'state': new_state, 'status': OK} } } }
                                Monitor().update_itemstatus(item='osimage', name=image['name'], request_data=state)
                        if osimage_log_counter > 50:
                            osimage_log_counter=0
                mother_status = True

            except Exception as exp:
                exc_type, exc_obj, exc_tb = sys.exc_info()
                self.logger.error(f"invalid config thread encountered problem: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
                exp = str(exp).replace("'",'').replace("'",'')
                mother_status = False
                mother_state = {'monitor': {'status': {'invalid': {'state': f"invalid_mother execution problems detected: {exp}", 'status': '500'} }}}

            if prev_mother_status is None or prev_mother_status != mother_status:
                if mother_status:
                    mother_state = {'monitor': {'status': {'invalid': {'state': 'invalid_mother ok', 'status': '200'} }}}
                Monitor().update_itemstatus(item='mother', name='invalid', request_data=mother_state)
            prev_mother_status = mother_status

            if event.is_set():
                return
            sleep(5)


    def journal_mother(self,event):
        self.logger.info("Starting Journal/Replication thread")
        hardsync_enabled=True # experimental hard table sync based on checksums. handle with care!
        startup_controller=True
        syncpull_status=False
        sync_counter=0
        ping_counter=3
        ping_check=4
        sum_counter=0
        insync_check=140
        oosync_counter=0
        ping_status, check_status = True, True
        monitor_insync_check=0
        prev_mother_status=None
        prev_insync_status=None
        prev_ping_status=None
        prev_check_status=None
        try:
            ha_object=HA()
            if not ha_object.get_hastate():
                self.logger.info(f"Currently not configured to run in H/A mode. Exiting journal thread")
                return
            ha_object.set_insync(False)
            insync_state = {'monitor': {'status': {'insync': {'state': 'HA controller not in sync', 'status': '501'}}}}
            Monitor().update_itemstatus(item='ha', name='insync', request_data=insync_state)
            # ---------------------------- without knowing which controller we are, no entry is ours.
            # an address can come up after the daemon has started, so we keep looking for it
            waited=0
            while not ha_object.get_me():
                if waited % 60 == 0:
                    addresses=', '.join(ip for _, _, ip in Helper().local_addresses()) or 'none'
                    self.logger.error(f"None of my addresses ({addresses}) belongs to a controller: "
                                      f"the journal does not run until one does")
                if event.is_set():
                    return
                sleep(5)
                waited+=5
                ha_object=HA()
            me=ha_object.get_me()
            shadow=ha_object.get_shadow()
            if shadow:
                self.logger.info(f"I am {me} and i am a shadow controller")
            else:
                self.logger.info(f"I am {me}")
            if waited:
                self.logger.warning(f"Controller name resolution finished after waiting {waited} seconds for my address")
            journal_object=Journal(me)
            tables_object=Tables()
            # ---------------------------- we keep asking the journal from others until successful
            while syncpull_status is False:
                try:
                    if sync_counter<1:
                        syncpull_status=journal_object.pullfrom_controllers()
                        sync_counter=2
                    sync_counter-=1
                except Exception as exp:
                    exc_type, exc_obj, exc_tb = sys.exc_info()
                    self.logger.error(f"journal_mother thread encountered problem in initial sync: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
                if event.is_set():
                    return
                sleep(5)
            # ---------------------------- good. now we can proceed with the main loop
            sync_counter=0
            ha_object.set_overrule(False)
            while True:
                try:
                    # --------------------------- am i a master or not?
                    master=ha_object.get_role()
                    # --------------------------- first we sync with the others. we push what's still in the journal
                    if sync_counter<1:
                        journal_object.pushto_controllers()
                        sync_counter=7
                    else:
                        journal_object.pushto_controllers(forward=True)
                    sync_counter-=1
                    # --------------------------- then we process what we have received
                    handled=journal_object.handle_requests()
                    if handled is True:
                        if ping_status and check_status:
                            ha_object.set_insync(True)
                        sum_counter=18
                    elif startup_controller is True:
                        startup_controller=False
                        ha_object.set_insync(True)
                    # --------------------------- we ping the others. if someone is down, we become paranoid
                    if ping_counter<1:
                        ping_status=ha_object.ping_controllers()
                        if master is False: # i am not a master
                            status = ping_status and check_status
                            ha_object.set_insync(status)
                        ping_counter=3
                    ping_counter-=1
                    # --------------------------- we check if we have received pings. if things are weird we use fallback mechanisms
                    if ping_check<1:
                        check_status = ha_object.verify_pings()
                        if master is False: # i am not a master
                            status = ping_status and check_status
                            ha_object.set_insync(status)
                        if check_status is False:
                            if ping_status is True:
                                self.logger.warning("Reverting to pulling journal updates on interval as an emergency measure...")
                                syncpull_status=journal_object.pullfrom_controllers()
                            ping_check=21
                        else:
                            ping_check=3
                    ping_check-=1
                    # --------------------------- if we're the master but for some unknown reason we've been out of sync for too long...
                    if insync_check<1:
                        if master is True:
                            if ha_object.get_insync() is True:
                                oosync_counter=0
                            else:
                                oosync_counter+=1
                            if oosync_counter>2:
                                oosync_counter=0
                                self.logger.warning(f"I am a master but somehow got stuck being out of sync? This should not happen....")
                                ha_object.set_insync(True)
                        else:
                            oosync_counter=0
                        insync_check=120
                    insync_check-=1
                    # --------------------------- then on top of that, we verify checksums. if mismatch, we import from the master
                    if hardsync_enabled:
                        if sum_counter<1:
                            if master is False: # i am not a master
                                mismatch_tables=tables_object.verify_tablehashes_controllers()
                                if mismatch_tables:
                                    for mismatch in mismatch_tables:
                                        status, data=tables_object.fetch_table(mismatch['table'],mismatch['host'])
                                        if status:
                                            tables_object.import_table(table=mismatch['table'],data=data,emptyok=True)
                                    Queue().add_task_to_queue(task='restart', param='dhcp', subsystem='housekeeper', request_id='__table_fix__')
                                    Queue().add_task_to_queue(task='restart', param='dhcp6', subsystem='housekeeper', request_id='__table_fix__')
                                    Queue().add_task_to_queue(task='reload', param='dns', subsystem='housekeeper', request_id='__table_fix__')
                            sum_counter=720
                        sum_counter-=1
                    # --------------------------- end of magic, only some monitoring stuff below
                    ha_state = {}
                    if monitor_insync_check<1:
                        insync_status = ha_object.get_insync()
                        if prev_insync_status is None or prev_insync_status != insync_status:
                            if insync_status:
                                ha_state['insync'] = {'state': 'HA controller in sync', 'status': '200'}
                            else:
                                ha_state['insync'] = {'state': 'HA controller out of sync', 'status': '501'}
                        prev_insync_status = insync_status
                        monitor_insync_check=4
                    monitor_insync_check-=1

                    if prev_ping_status is None or prev_ping_status != ping_status:
                        if ping_status:
                            ha_state['ping'] = {'state': 'HA controller pings ok', 'status': '200'}
                        else:
                            ha_state['ping'] = {'state': 'HA controller cannot ping all controllers', 'status': '501'}
                    prev_ping_status = ping_status

                    if prev_check_status is None or prev_check_status != check_status:
                        if ping_status and not check_status:
                            ha_state['ping'] = {'state': 'HA controller not receiving pings', 'status': '501'}
                    prev_check_status = check_status

                    for ha_component in ['ping','insync']:
                        if ha_component in ha_state:
                            state = {'monitor': {'status': {ha_component: ha_state[ha_component] }}}
                            Monitor().update_itemstatus(item='ha', name=ha_component, request_data=state)
                    mother_status = True

                except Exception as exp:
                    exc_type, exc_obj, exc_tb = sys.exc_info()
                    self.logger.error(f"journal_mother thread encountered problem in main loop: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
                    exp = str(exp).replace("'",'').replace("'",'')
                    mother_status = False
                    mother_state = {'monitor': {'status': {'journal': {'state': f"journal_mother execution problems detected: {exp}", 'status': '500'} }}}

                if prev_mother_status is None or prev_mother_status != mother_status:
                    if mother_status:
                        mother_state = {'monitor': {'status': {'journal': {'state': 'journal_mother ok', 'status': '200'} }}}
                    Monitor().update_itemstatus(item='mother', name='journal', request_data=mother_state)
                prev_mother_status = mother_status
                if event.is_set():
                    return
                sleep(5)
        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"journal_mother thread encountered problem: {exp}, {exc_type}, in {exc_tb.tb_lineno}")

