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
This Is the osimage Class, which takes care of images

"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import re
import os
import sys
import json
import signal
import shlex
import shutil
import subprocess
import threading
from time import sleep
import concurrent.futures
from base64 import b64decode, b64encode
from utils.log import Log
from utils.database import Database
from common.constant import CONSTANT
from utils.helper import Helper
from utils.kernels import kernel_state_warning
from utils.hashes import Hashes
from utils.status import Status
from utils.queue import Queue
from utils.request import Request
from utils.model import Model

# where a grab writes its rsync output, one file per image and request
GRAB_OUTPUT = '/tmp/osgrab-{osimage}-{request_id}.out'


class OsImage(object):
    """Class for operating with osimages records"""

    def __init__(self):
        """
        room for comments/help
        """

        self.logger = Log.get_logger()
        plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]
        self.osimage_plugins = Helper().plugin_finder(f'{plugins_path}/osimage')
        self.boot_plugins = Helper().plugin_finder(f'{plugins_path}/boot')
        self._stop_requested = False
        self.table = 'osimage'
        self.table_cap = 'OS Image'

    def _signal_stop(self, signum, frame):
        self.logger.warning(f"osimage_mother received signal {signum}, requesting graceful stop")
        self._stop_requested = True

    @staticmethod
    def _mount_targets_below(image_path: str) -> list[str]:
        """Return every mount target at or below image_path, deepest first."""
        result = subprocess.run(['/usr/bin/findmnt', '--list', '--json', '--output', 'TARGET'],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or 'findmnt failed')

        image_path = os.path.realpath(image_path)
        prefix = image_path.rstrip('/') + '/'
        targets = [entry['target'] for entry in json.loads(result.stdout)['filesystems']
                   if entry['target'] == image_path or entry['target'].startswith(prefix)]
        return sorted(targets, key=lambda target: (target.count('/'), len(target)), reverse=True)

    def cleanup_image_mounts(self, osimage):
        """Lazy-unmount every host mount below an image after its worker needed SIGKILL."""
        image = Database().get_record(table='osimage', where=f"name='{osimage}'")
        if not image:
            return False, f"osimage {osimage} no longer exists; cannot determine its path"

        image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
        image_path = image[0].get('path')
        if not image_path:
            filesystem_plugin = 'default'
            if CONSTANT['PLUGINS'].get('IMAGE_FILESYSTEM'):
                filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
            plugin = Helper().plugin_load(self.osimage_plugins, 'osimage/filesystem', filesystem_plugin)
            status, image_path = plugin().getpath(image_directory=image_directory,
                                                   osimage=image[0]['name'], tag=None)
            if status is not True:
                return False, f"cannot determine path for osimage {osimage}"

        image_path = str(image_path)
        if not os.path.isabs(image_path):
            if not image_directory or image_directory == '/':
                return False, f"unsafe relative path for osimage {osimage}: {image_path}"
            image_path = os.path.join(image_directory, image_path)
        return self.cleanup_mounts_below(image_path)

    def cleanup_mounts_below(self, image_path):
        """Lazy-unmount every host mount at or below a path, deepest first, until none is left."""
        image_path = os.path.realpath(str(image_path))
        if image_path == '/':
            return False, f"refusing to clean mounts below unsafe osimage path {image_path}"

        # Stacked mounts can reveal another mount at the same target. Re-read the mount
        # table until a pass makes no progress, rather than assuming one umount is enough.
        targets = self._mount_targets_below(image_path)
        while targets:
            failed = []
            for target in targets:
                result = subprocess.run(['/usr/bin/umount', '--lazy', '--', target],
                                        capture_output=True, text=True, check=False)
                if result.returncode:
                    failed.append(target)
                    self.logger.error(f"mount cleanup could not unmount {target}: "
                                      f"{result.stderr.strip() or result.stdout.strip()}")
                else:
                    self.logger.warning(f"mount cleanup lazy-unmounted {target}")
            remaining = self._mount_targets_below(image_path)
            if remaining and (failed or remaining == targets):
                return False, f"mounts remain below {image_path}: {', '.join(remaining)}"
            targets = remaining

        return True, f"no mounts remain below {image_path}"

    def remove_image_path(self, image_path):
        """Delete an image tree once nothing is mounted below it. A leftover bind of the
        host's dev, proc or sys would otherwise be deleted straight through."""
        status, message = self.cleanup_mounts_below(image_path)
        if status is not True:
            return False, f"not removing {image_path}: {message}"
        try:
            shutil.rmtree(image_path)
        except Exception as exp:
            return False, f"while deleting {image_path} i encountered: {exp}"
        return True, f"removed {image_path}"

    # ---------------------------------------------------------------------------

    def grab_osimage(self,taskid,request_id):

        self.logger.info("grab_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action = details['task']
            noeof = details['noeof']
            node,osimage,nodry,*_=details['param'].split(':')+[None]+[None]
            runtype='DRY RUN'
            if not nodry:
                nodry=False
            nodry = Helper().make_bool(nodry)
            if nodry:
                runtype='REAL/NODRY RUN'

            if action == "grab_osimage":
                image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                if not image:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error grabbing osimage {osimage}: Image {osimage} does not exist?", status=404)
                    return False

                dbnode = Database().get_record_join(['node.name as nodename', 'group.name as groupname'], ['group.id=node.groupid'], [f"node.name='{node}'"])
                if not dbnode:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error grabbing osimage {osimage}: Node {node} does not exist?",
                                         status=404)
                    return False

                if not image[0]['path']:
                    filesystem_plugin = 'default'
                    if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                        filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                    os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                    ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                    if ret is True:
                        image[0]['path'] = data
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error grabbing osimage {osimage}: Image path not defined",
                                             status=500)
                        return False

                image_path = str(image[0]['path'])
                if image_path[0] != '/': # means that we don't have an absolute path. good, let's prepend what's in luna.ini
                    if len(image_directory) > 1:
                        image_path = f"{image_directory}/{image[0]['path']}"
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error grabbing osimage {osimage}: image path {image_path} is not an absolute path while IMAGE_DIRECTORY setting in FILES is not defined",
                                             status=500)
                        return False

                if image_path == "/" or image_path == "." or image_path == "..":
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error grabbing osimage {osimage}: image path {image_path} is invalid or dangerous",
                                         status=500)
                    return False

                if not os.path.exists(image_path):
                    os.mkdir(image_path, 0o755)

                distribution = str(image[0]['distribution'] or 'redhat')
                distribution=distribution.lower()

                # loading the plugin depending on OS
                os_grab_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/osgrab',[dbnode[0]['nodename'],distribution,osimage,dbnode[0]['groupname']])

                #------------------------------------------------------
                grab_fs=[]
                grab_ex=[]
                regex=re.compile(r"^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{2}==)?$")
                if image[0]['grab_filesystems']:
                    if regex.match(image[0]['grab_filesystems']):
                        data = b64decode(image[0]['grab_filesystems'])
                        try:
                            image[0]['grab_filesystems'] = data.decode("ascii")
                        except:
                            # apparently we were not base64! it can happen when a string seems like base64 but is not.
                            # is it safe to assume we can then just pass what's in the DB?
                            pass
                    for char in [' ',',,','\r\n','\n']:
                        image[0]['grab_filesystems']=image[0]['grab_filesystems'].replace(char,',')
                    grab_fs=image[0]['grab_filesystems'].split(",")
                if image[0]['grab_exclude']:
                    if regex.match(image[0]['grab_exclude']):
                        data = b64decode(image[0]['grab_exclude'])
                        try:
                            image[0]['grab_exclude'] = data.decode("ascii")
                        except:
                            # apparently we were not base64! it can happen when a string seems like base64 but is not.
                            # is it safe to assume we can then just pass what's in the DB?
                            pass
                    for char in [' ',',,','\r\n','\n']:
                        image[0]['grab_exclude']=image[0]['grab_exclude'].replace(char,',')
                    grab_ex=image[0]['grab_exclude'].split(",")
                self.pending_cleanup(image_path,request_id)
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"grabbing osimage {osimage} [{runtype}]")
                grab_plugin=os_grab_plugin()
                grab_plugin.output=GRAB_OUTPUT.format(osimage=osimage, request_id=request_id)
                response=grab_plugin.grab(
                                            osimage=osimage,
                                            image_path=image_path,
                                            node=dbnode[0]['nodename'],
                                            grab_filesystems=grab_fs,
                                            grab_exclude=grab_ex,
                                            nodry=nodry)
                ret=response[0]
                mesg=response[1]
                kernel_version=None
                if len(response)>2:
                    kernel_version=response[2]
                sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                if ret is True:
                    self.logger.info(f'OS image {osimage} grabbing successfully.')
                    if kernel_version:
                        row = [{"column": "kernelversion", "value": kernel_version}]
                        where = [{"column": "id", "value": f"{image[0]['id']}"}]
                        status = Database().update('osimage', row, where)
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"finished grabbing osimage {osimage}: {mesg}", status=200)
                    result=True
                else:
                    self.logger.info(f'OS image {osimage} grab error: {mesg}.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error grabbing osimage {osimage}: {mesg}", status=500)
                
                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                self.logger.info(f"{details['task']} is not for us.")
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"grab_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Grabbing failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"grab_osimage has problems during exception handling: {nexp}")
            return False
            

    # ---------------------------------------------------------------------------

    def pack_osimage(self,taskid,request_id):

        self.logger.info("pack_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            osimage=details['param']

            if action == "pack_osimage":
                image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                if not image:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error assembling osimage {osimage}: Image {osimage} does not exist?",
                                         status=404)
                    return False

                if not image[0]['path']:
                    filesystem_plugin = 'default'
                    if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                        filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                    os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                    ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                    if ret is True:
                        image[0]['path'] = data
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error assembling osimage {osimage}: Image path not defined",
                                             status=500)
                        return False
                if ('kernelversion' not in image[0]) or (image[0]['kernelversion'] is None):
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error assembling kernel and/or ramdisk for osimage {osimage}: Kernel version not defined",
                                         status=500)
                    return False

                image_path = str(image[0]['path'])
                if image_path[0] != '/': # means that we don't have an absolute path. good, let's prepend what's in luna.ini
                    if len(image_directory) > 1:
                        image_path = f"{image_directory}/{image[0]['path']}"
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error assembling osimage {osimage}: image path {image_path} is not an absolute path while IMAGE_DIRECTORY setting in FILES is not defined",
                                             status=500)
                        return False

                files_path = CONSTANT['FILES']['IMAGE_FILES']
       
                kernel_version = str(image[0]['kernelversion'])
                distribution = 'redhat'
                if image[0]['distribution']:
                    distribution = str(image[0]['distribution'])
                distribution=distribution.lower()
                osrelease = 'default'
                if image[0]['osrelease']:
                    osrelease = str(image[0]['osrelease'])

                kernel_modules = []
                if image[0]['kernelmodules']:
                    kernel_modules = image[0]['kernelmodules'].split(',')

                # loading the plugin depending on OS
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/image',distribution,osrelease)

                #------------------------------------------------------
                self.pending_cleanup(image_path,request_id)
                warning = kernel_state_warning(image_path, kernel_version)
                if warning:
                    self.logger.warning(f"osimage {osimage}: {warning}")
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"osimage {osimage}: {warning}")
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"assembling kernel and ramdisk for osimage {osimage}")
                response=os_image_plugin().pack(
                                            osimage=osimage,
                                            image_path=image_path,
                                            files_path=files_path,
                                            kernel_version=kernel_version,
                                            kernel_modules=kernel_modules)
                ret=response[0]
                mesg=response[1]
                kernel_file,ramdisk_file=None,None
                if len(response)>2:
                    kernel_file=response[2]
                if len(response)>3:
                    ramdisk_file=response[3]
                sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                if ret is True:
                    self.logger.info(f'OS image {osimage} kernel and ramdisk assembled successfully.')
                    row = [{"column": "kernelfile", "value": kernel_file},
                           {"column": "initrdfile", "value": ramdisk_file}]
                    where = [{"column": "id", "value": f"{image[0]['id']}"}]
                    status = Database().update('osimage', row, where)
                    # Same reason build_osimage records the imagefile: a controller
                    # should be able to say what it holds. These two matter more than
                    # the tarball, not less - they are what a node actually boots -
                    # and without them a puller can verify the image and not the
                    # kernel it will run.
                    for artefact in (kernel_file, ramdisk_file):
                        if artefact:
                            Hashes().record('osimage', osimage, artefact,
                                            path=f"{files_path}/{artefact}")
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"finished assembling kernel and ramdisk for osimage {osimage}",
                                         status=200)
                    result=True
                else:
                    self.logger.info(f'OS image {osimage} assemble error: {mesg}.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error assembling osimage {osimage}: {mesg}", status=500)
                
                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                self.logger.info(f"{details['task']} is not for us.")
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"pack_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Packing failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"pack_osimage has problems during exception handling: {nexp}")
            return False
            
    # ---------------------------------------------------------------------------

    def updatecerts_osimage(self,taskid,request_id):

        self.logger.info("updatecerts_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            noeof=details['noeof']
            osimage=details['param']

            source_dir = '/etc/rhsm/ca'
            image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
            image = Database().get_record(table='osimage', where=f"name='{osimage}'")
            if not image:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error updating certificates for osimage {osimage}: Image {osimage} does not exist?",
                                     status=404)
                return False

            if not image[0]['path']:
                filesystem_plugin = 'default'
                if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                    filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None)
                if ret is True:
                    image[0]['path'] = data
                else:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error updating certificates for osimage {osimage}: Image path not defined",
                                         status=500)
                    return False

            image_path = str(image[0]['path'])
            if image_path[0] != '/': # not an absolute path. prepend what's in luna.ini
                if len(image_directory) > 1:
                    image_path = f"{image_directory}/{image[0]['path']}"
                else:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error updating certificates for osimage {osimage}: image path {image_path} is not an absolute path while IMAGE_DIRECTORY setting in FILES is not defined",
                                         status=500)
                    return False

            if image_path == "/" or image_path == "." or image_path == "..":
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error updating certificates for osimage {osimage}: image path {image_path} is invalid or dangerous",
                                     status=500)
                return False

            if not os.path.isdir(image_path):
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error updating certificates for osimage {osimage}: image path {image_path} does not exist",
                                     status=500)
                return False

            if not os.path.isdir(source_dir):
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error updating certificates for osimage {osimage}: {source_dir} not found on the controller. Is this host registered (subscription-manager / Satellite)?",
                                     status=500)
                return False

            certificates = sorted([entry for entry in os.listdir(source_dir)
                                   if os.path.isfile(os.path.join(source_dir, entry))])
            if not certificates:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error updating certificates for osimage {osimage}: no certificates found in {source_dir}",
                                     status=500)
                return False

            destination_dir = f"{image_path}/etc/rhsm/ca"
            Status().add_message(request_id=request_id, username_initiator="luna",
                                 message=f"updating {len(certificates)} RHSM CA certificate(s) in osimage {osimage}")
            os.makedirs(destination_dir, mode=0o755, exist_ok=True)
            for certificate in certificates:
                shutil.copy2(os.path.join(source_dir, certificate), os.path.join(destination_dir, certificate))
                self.logger.info(f"updatecerts_osimage copied {certificate} into {destination_dir}")
            Status().add_message(request_id=request_id, username_initiator="luna",
                                 message=f"finished updating RHSM CA certificates for osimage {osimage}: {', '.join(certificates)}",
                                 status=200)
            result=True

            if not noeof:
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"updatecerts_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Certificate update failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"updatecerts_osimage has problems during exception handling: {nexp}")
            return False

    # ---------------------------------------------------------------------------

    def create_osimage(self,taskid,request_id):

        self.logger.info("create_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            osimage=details['param']

            image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
            image = Database().get_record(table='osimage', where=f"name='{osimage}'")
            if not image:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error creating osimage {osimage}: Image {osimage} does not exist?",
                                     status=404)
                return False

            distribution = str(image[0]['distribution'] or 'redhat')
            distribution=distribution.lower()
            osrelease = str(image[0]['osrelease'] or '')
            architecture = str(image[0]['architecture'] or 'x86')
            image_path = str(image[0]['path'] or '')
            if not image_path:
                filesystem_plugin = 'default'
                if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                    filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=osimage, tag=None)
                if ret is True:
                    image_path = str(data)
            if image_path and image_path[0] != '/' and len(image_directory or '') > 1:
                image_path = f"{image_directory}/{image_path}"

            os_create_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/create',[osimage,distribution,osrelease])
            Status().add_message(request_id=request_id, username_initiator="luna",
                                 message=f"creating content for osimage {osimage} ({distribution} {osrelease} {architecture})")
            returned = os_create_plugin().create(name=osimage, architecture=architecture,
                                                 distribution=distribution, osrelease=osrelease,
                                                 path=image_path, request_id=request_id)
            # A plugin written before build_state existed returns two values, and sites keep their
            # own copies of these files - so unpack tolerantly and never by index. Anything we do not
            # recognise reads as a hand-off: that leaves an image unpacked, which one pack command
            # repairs, where guessing the other way packs an image that was never built.
            status, message, *rest = returned
            build_state = rest[0] if rest else 'accepted'
            if build_state not in ('built','accepted'):
                self.logger.warning(f"create plugin for osimage {osimage} returned build_state "
                                    f"'{build_state}'; treating it as 'accepted'")
                build_state = 'accepted'
            elif not rest:
                self.logger.warning(f"create plugin for osimage {osimage} returned no build_state; "
                                    f"treating it as 'accepted'")
            if not status:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"error creating osimage {osimage}: {message}",
                                     status=500)
                return False
            Status().add_message(request_id=request_id, username_initiator="luna", message=f"{message}")

            if build_state == 'built':
                # the content is on disk already, so nothing else will ever pack it. this is the
                # chain pack_n_build_osimage runs for a manual pack, on this same request_id.
                queue_id, queue_response = Queue().add_task_to_queue(task='pack_n_build_osimage', param=osimage,
                                                                     subsystem='osimage', request_id=request_id)
                if not queue_id:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error creating osimage {osimage}: queuing the pack of the built image failed",
                                         status=500)
                    return False
                if queue_response != "added":
                    # an identical pack chain was queued within the dedup window, so it carries its
                    # own request_id and this stream will never be written to again. say where the
                    # progress is and end it here, or the operator polls for ever.
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"a similar task is already queued. its progress is listed under {queue_response}")
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"the builder has taken the build of osimage {osimage}; it packs the image when the build is done")
            result=True

            # No EOF on a success path, and no 'if not noeof' ending like the siblings have: the
            # pack chain above owns the EOF, or the builder that took the job does. Writing one here
            # would delete every line either of them still has to deliver.
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"create_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Creation failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"create_osimage has problems during exception handling: {nexp}")
            return False

    # ---------------------------------------------------------------------------

    def build_osimage(self,taskid,request_id):

        self.logger.info("build_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            osimage=details['param']

            if action == "build_osimage":
                image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                if not image:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error packing osimage {osimage}: Image {osimage} does not exist?",
                                         status=404)
                    return False

                if not image[0]['path']:
                    filesystem_plugin = 'default'
                    if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                        filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                    os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                    ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                    if ret is True:
                        image[0]['path'] = data
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error packing osimage {osimage}: Image path not defined",
                                             status=500)
                        return False

                image_path = str(image[0]['path'])
                if image_path[0] != '/': # means that we don't have an absolute path. good, let's prepend what's in luna.ini
                    if len(image_directory) > 1:
                        image_path = f"{image_directory}/{image[0]['path']}"
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error packing osimage {osimage}: image path {image_path} is not an absolute path while IMAGE_DIRECTORY setting in FILES is not defined",
                                             status=500)
                        return False

                distribution = str(image[0]['distribution'] or 'redhat')
                distribution=distribution.lower()
                osrelease = 'default'
                if image[0]['osrelease']:
                    osrelease = str(image[0]['osrelease'])

                files_path = CONSTANT['FILES']['IMAGE_FILES']
                tmp_directory = CONSTANT['FILES']['TMP_DIRECTORY']
        
                # loading the plugin depending on OS
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/image',distribution,osrelease)

                self.pending_cleanup(image_path,request_id)
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"building osimage {osimage}")
                response=os_image_plugin().build(
                                       osimage=osimage,
                                       image_path=image_path,
                                       files_path=files_path,
                                       tmp_directory=tmp_directory)
                ret=response[0]
                mesg=response[1]
                image_file=None
                if len(response)>2:
                    image_file=response[2]
                sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                if ret is True:
                    self.logger.info(f'OS image {osimage} build successfully.')
                    row = [{"column": "imagefile", "value": image_file}]
                    where = [{"column": "id", "value": f"{image[0]['id']}"}]
                    status = Database().update('osimage', row, where)
                    # Record what the artefact hashes to, here rather than in the
                    # plugin: the plugin is told to produce a file and hands back its
                    # name, and that is all it should have to know. Hashing needs the
                    # database, and a plugin reaching back into the daemon is a
                    # dependency every site that replaces it inherits.
                    # Local and never replicated: it describes this controller's file.
                    Hashes().record('osimage', osimage, image_file,
                                    path=f"{files_path}/{image_file}")
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"finished building osimage {osimage}", status=200)
                    result=True
                else:
                    self.logger.info(f'OS image {osimage} build error: {mesg}.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error building osimage {osimage}: {mesg}", status=500)
                
                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                self.logger.info(f"{details['task']} is not for us.")
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"build_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Packing failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"build_osimage has problems during exception handling: {nexp}")
            return False
            
    # ---------------------------------------------------------------------------

    def rename_osimage(self, src, dst):
        """"
        src and dst are osimage names. not full paths
        """
        try:
            srcimage = Database().get_record(table='osimage', where=f"name='{src}'")
            if srcimage:
                image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                orgsrcpath=srcimage[0]['path']
                newdstpath=image_directory+'/'+dst
                if orgsrcpath:
                    self.logger.warning(f"path {orgsrcpath} is hard set for {src} and won't be renamed")
                    return True, f"path {orgsrcpath} is hard set for {src} and won't be renamed"
                if not orgsrcpath:
                    filesystem_plugin = 'default'
                    if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                        filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                    os_move_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                    ret, data = os_move_plugin().getpath(image_directory=image_directory, osimage=srcimage[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                    if ret:
                        orgsrcpath=data
                if orgsrcpath:
                    if orgsrcpath == newdstpath:
                        return True, f"{orgsrcpath} and {newdstpath} are the same. no change needed"
                    elif not os.path.exists(orgsrcpath):
                        return False, f"{orgsrcpath} does not exist"
                    elif os.path.exists(newdstpath):
                        return False, f"{newdstpath} already exists"
                    status = shutil.move(orgsrcpath,newdstpath)
                    if not status:
                        return False, f"renaming {orgsrcpath} to {newdstpath} failed"
                    return True, "Success"
            self.logger.error(f"renaming {src} to {dst} failed due to no osimage existence or unsuccesful path detection")
            return False, f"renaming {src} to {dst} failed due to no osimage existence or unsuccesful path detection"
        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"rename_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            return False, f"renaming {src} to {dst} failed due to no osimage existence or unsuccesful path detection"

    # ---------------------------------------------------------------------------

    def copy_osimage(self,taskid,request_id):

        self.logger.info("copy_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            src,tag,dst,*_=details['param'].split(':')+[None]

            if tag and tag == "None":
                tag = None

            if action == "copy_osimage" or action == "clone_osimage":
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"copying osimage {src}->{dst}")
   
                # --- let's copy

                srcimage,dstimage,mesg=None,None,None
                if src and dst:
                    image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                    srcimage = Database().get_record(table='osimage', where=f"name='{src}'")
                    dstimage = Database().get_record(table='osimage', where=f"name='{dst}'")
                    if srcimage and dstimage:
                        distribution = str(dstimage[0]['distribution'] or 'redhat').lower()
                        osrelease = str(dstimage[0]['osrelease'] or 'default')
                        # loading the plugin depending on setting in luna.ini
                        filesystem_plugin = 'default'
                        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                        os_clone_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                        if (not srcimage[0]['path']) or srcimage[0]['tagid'] or tag:
                            tagname = tag or None
                            if (not tag) and srcimage[0]['tagid']:
                                tagname = Database().name_by_id('osimagetag', srcimage[0]['tagid'])
                            ret, data = os_clone_plugin().getpath(image_directory=image_directory, osimage=srcimage[0]['name'], tag=tagname)
                            if ret is True:
                                srcimage[0]['path'] = data
                        if not dstimage[0]['path']:
                            ret, data = os_clone_plugin().getpath(image_directory=image_directory, osimage=dstimage[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                            if ret is True:
                                dstimage[0]['path'] = data
                        if not os.path.exists(srcimage[0]['path']):
                            mesg=f"{src}:{srcimage[0]['path']} does not exist"
                        elif dstimage[0]['path'] and len(dstimage[0]['path'])>1:
                            if srcimage[0]['path'] == dstimage[0]['path']:
                                mesg=f"{src}:{srcimage[0]['path']} and {dst}:{dstimage[0]['path']} are the same"
                            else:
                                self.pending_cleanup(dstimage[0]['path'],request_id)
                                exit_code=0
                                if not os.path.exists(dstimage[0]['path']):
                                    command=f"mkdir -p {shlex.quote(dstimage[0]['path'])}"
                                    mesg,exit_code = Helper().runcommand(command,True,10)
                                if exit_code == 0:
                                    self.logger.info(f"Copy image from \"{srcimage[0]['path']}\" to \"{dstimage[0]['path']}\"")
                                    response=os_clone_plugin().clone(source=srcimage[0]['path'],destination=dstimage[0]['path'])
                                    result=response[0]
                                    mesg=response[1]
                    else:
                        result = False
                        mesg = f"Required osimages do not exist in the database"

                    sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                    if result is True:
                        self.logger.info(f'OS image copied successfully.')
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message="finished copying osimage", status=200)

                    else:
                        self.logger.info(f'Copy osimage {src}->{dst} error: {mesg}.')
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error copying osimage: {mesg}", status=500)

                else:
                    self.logger.info(f'Copy osimage src and/or dst not provided.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message="error copying osimage as 'src' and/or 'dst' not provided.",
                                         status=404)

                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                return result
            else:
                self.logger.info(f"{details['task']} is not for us.")

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"copy_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Copying failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"copy_osimage has problems during exception handling: {nexp}")
            return False 
 
    # ---------------------------------------------------------------------------

    def push_osimage(self,taskid,request_id,object='node'):

        self.logger.info("push_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            dst,osimage,nodry,*_=details['param'].split(':')+[None]
            runtype='DRY RUN'
            if not nodry:
                nodry=False
            nodry = Helper().make_bool(nodry)
            if nodry:
                runtype='REAL/NODRY RUN'

            if action == "push_osimage_to_node" or action == "push_osimage_to_group":
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"pushing osimage {osimage}->{object} {dst} [{runtype}]")
   
                # --- let's push

                image,mesg=None,None
                if osimage and dst:
                    image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                    if image:
                        distribution = str(image[0]['distribution'] or 'redhat')
                        distribution=distribution.lower()
                        grab_fs=[]
                        grab_ex=[]
                        regex=re.compile(r"^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{2}==)?$")
                        if image[0]['grab_filesystems']:
                            if regex.match(image[0]['grab_filesystems']):
                                data = b64decode(image[0]['grab_filesystems'])
                                try:
                                    image[0]['grab_filesystems'] = data.decode("ascii")
                                except:
                                    # apparently we were not base64! it can happen when a string seems like base64 but is not.
                                    # is it safe to assume we can then just pass what's in the DB?
                                    pass
                            for char in [' ',',,','\r\n','\n']:
                                image[0]['grab_filesystems']=image[0]['grab_filesystems'].replace(char,',')
                            grab_fs=image[0]['grab_filesystems'].split(",")
                        if image[0]['grab_exclude']:
                            if regex.match(image[0]['grab_exclude']):
                                data = b64decode(image[0]['grab_exclude'])
                                try:
                                    image[0]['grab_exclude'] = data.decode("ascii")
                                except:
                                    # apparently we were not base64! it can happen when a string seems like base64 but is not.
                                    # is it safe to assume we can then just pass what's in the DB?
                                    pass
                            for char in [' ',',,','\r\n','\n']:
                                image[0]['grab_exclude']=image[0]['grab_exclude'].replace(char,',')
                            grab_ex=image[0]['grab_exclude'].split(",")
                    else:
                        self.logger.info(f'Push osimage {osimage} does not exist.')
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error pushing osimage as osimage {osimage} does not exist",
                                             status=404)
                        return False

                    if not image[0]['path']:
                        image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                        filesystem_plugin = 'default'
                        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                        os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                        ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                        if ret is True:
                            image[0]['path'] = data
                        else:
                            Status().add_message(request_id=request_id, username_initiator="luna",
                                                 message=f"error pushing osimage {osimage}: Image path not defined",
                                                 status=500)
                            return False

                    if not os.path.exists(image[0]['path']):
                        mesg=f"{osimage}:{image[0]['path']} does not exist"
                    elif image[0]['path'] and len(image[0]['path'])>1:
                        if object == 'node':
                            dbnode = Database().get_record_join(['node.name as nodename', 'group.name as groupname'], ['group.id=node.groupid'], [f"node.name='{dst}'"])
                            if not dbnode:
                                Status().add_message(request_id=request_id, username_initiator="luna",
                                                     message=f"error pushing osimage {osimage}: Node {dst} does not exist?",
                                                     status=404)
                                return False
                            # loading the plugin depending on OS
                            os_push_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/ospush',[dbnode[0]['nodename'],distribution,osimage,dbnode[0]['groupname']])

                            self.logger.info(f"Push image from \"{image[0]['path']}\" to \"{dst}\"")
                            response=os_push_plugin().push(osimage=osimage,
                                                         image_path=image[0]['path'],
                                                         node=dst,
                                                         grab_filesystems=grab_fs,
                                                         grab_exclude=grab_ex,
                                                         nodry=nodry)
                            result=response[0]
                            mesg=response[1]

                        if object == 'group':
                            dbnodes = Database().get_record_join(['node.name as nodename'], ['group.id=node.groupid'], [f'`group`.name="{dst}"'])
                            if not dbnodes:
                                Status().add_message(request_id=request_id, username_initiator="luna",
                                                     message=f"error pushing osimage {osimage}: Group {dst} does not exist?",
                                                     status=404)
                                return False
                            os_push_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/operations/ospush',[distribution,osimage,dst])

                            try:
                                batch=10
                                delay=0
                                result=True  # as i report individual results in status
                                pipeline = Helper().Pipeline()
                                for dbnode in dbnodes:
                                    nodename=dbnode['nodename']
                                    pipeline.add_nodes({nodename: 'ospush'})
                                while pipeline.has_nodes():

                                    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
                                        _ = [executor.submit(self.ospush_child, pipeline, t, os_push_plugin, osimage, image[0]['path'], grab_fs, grab_ex, nodry) for t in range(1,batch)]

                                    sleep(0.1) # not needed but just in case a child does a lock right after i fetch the list.
                                    results=pipeline.get_messages()

                                    for key in list(results):
                                        self.logger.info(f"ospush_mother result: {key}: {results[key]}")
                                        ret,mesg,*_ = (results[key].split('=')+[None]+[None])
                                        if ret is True or ret == "True":
                                            Status().add_message(request_id=request_id, username_initiator="luna",
                                                                 message=f"{key}:success", status=200)
                                        else:
                                            Status().add_message(request_id=request_id, username_initiator="luna",
                                                                 message=f"{key}:Failed -> {mesg}", status=500)
                                        pipeline.del_message(key)
                                    sleep(delay)

                            except Exception as exp:
                                self.logger.error(f"ospush_mother has problems: {exp}")


                    sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                    if result is True:
                        self.logger.info(f'OS image pushed successfully.')
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"finished pushing osimage: {mesg}", status=200)

                    else:
                        self.logger.info(f'Push osimage {osimage}->{dst} error: {mesg}.')
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error pushing osimage: {mesg}", status=500)

                else:
                    self.logger.info(f'Push osimage src and/or dst not provided.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message="error pushing osimage as 'osimage' and/or 'destination' not provided", status=404)

                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                return result
            else:
                self.logger.info(f"{details['task']} is not for us.")

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"push_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Pushing failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"push_osimage has problems during exception handling: {nexp}")
            return False 
 
    # ---------------------------------------------------------------------------

    def provision_osimage(self,taskid,request_id):

        self.logger.info("provision_osimage called")
        try:

            result,mesg=False,None
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            osimage=details['param']

            if action == "provision_osimage":
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"creating provisioning for osimage {osimage}")
   
                image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                if not image:
                    result=False
                    mesg=f"Image {osimage} does not exist?"
                    
                else:
                    cluster_provision_methods=[]
                    cluster = Database().get_record(table='cluster')
                    if cluster:
                        cluster_provision_methods.append(cluster[0]['provision_method'])
                        cluster_provision_methods.append(cluster[0]['provision_fallback'])
                    else:
                        cluster_provision_methods.append('http')

                    image_id=image[0]['id']
                    if (not 'imagefile' in image[0]) or (not image[0]['imagefile']):
                        mesg=f"Imagefile for {osimage} does not exist?"
                        return False
           
                    server_ipaddress,server_port,server_protocol=None,None,None
                    controller = Database().get_record_join(['controller.*','ipaddress.ipaddress'], ['ipaddress.tablerefid=controller.id'],['tableref="controller"','controller.beacon=1'])
                    if controller:
                        server_ipaddress = controller[0]['ipaddress']
                        server_port     = controller[0]['serverport']
                        server_protocol = CONSTANT['API']['PROTOCOL']
         
                    files_path = CONSTANT['FILES']['IMAGE_FILES']

                    for method in cluster_provision_methods:
                        provision_plugin=Helper().plugin_load(self.boot_plugins,'boot/provision',method)
                        ret,mesg=provision_plugin().create(image_file=image[0]['imagefile'],
                                                          files_path=files_path,
                                                          server_ipaddress=server_ipaddress,
                                                          server_port=server_port,
                                                          server_protocol=server_protocol)

                        sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                        if ret:
                            Status().add_message(request_id=request_id, username_initiator="luna",
                                                 message=f"created {method} provisioning for osimage {osimage}",
                                                 status=200)
                            self.logger.info(f'created {method} provisioning for osimage {osimage}')
                            mesg=f"Success for {image[0]['imagefile']}"
                        else:
                            Status().add_message(request_id=request_id, username_initiator="luna",
                                                 message=f"failed creating {method} provisioning for osimage {osimage}",
                                                 status=500)
                            self.logger.info(f'failed creating {method} provisioning for osimage {osimage}')
 
                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                self.logger.info(f"{details['task']} is not for us.")
            return True

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"provision_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Create provision failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"provision_osimage has problems during exception handling: {nexp}")
            return False

    # -------------------------------------------------------------------

    def unpack_osimage(self,taskid,request_id):

        self.logger.info("unpack_osimage called")
        try:

            result=False
            details=Queue().get_task_details(taskid)
            request_id=details['request_id']
            action=details['task']
            noeof=details['noeof']
            osimage=details['param']

            if action == "unpack_osimage":
                image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
                image = Database().get_record(table='osimage', where=f"name='{osimage}'")
                if not image:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error unpacking osimage {osimage}: Image {osimage} does not exist?",
                                         status=404)
                    return False

                filesystem_plugin = 'default'
                if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
                    filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
                if not image[0]['path']:
                    os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)
                    ret, data = os_image_plugin().getpath(image_directory=image_directory, osimage=image[0]['name'], tag=None) # we feed no tag as tagged/versioned FS is normally R/O
                    if ret is True:
                        image[0]['path'] = data
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error unpacking osimage {osimage}: Image path not defined",
                                             status=500)
                        self.logger.error(f"cannot unpack image. image path for {osimage} not defined")
                        return False

                # should be an error but since this is older code, i leave it as a warning for now. -Antoine
                if not image[0]['path']:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"warning unpacking osimage {osimage}: Image path may not be defined",
                                         status=500)
                    self.logger.warning(f"image path for {osimage} not defined")

                image_path = str(image[0]['path'])
                if image_path[0] != '/': # means that we don't have an absolute path. good, let's prepend what's in luna.ini
                    if len(image_directory) > 1:
                        image_path = f"{image_directory}/{image[0]['path']}"
                    else:
                        Status().add_message(request_id=request_id, username_initiator="luna",
                                             message=f"error unpacking osimage {osimage}: image path {image_path} is not an absolute path while IMAGE_DIRECTORY setting in FILES is not defined",
                                             status=500)
                        return False

                files_path = CONSTANT['FILES']['IMAGE_FILES']
                tmp_directory = CONSTANT['FILES']['TMP_DIRECTORY']
                image_file = str(image[0]['imagefile'])

                # loading the plugin depending on OS
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/filesystem',filesystem_plugin)

                #------------------------------------------------------
                # not here as it's called from housekeeper as well causing deadlocks
                #self.pending_cleanup(image_path,request_id)
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"unpacking osimage {osimage}")
                response=os_image_plugin().extract(
                                            image_path=image_path,
                                            files_path=files_path,
                                            image_file=image_file,
                                            tmp_directory=tmp_directory)
                ret=response[0]
                mesg=response[1]
                sleep(1) # needed to prevent immediate concurrent access to the database. Pooling,WAL,WIF,WAF,etc won't fix this. Only sleep
                if ret is True:
                    self.logger.info(f'OS image {osimage} unpacked successfully.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"finished unpacking osimage {osimage}", status=200)
                    result=True
                else:
                    self.logger.info(f'OS image {osimage} unpack error: {mesg}.')
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"error unpacking osimage {osimage}: {mesg}", status=500)
                
                if not noeof:
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            else:
                self.logger.info(f"{details['task']} is not for us.")
            return result

        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"unpack_osimage has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            try:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                     message=f"Unpacking failed: {exp}", status=501)
                Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            except Exception as nexp:
                self.logger.error(f"unpack_osimage has problems during exception handling: {nexp}")
            return False

    # -------------------------------------------------------------------
  
    def artefacts_missing_locally(self):
        """
        Artefacts this controller's own configuration references but does not hold.

        Controller comparison hashes database rows, not files, so a controller
        whose osimage row names an artefact that is not on its disk looks
        perfectly in sync. Nothing else looks at the files, and the sync that
        failed is not retried until something packs again - so without this a
        controller sits silently one image short until it is promoted or a node
        tries to boot from it.

        Deliberately conservative about the directory itself: if IMAGE_FILES is
        not there - unmounted, misconfigured - then every artefact looks missing
        and acting on that would queue a re-sync of everything at once. That is a
        storm, not a repair. Say so loudly and do nothing.
        """
        location=CONSTANT["FILES"]["IMAGE_FILES"]
        missing={}
        try:
            if not os.path.isdir(location):
                self.logger.error(f"{location} is not a directory. cannot tell which artefacts are missing")
                return missing
            for image in Database().get_record(table='osimage') or []:
                gone=[image[file] for file in ['kernelfile','initrdfile','imagefile']
                      if image[file] and not os.path.exists(f"{location}/{image[file]}")]
                if gone:
                    missing[image['name']]=gone
        except Exception as exp:
            self.logger.error(f"could not determine which artefacts are missing: {exp}")
        return missing


    def cleanup_file(self,file_to_remove):
        self.logger.info(f"I was called to cleanup old file: {file_to_remove}")
        inuse = Database().get_record(table='osimage', where=f"kernelfile='{file_to_remove}' or initrdfile='{file_to_remove}' or imagefile='{file_to_remove}'")
        if inuse:
            return False, f"will not remove {file_to_remove} as it is still in use by {inuse[0]['name']}"
        else:
            inusebytag = Database().get_record(table='osimagetag', where=f"kernelfile='{file_to_remove}' or initrdfile='{file_to_remove}' or imagefile='{file_to_remove}'")
            if inusebytag:
                return False, f"will not remove {file_to_remove} as it is still in use by tag {inusebytag[0]['name']}"
        files_path = CONSTANT['FILES']['IMAGE_FILES']
        os_image_plugin=Helper().plugin_load(self.osimage_plugins,'osimage/other','cleanup')
        ret,mesg=os_image_plugin().cleanup(files_path=files_path,file_to_remove=file_to_remove)
        if ret is True:
            # The hash describes this file, so it goes when the file goes. Hooked
            # here rather than in each delete path: everything that removes an
            # artefact - image delete, tag delete, a repack superseding the
            # previous one - arrives through cleanup_file, and the guards above
            # already refuse while anything still refers to it.
            Hashes().delete_hashes(file=file_to_remove)
        return ret, mesg

    # -------------------------------------------------------------------

    def cleanup_provisioning(self,image_file):
        self.logger.info(f"I was called to cleanup old provisioning: {image_file}")
        inuse = Database().get_record(table='osimage', where=f"imagefile='{image_file}'")
        if inuse:
            return False, f"will not remove {image_file} as it is still in use by {inuse[0]['name']}"
        else:
            inusebytag = Database().get_record(table='osimagetag', where=f"imagefile='{image_file}'")
            if inusebytag:
                return False, f"will not remove {image_file} as it is still in use by tag {inusebytag[0]['name']}"
        cluster_provision_methods=[]
        cluster = Database().get_record(table='cluster')
        if cluster:
            cluster_provision_methods.append(cluster[0]['provision_method'])
            cluster_provision_methods.append(cluster[0]['provision_fallback'])
        else:
            cluster_provision_methods.append('http')
        files_path = CONSTANT['FILES']['IMAGE_FILES']
        for method in cluster_provision_methods:
            provision_plugin=Helper().plugin_load(self.boot_plugins,'boot/provision',method)
            ret,mesg=provision_plugin().cleanup(files_path=files_path, image_file=image_file)
        return ret, mesg

    # ------------------------------------------------------------------- 
  
    def schedule_cleanup(self,osimage,request_id=None): 
        if not request_id:
            request_id='__internal__'
        queue_id=None
        image = Database().get_record(table='osimage', where=f"name='{osimage}'")
        if image:
            for item in ['kernelfile','initrdfile','imagefile']:
                if image[0][item]:
                    inusebytag = Database().get_record(table='osimagetag', where=f"osimageid='{image[0]['id']}' AND {item}='"+image[0][item]+"'")
                    if not inusebytag:
                        queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_file', param=image[0][item], 
                                                                            subsystem='housekeeper', request_id=request_id, when='1h')
                        if item == 'imagefile':
                            queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_provisioning', param=image[0][item],
                                                                                subsystem='housekeeper', request_id=request_id, when='1h')
        return queue_id

    def schedule_provision(self,osimage,subsystem=None,request_id=None):
        if not request_id:
            request_id='__internal__'
        if not subsystem:
            subsystem='osimage'
        queue_id,queue_response = Queue().add_task_to_queue(task='provision_osimage', param=osimage, subsystem=subsystem, request_id=request_id)
        return queue_id

    def pending_cleanup(self,image_path,request_id=None):
        singleshot=False
        while Queue().tasks_in_queue(subsystem='housekeeper',task='remove_osimage_path',subitem=image_path,exactmatch=True):
            if not singleshot and request_id:
                Status().add_message(request_id=request_id, username_initiator="luna",
                                 message=f"waiting for clashing queued task to finish: remove_osimage_path {image_path}", status=200)
                singleshot=True
            self.logger.warning(f"waiting for clashing queued task to finish: remove_osimage_path {image_path}")
            sleep(15)

    def remove_osimage(self, osimage):
        status, response = Model().delete_record(
            name = osimage,
            table = self.table,
            table_cap = self.table_cap
        )
        return status

    def reap_osimage_queue(self):
        # Cleanup-only safety net for the osimage queue. A chain whose owning worker is no longer
        # alive is aborted here - its tasks removed and its client EOF'd - so the queue empties and
        # new packs are not refused by leftover rows. It never resumes a chain and never spawns a
        # worker. This sits strictly BEHIND the mother's own EOF/cleanup: the mother EOFs on success
        # (provision) and on graceful failure, so this only catches what the mother cannot - a
        # hard-killed worker (its process is gone) or a chain whose mother never spawned. No HA logic
        # here on purpose; the caller (housekeeper.cleanup_mother) gates this to the master.
        grace_seconds = 60   # a placeholder with no owner younger than this may just be awaiting the
                             # mother pack() is about to spawn; seconds, unrelated to how long a pack takes.
        for chain in Queue().subsystem_requests('osimage'):
            request_id = chain['request_id']
            if Queue().chain_live_owner(request_id):
                continue                                    # a live worker owns this chain; leave it
            in_progress = chain.get('in_progress')
            try:
                age = int(chain.get('age_seconds') or 0)
            except (TypeError, ValueError):
                age = 0
            # in-progress with no live owner -> the worker died mid-chain: abort now.
            # only queued with no owner       -> never started: abort once past the grace window.
            if not in_progress and age < grace_seconds:
                continue
            chain_tasks = Database().get_record(table='queue', where=f"request_id='{request_id}'")
            self.logger.warning(f"reaper: cleaning osimage chain {request_id} - no live worker "
                                f"(in_progress={in_progress}, age={age}s); removing {len(chain_tasks or [])} task(s)")
            for chain_task in (chain_tasks or []):
                self.logger.warning(f"  reaper removing queue task {chain_task['id']}: {chain_task['task']} "
                                    f"{chain_task.get('param')} [{chain_task['status']}] owner={chain_task.get('owner_pid')}")
            Status().add_message(request_id=request_id, username_initiator="luna",
                                 message="pack aborted: worker no longer running", status=501)
            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
            Queue().remove_task_from_queue_by_request_id(request_id)
            self.logger.warning(f"reaper: osimage chain {request_id} cleaned "
                                f"({len(chain_tasks or [])} task(s) removed, client EOF'd)")

    # ------------------------------------------------------------------- 
    # The mother of all.

    def osimage_mother(self,only_request_id=None,event=None):
        self.logger.info(f"osimage_mother called with request_id {only_request_id}")
        self._stop_requested = False
        try:

