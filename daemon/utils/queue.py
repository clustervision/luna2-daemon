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
This Is a class to assist in Status related items. e.g. the cleanup thread lives here.

"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import re
from time import sleep
from utils.log import Log
from utils.database import Database
from utils.helper import Helper

class Queue(object):

    def __init__(self):
        self.logger = Log.get_logger()

    # legacy. currently only here for a journal call from housekeeper. tbd. -Antoine
    def add_task_to_queue_legacy(self,task,subsystem=None,request_id=None,force=None,when=None):
        task, param=task.split(':',1)
        return self.add_task_to_queue(task=task, param=param, subsystem=subsystem, request_id=request_id, force=force, when=when)

    def add_task_to_queue(self,task,param=None,subsystem=None,noeof=False,request_id=None,force=None,replace=None,when=None):
        noeof=Helper().bool_to_string(noeof)
        if subsystem is None:
            subsystem="anonymous"
        if request_id is None:
            request_id="n/a"

        if force and replace:
            self.logger.warning(f"force and replace are mutually exclusive. ignoring replace")

        if not force:
            # pending. these datatime calls might not be mysql compliant.
            where=f"subsystem='{subsystem}' AND task='{task}' AND param='{param}' AND created>datetime('now','-15 minute') ORDER BY id ASC LIMIT 1"
            check = Database().get_record(table='queue', where=where)
            if check:
                if replace:
                    self.remove_task_from_queue(check[0]['id'])
                else:
                    # we already have the same task in the queue
                    self.logger.info(f"We already have similar job in the queue {check[0]['task']} {check[0]['param']} ({check[0]['id']}) and i will return the matching request_id: {check[0]['request_id']}")
                    return check[0]['id'],check[0]['request_id']

#        current_datetime=datetime.now().replace(microsecond=0)
        current_datetime="NOW"

        if when:
            result = re.search(r"^([0-9]+)(h|m|s)?$", when)
            delay = result.group(1)
            denom = result.group(2)
            if not denom:
                denom='s'
            if delay and denom:
                match denom:
                    case 'h':
#                        current_datetime=datetime.now().replace(microsecond=0) + timedelta(hours=delay)
                        current_datetime=f"NOW +{delay} hour"
                    case 'm':
#                        current_datetime=datetime.now().replace(microsecond=0) + timedelta(minutes=delay)
                        current_datetime=f"NOW +{delay} minute"
                    case 's':
#                        current_datetime=datetime.now().replace(microsecond=0) + timedelta(seconds=delay)
                        current_datetime=f"NOW +{delay} second"
                self.logger.info(f"Scheduling task {task} into the future: {current_datetime}")

        row=[{"column": "created", "value": str(current_datetime)},
             {"column": "username_initiator", "value": "luna"},
             {"column": "task", "value": f"{task}"},
             {"column": "param", "value": f"{param}"},
             {"column": "noeof", "value": f"{noeof}"},
             {"column": "subsystem", "value": f"{subsystem}"},
             {"column": "request_id", "value": f"{request_id}"},
             {"column": "status", "value": "queued"}]
        id=Database().insert('queue', row)
        # the id is supposed to be kept bij de caller so it can update the status, either directly or after other pending stuff is done
        return id,'added'

    def log_tasks_in_queue(self, subsystem=None):
        where = None
        if subsystem:
            where = f"subsystem='{subsystem}'"
        tasks = Database().get_record(table='queue', where=where, orderby='created')

        if not tasks:
            scope = f" for subsystem '{subsystem}'" if subsystem else ""
            self.logger.info(f"Queue is empty{scope}")
            return False

        scope = f" for subsystem '{subsystem}'" if subsystem else ""
        self.logger.info(f"Queue contents{scope} ({len(tasks)} task(s)):")
        self.logger.info(" ID   | Created             | Subsystem        | Status       | PID      | Request ID                    | Task")
        self.logger.info(" -----+---------------------+------------------+--------------+----------+-------------------------------+------------------------------")

        for task in tasks:
            task_name = task['task']
            if task.get('param'):
                task_name += f": {task['param']}"
            if Helper().make_bool(task.get('noeof')):
                task_name += " [subtask]"

            self.logger.info(
                " "
                f"{str(task['id']):>4} | "
                f"{str(task['created']):<19} | "
                f"{str(task['subsystem']):<16} | "
                f"{str(task['status']):<12} | "
                f"{str(task.get('owner_pid') or ''):<8} | "
                f"{str(task['request_id']):<29} | "
                f"{task_name}"
            )
        return True

    def update_task_status_in_queue(self,taskid,status):
        row = [{"column": "status", "value": f"{status}"}]
        where = [{"column": "id", "value": f"{taskid}"}]
        status = Database().update('queue', row, where)

    def claim_task(self,taskid,owner_pid=None,owner_started=None):
        # Compare-and-set take: flip 'queued' -> 'in progress' only while it is still queued, and
        # stamp the owning worker. Returns True for the single caller that changed the row - two
        # mothers selecting the same id cannot both proceed. Database().update() returns True only
        # when rowcount>=1, and sqlite (WAL + busy_timeout) serialises the writers, so this is a
        # genuine atomic claim rather than the old SELECT-then-unconditional-UPDATE.
        row = [{"column": "status", "value": "in progress"}]
        if owner_pid is not None:
            row.append({"column": "owner_pid", "value": f"{owner_pid}"})
            row.append({"column": "owner_started", "value": f"{owner_started}"})
        where = [{"column": "id", "value": f"{taskid}"}, {"column": "status", "value": "queued"}]
        return Database().update('queue', row, where)

    def remove_task_from_queue(self,taskid):
        Database().delete_row('queue', [{"column": "id", "value": taskid}])

    def remove_task_from_queue_by_request_id(self,request_id):
        Database().delete_row('queue', [{"column": "request_id", "value": request_id}])

    def remove_task_from_queue_by_subsystem(self,subsystem):
        Database().delete_row('queue', [{"column": "subsystem", "value": subsystem}])

    def get_expired_tasks(self,subsystem):
        where=f"subsystem='{subsystem}' AND created<=datetime('now','-60 minute')"
        rows = Database().get_record(table='queue', where=where)
        tasks = []
        if rows:
            for row in rows:
                tasks.append(row['id'])
        return tasks

    def next_task_in_queue(self,subsystem,status=None,request_id=None,owner_pid=None,window='-60 minute'):
        # The window drops tasks older than an hour, which suits the short-lived
        # subsystems it was written for. A drain that can legitimately take longer
        # than that per batch - a BIOS push reboots each node, a delivery waits on
        # nodes - passes window=None, or the tail of its queue is never served.
        where=None
        status_query, request_id_query = "", ""
        if status:
            status_query=f"status='{status}' AND"
        if request_id:
            request_id_query=f"request_id='{request_id}' AND"
        # owner_pid is opt-in. Without it this is the plain lowest-id task, as every existing caller
        # expects. With it, we fetch the ordered candidates and return the first whose chain is NOT
        # already owned by another live worker - which is what stops the main mother (request_id=None)
        # co-processing a chain a per-request mother is on. The atomic claim can't do this: the two
        # mothers take different task ids of one chain, so only a chain-level check catches it.
        limit = "" if owner_pid is not None else " LIMIT 1"
        window_query = f"created>datetime('now','{window}') AND" if window else ""
        where=f"subsystem='{subsystem}' AND {status_query} {request_id_query} {window_query} created<=datetime('now') ORDER BY id ASC{limit}"
        task = Database().get_record(table='queue', where=where)
        if not task:
            return False
        if owner_pid is None:
            return task[0]['id']
        for row in task:
            if self.chain_live_owner(row['request_id'], owner_pid):
                continue
            return row['id']
        return False

    def next_parallel_task_in_queue(self,subsystem,subitem,status=None,request_id=None):
        # A wee bit ugly since we now let queue have some knowledge of a task, but it improves the user experience - Antoine
        where=None
        status_query, request_id_query = "", ""
        if status:
            status_query=f"status='{status}' AND"
        if request_id:
            request_id_query=f"request_id='{request_id}' AND"
        where=f"subsystem='{subsystem}' AND {status_query} {request_id_query} param LIKE '{subitem}%' AND created>datetime('now','-60 minute') AND created<=datetime('now') ORDER BY id ASC LIMIT 1"
        task = Database().get_record(table='queue', where=where)
        if task:
            return task[0]['id']
        return False

    def chain_live_owner(self,request_id,my_pid=None):
        # The pid of another live worker that owns this request's chain, or None. Ownership is the
        # owner_pid stamped on an 'in progress' task of the request; a pid no longer alive (or a
        # reused pid, caught by the start-time check in pid_alive) does not count. Lets a second
        # mother step around a chain already being worked, and lets the reaper tell live from dead.
        rows = Database().get_record(table='queue', where=f"request_id='{request_id}' AND status='in progress' AND owner_pid IS NOT NULL AND owner_pid != ''")
        if not rows:
            return None
        for row in rows:
            pid = row['owner_pid']
            started = row.get('owner_started')
            if pid and (my_pid is None or int(pid) != int(my_pid)) and Helper().pid_alive(pid, started):
                return int(pid)
        return None

    def subsystem_requests(self,subsystem):
        # One row per distinct request_id that has NON-PARKED work (queued / in progress) for a
        # subsystem: whether it has an 'in progress' task, and the age of its oldest such task. Feeds
        # the reaper. Parked tasks are excluded deliberately: a parked sync_osimage_with_master is
        # deferred post-pack work (the HA image sync), not a stuck chain, so a completed pack whose
        # only leftover is a parked task must NOT be treated as an orphan and cleaned up - it waits
        # for the parked loop / startup drain, as before. A failed chain still carries non-parked
        # tasks, so it is still caught here, and removing it by request_id then takes its parked task
        # with it, which is correct: a failed pack must not sync. sqlite-only (strftime); rest pending.
        rows = Database().get_record_query(
            "SELECT request_id, "
            "MAX(CASE WHEN status='in progress' THEN 1 ELSE 0 END) AS in_progress, "
            "CAST(strftime('%s','now') AS INTEGER) - CAST(strftime('%s', MIN(created)) AS INTEGER) AS age_seconds "
            f"FROM queue WHERE subsystem='{subsystem}' AND status != 'parked' GROUP BY request_id")
        return rows or []

    def get_task_details(self,taskid):
        task = Database().get_record(table='queue', where=f"id='{taskid}'")
        if task:
            task[0]['noeof']=Helper().make_bool(task[0]['noeof'])
            return task[0]
        return False

    def tasks_in_queue(self,subsystem=None,task=None,subitem=None,exactmatch=True,details=False,request_id=None):
        where=""
        task_query, subitem_query, subsystem_query, request_query = "", "", "", ""
        if task:
            task_query=f"AND task='{task}'"
        if subitem:
            if exactmatch:
                subitem_query=f"AND param='{subitem}'"
            else:
                subitem_query=f"AND param LIKE '{subitem}%'"
        if subsystem:
            subsystem_query=f"AND subsystem='{subsystem}'"
        if request_id:
            request_query=f"AND request_id='{request_id}'"
        if task_query or subitem_query or subsystem_query or request_query:
            where=f"1=1 {subsystem_query} {task_query} {subitem_query} {request_query} ORDER BY id ASC LIMIT 1"
        tasks = Database().get_record(table='queue', where=where)
        if tasks:
            # details answers the oldest matching row, whatever its status, so a caller can follow work it did not start
            return tasks[0] if details else True
        return False

    def change_subsystem(self,taskid,subsystem):
        row = [{"column": "subsystem", "value": f"{subsystem}"}]
        where = [{"column": "id", "value": f"{taskid}"}]
        status = Database().update('queue', row, where)

    def queue_has_pending_work(self):
        subsystems = [
            'service',
            'group_interface',
            'node_control',
        ]
        for subsystem in subsystems:
            if self.tasks_in_queue(subsystem=subsystem):
                self.logger.info(f" ... subsystem {subsystem} busy")
                return True
        return False

    def wait_for_queue_drain(self, max_wait=1800, interval=15):
        waited = 0
        while waited < max_wait:
            if not self.queue_has_pending_work():
                self.logger.info("Luna queue is now drained")
                return True
            self.logger.info("Waiting for Luna queue being drained...")
            sleep(interval)
            waited += interval
        self.logger.warning("Time out waiting for Luna queue to drain")
        return False