#            # Below section is already done in config/pack GET call but kept here in case we want to move it back
#            queue_id,response = Queue().add_task_to_queue_legacy(f'pack_n_build_osimage:{osimage}','osimage',request_id)
#            if not queue_id:
#                self.logger.info(f"pack_n_build_mother cannot get queue_id")
#                Status().add_message(request_id,"luna",f"error queuing my task")
#                return
#            self.logger.info(f"pack_n_build_mother added task to queue: {queue_id}")
#            Status().add_message(request_id,"luna",f"queued pack osimage {osimage} with queue_id {queue_id}")
#
#            next_id = Queue().next_task_in_queue('osimage')
#            if queue_id != next_id:
#                # little tricky. we assume that another mother proces was spawned that took care of the runs... 
#                # we need a check based on last hear queue entry, then we continue. pending in next_task_in_queue.
#                return

#           we make the whole step process as tasks. benefit is that we can add multiple independent but also dependent tasks.
#           a bit of a draw back is that the placeholder tasks has to remain in the queue (so that other similar CLI requests will be ditched)
#           we clean up the placeholder request as a last task to do. it's like eating its own tail :)  --Antoine

            my_pid = os.getpid()
            my_started = Helper().proc_start_time(my_pid)
            request_id = None
            # owner_pid makes next_task_in_queue skip chains a live per-request mother already owns,
            # so the main mother (only_request_id=None) steps around them instead of co-processing one
            # image dir. Note request_id below is per-task - the task's OWN request_id, set for every
            # task the main mother handles - not only_request_id; that is what the exception handler
            # EOFs, so the main mother still closes out the right client.
            while next_id := Queue().next_task_in_queue(subsystem='osimage', status='queued', request_id=only_request_id, owner_pid=my_pid):
                if self._stop_requested or (event and event.is_set()):
                    self._stop_requested = True
                    self.logger.warning("osimage_mother stopping before taking next queued task")
                    break
                details=Queue().get_task_details(next_id)
                if not details:
                    # vanished under us (e.g. the reaper cleaned up a dead sibling's chain); move on
                    continue
                request_id=details['request_id']
                action=details['task']
                noeof=details['noeof']
                first,second,third,*_=details['param'].split(':')+[None]+[None]+[None]
                self.logger.info(f"osimage_mother sees job {action} in queue as next: {next_id}")

                if action == "clone_n_pack_osimage":
                    if not Queue().claim_task(next_id, my_pid, my_started):
                        continue
                    if first and second:
                        queue_id,queue_response = Queue().add_task_to_queue(task='copy_osimage',param=f'{first}:{second}:{third}',
                                                                            noeof=True, subsystem='osimage',request_id=request_id)
                        if queue_id:
                            queue_id,queue_response = Queue().add_task_to_queue(task='pack_n_build_osimage', param=f'{third}:nocleanup',
                                                                                subsystem='osimage',request_id=request_id)
                            if queue_id:
                                queue_id,queue_response = Queue().add_task_to_queue(task='close_task', param=next_id, 
                                                                                    subsystem='osimage', request_id=request_id)

                elif action == "pack_n_build_osimage":
                    if not Queue().claim_task(next_id, my_pid, my_started):
                        continue
                    if first:
                        queue_id,queue_response = Queue().add_task_to_queue(task='pack_osimage', param=first, noeof=True, 
                                                                            subsystem='osimage', request_id=request_id)
                        if queue_id:
                            queue_id,queue_response = Queue().add_task_to_queue(task='build_osimage', param=first, noeof=True,
                                                                                subsystem='osimage',request_id=request_id)
                            if queue_id:
                                queue_id,queue_response = Queue().add_task_to_queue(task='provision_osimage', param=first, 
                                                                                    subsystem='osimage', request_id=request_id)
                                if queue_id:
                                    if (not second) or (second != "nocleanup"):
                                        self.schedule_cleanup(first,request_id)
                                    queue_id,queue_response = Queue().add_task_to_queue(task='close_task', param=next_id,
                                                                                        subsystem='osimage', request_id=request_id)

                elif action == "grab_n_pack_n_build_osimage":
                    if not Queue().claim_task(next_id, my_pid, my_started):
                        continue
                    if first and second:
                        queue_id,queue_response = Queue().add_task_to_queue(task='grab_osimage', param=f'{first}:{second}:{third}', noeof=True,
                                                                            subsystem='osimage', request_id=request_id)
                        if queue_id:
                            queue_id,queue_response = Queue().add_task_to_queue(task='pack_n_build_osimage', param=second,
                                                                                subsystem='osimage', request_id=request_id)
                            if queue_id:
                                queue_id,queue_response = Queue().add_task_to_queue(task='close_task', param=next_id,
                                                                                    subsystem='osimage', request_id=request_id)


                # below are internal calls.

                elif action == "copy_osimage" or action == "clone_osimage":
                    if first and second:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.copy_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            self.remove_osimage(third)
                            queue_id,queue_response = Queue().add_task_to_queue(task='remove_osimage_on_remote', param=third,
                                                                                subsystem='housekeeper', request_id='__clone_failed__')
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)
 
                elif action == "pack_osimage":
                    if first:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.pack_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "create_osimage":
                    if first:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.create_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "updatecerts_osimage":
                    if first:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.updatecerts_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "build_osimage":
                    if first:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.build_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "provision_osimage":
                    if first:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.provision_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "grab_osimage":
                    if first and second:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.grab_osimage(next_id,request_id)
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "push_osimage_to_group":
                    if first and second:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.push_osimage(next_id,request_id,'group')
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "push_osimage_to_node":
                    if first and second:
                        if not Queue().claim_task(next_id, my_pid, my_started):
                            continue
                        ret = self.push_osimage(next_id,request_id,'node')
                        if self._stop_requested:
                            Queue().update_task_status_in_queue(next_id,'queued')
                        elif not ret:
                            Queue().remove_task_from_queue(next_id)
                            Queue().remove_task_from_queue_by_request_id(request_id)
                            Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                        else:
                            Queue().remove_task_from_queue(next_id)

                elif action == "close_task" and first:
                    Queue().remove_task_from_queue(first)
                    Queue().remove_task_from_queue(next_id)
                else:
                    self.logger.info(f"{details['task']} is not for us.")
                    sleep(10)
                Queue().log_tasks_in_queue(subsystem='osimage')


            # parked tasks are there to be there. it should be seen as a placeholder for something else.
            while next_id := Queue().next_task_in_queue('osimage','parked',only_request_id):
                if self._stop_requested or (event and event.is_set()):
                    self._stop_requested = True
                    self.logger.warning("osimage_mother stopping before taking next parked task")
                    break
                details=Queue().get_task_details(next_id)
                request_id=details['request_id']
                action=details['task']
                first,second,third,*_=details['param'].split(':')+[None]+[None]+[None]
                self.logger.info(f"osimage_mother sees parked job {action} in queue as next: {next_id}")

                # though we have this task, it's there to make sure all image related activities are done
                # before we continue let the housekeeper do this. The housekeeper will then send this
                # pull request to the other controllers (H/A mode)
                if action == "sync_osimage_with_master":
                    if first and second:
                        Queue().change_subsystem(next_id,'housekeeper')
                        Queue().update_task_status_in_queue(next_id,'queued')

                else:
                    self.logger.info(f"{details['task']} is not for us.")
                    sleep(10)
                Queue().log_tasks_in_queue(subsystem='osimage')


        except Exception as exp:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            self.logger.error(f"osimage_mother has problems: {exp}, {exc_type}, in {exc_tb.tb_lineno}")
            # EOF only the request whose task we were actually on (captured at the loop top), never a
            # leftover request_id from a previous iteration nor an unset one.
            if request_id:
                try:
                    Status().add_message(request_id=request_id, username_initiator="luna",
                                         message=f"Operation failed: {exp}", status=501)
                    Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
                except Exception as nexp:
                    self.logger.error(f"osimage_mother has problems during exception handling: {nexp}")
        self.logger.info(f"osimage_mother finished with request_id {only_request_id}")


    def osimage_mother_wrapper(self, only_request_id=None):
        old_sigint = None
        old_sigterm = None
        # Own session/process group, so a targeted cancel can signal this mother's group - taking its
        # dracut/tar children with it - without the signal ever reaching the gunicorn worker, the
        # master or the background owner. Fails harmlessly if already a group leader.
        try:
            os.setsid()
        except OSError:
            pass
        try:
            old_sigint = signal.getsignal(signal.SIGINT)
            old_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGINT, self._signal_stop)
            signal.signal(signal.SIGTERM, self._signal_stop)
            return self.osimage_mother(only_request_id=only_request_id)
        finally:
            if old_sigint is not None:
                signal.signal(signal.SIGINT, old_sigint)
            if old_sigterm is not None:
                signal.signal(signal.SIGTERM, old_sigterm)


    # ---------------------- child for bulk parallel operations --------------------------------

    def ospush_child(self,pipeline,t,def_plugin,osimage,image_path,grab_fs,grab_ex,nodry):
        nodename,action=pipeline.get_node()
        self.logger.info("control_child thread "+str(t)+" called for: "+nodename+" ospush")
        if nodename:
            response=def_plugin().push(osimage=osimage,image_path=image_path,node=nodename,
                                           grab_filesystems=grab_fs,
                                           grab_exclude=grab_ex,nodry=nodry)
            result=response[0]
            mesg=response[1]
            pipeline.add_message({nodename: f"{result}={mesg}"})

