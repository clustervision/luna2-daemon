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
OSImage Class will handle all os image operations.
"""

__author__      = 'Sumit Sharma'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Sumit Sharma'
__email__       = 'sumit.sharma@clustervision.com'
__status__      = 'Development'

import os
import re
import signal
from time import sleep, time
from os import getpid, path
from random import randint
from base64 import b64decode, b64encode
from concurrent.futures import ProcessPoolExecutor
from common.constant import CONSTANT
from utils.status import Status
from utils.osimage import OsImage as OsImager, GRAB_OUTPUT
from utils.database import Database
from utils.log import Log
from utils.queue import Queue
from utils.helper import Helper
from utils.kernels import kernels_in_image
from utils.hashes import Hashes
from utils.model import Model
from utils.database import Database
from utils.access import Access
from common.validate_body import body_checked

class OSImage():
    """
    This class is responsible for all operations for osimage.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()
        self.table = 'osimage'
        self.table_cap = 'OS Image'
        self.image_directory = CONSTANT['FILES']['IMAGE_DIRECTORY']
        self.files_path = CONSTANT['FILES']['IMAGE_FILES']
        plugins_path=CONSTANT["PLUGINS"]["PLUGINS_DIRECTORY"]
        self.osimage_plugins = Helper().plugin_finder(f'{plugins_path}/osimage')


    def get_all_osimages(self):
        """
        This method will return all the osimage in detailed format.
        """
        status = False
        response = "No osimage is available"
        filesystem_plugin = 'default'
        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
        os_image_plugin=Helper().plugin_load(self.osimage_plugins,
                                           'osimage/filesystem',filesystem_plugin)
        all_records = Access().visible('osimage', Database().get_record(table='osimage', orderby='name'))
        if all_records:
            status = True
            response = {'config': {self.table: {} }}
            # ordered so that the newest row wins where a file has more than one
            hashes = Database().get_record(table='hash', where="object='osimage'", orderby='created')
            packed = {row['file']: row['created'] for row in hashes or []}
            for record in all_records:
                record_id = record['id']
                del record['id']
                del record['changed']
                tagname = None
                if record['tagid']:
                    tagname = Database().name_by_id('osimagetag', record['tagid'])
                del record['tagid']
                if (not record['path']) or tagname:
                    record['path'] = '!!undefined!!'
                    try:
                        ret, data = os_image_plugin().getpath(image_directory=self.image_directory,
                                                              osimage=record['name'], tag=tagname)
                        if ret is True:
                            record['path'] = data
                    except Exception as exp:
                        self.logger.error(f"Plugin exception in getpath: {exp}")

                record['lastpacked'] = self.last_packed(record['imagefile'], packed.get(record['imagefile']))
                for item in ['imagefile','kernelfile','initrdfile']:
                    if (record[item] is not None) and (not os.path.isfile(self.files_path+'/'+record[item])):
                        record[item]='!!'+record[item]+'!!'

                record['tag'] = tagname or 'default'
                record['architecture'] = record['architecture'] or 'x86'
                response['config'][self.table][record['name']] = record
        return status, response


    def get_osimage(self, name=None):
        """
        This method will return requested osimage in detailed format.
        """
        status = False
        response = f"No {name} is available"
        filesystem_plugin = 'default'
        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
        os_image_plugin=Helper().plugin_load(self.osimage_plugins,
                                           'osimage/filesystem',filesystem_plugin)
        all_records = Access().visible('osimage', Database().get_record(table='osimage', where=f"name = '{name}'"))
        if all_records:
            status = True
            response = {'config': {self.table: {} }}
            record = all_records[0]
            record_id = record['id']
            del record['id']
            del record['changed']
            tagname = None
            if record['tagid']:
                tagname = Database().name_by_id('osimagetag', record['tagid'])
            del record['tagid']
            if (not record['path']) or tagname:
                record['path'] = '!!undefined!!'
                try:
                    ret, data = os_image_plugin().getpath(image_directory=self.image_directory,
                                                          osimage=record['name'], tag=tagname)
                    if ret is True:
                        record['path'] = data
                except Exception as exp:
                    self.logger.error(f"Plugin exception in getpath: {exp}")

            # by file: after a rename the row still carries the old image name
            packed = Database().get_record(table='hash', orderby='created',
                                           where=f"object='osimage' AND file='{record['imagefile']}'")
            record['lastpacked'] = self.last_packed(record['imagefile'], packed[-1]['created'] if packed else None)
            for item in ['imagefile','kernelfile','initrdfile']:
                if (record[item] is not None) and (not os.path.isfile(self.files_path+'/'+record[item])):
                    record[item]='!!'+record[item]+'!!'

            record['tag'] = tagname or 'default'
            record['architecture'] = record['architecture'] or 'x86'
            image_tags = []
            all_tags = Database().get_record(table='osimagetag',
                                             where=f"osimageid = '{record_id}'")
            if all_tags:
                for tag in all_tags:
                    image_tags.append(tag['name'])
                record['assigned_tags'] = ','.join(image_tags)

            regex=re.compile(r"^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{2}==)?$")
            try:
                for item in ['grab_filesystems','grab_exclude','kerneloptions']:
                    if record[item] and not regex.match(record[item]):
                        data = record[item]
                        data = b64encode(data.encode())
                        record[item] = data.decode("ascii")
            except Exception as exp:
                self.logger.error(f"{exp}")

            response['config'][self.table][record['name']] = record
        return status, response


    def get_osimage_member(self, name=None):
        """
        This method will return all the list of all the member node names for a osimage.
        """
        status, response = Model().get_member(
            name = name,
            table = self.table,
            table_cap = self.table_cap
        )
        return status, response


    def grab_list(self, name=None, request_id=None):
        """
        Input - OS Image Name and the request id of a grab into it
        Output - the files the grab changes and deletes in the image, from its rsync output
        """
        try:
            with open(GRAB_OUTPUT.format(osimage=name, request_id=request_id), encoding='utf-8', errors='replace') as output:
                lines = output.read().splitlines()
        except OSError:
            return False, f"no grab of osimage {name} with request id {request_id} on this controller"
        noise = ('deleting ', 'receiving ', 'sent ', 'total size is ')
        changed = [re.split(' [-=]> ', line)[0] for line in lines if line and not line.startswith(noise)]
        return True, {'changed': changed,
                      'deleted': [line[len('deleting '):] for line in lines if line.startswith('deleting ')]}


    def get_all_osimagetags(self, name=None):
        """
        This method will return all the osimage tags in detailed format.
        """
        status = False
        response = "No osimagetag is available"
        filesystem_plugin = 'default'
        where = None
        if name:
            where = f"osimage.name='{name}'"
        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']
        os_image_plugin=Helper().plugin_load(self.osimage_plugins,
                                           'osimage/filesystem',filesystem_plugin)
        image_details = Database().get_record_join(
            ['osimagetag.*','osimage.path','osimage.name as osimagename',
             'osimage.id as osid','osimagetag.id as tagid'],
            ['osimagetag.osimageid=osimage.id'],
            where
        )
        if image_details:
            status = True
            allgroups = Database().get_record(table='group')
            allnodes = Database().get_record(table='node')
            groups = Helper().convert_list_to_dict(allgroups, 'id')
            nodes = Helper().convert_list_to_dict(allnodes, 'id')
            response = {'config': {'osimagetag': {} }}
            readable = set(Access().visible_names('osimage', {image['osimagename'] for image in image_details}))
            for image in image_details:
                if image['osimagename'] not in readable:
                    continue
                nodes_using = []
                groups_using = []
                data = {}
                data['name'] = image['name']
                data['osimage'] = image['osimagename']
                data['kernelfile'] = image['kernelfile']
                data['initrdfile'] = image['initrdfile']
                data['imagefile'] = image['imagefile']
                if (not image['path']) or image['tagid']:
                    data['path'] = '!!undefined!!'
                    try:
                        ret, path = os_image_plugin().getpath(image_directory=self.image_directory,
                                                              osimage=image['osimagename'],
                                                              tag=image['name'])
                        if ret:
                            data['path'] = path
                    except Exception as exp:
                        self.logger.error(f"Plugin exception in getpath: {exp}")

                for item in ['imagefile','kernelfile','initrdfile']:
                    if (data[item] is not None) and (not os.path.isfile(self.files_path+'/'+data[item])):
                        data[item]='!!'+data[item]+'!!'

                for node in nodes.keys():
                    if str(nodes[node]['osimagetagid']) == str(image['tagid']):
                        nodes_using.append(nodes[node]['name'])
                if nodes_using:
                    data['nodes'] = ', '.join(nodes_using)
                for group in groups.keys():
                    if str(groups[group]['osimagetagid']) == str(image['tagid']):
                        groups_using.append(groups[group]['name'])
                if groups_using:
                    data['groups'] = ', '.join(groups_using)
                response['config']['osimagetag'][data['name']] = data
        return status, response


    def path_warning(self, data=None):
        """
        A path set by hand that is not there on this controller is worth a word, never a
        refusal: lexport registers an image under a path that must not exist, on purpose.
        """
        given = (data or {}).get('path')
        if not given:
            return ''
        full = str(given) if str(given).startswith('/') else f'{self.image_directory}/{given}'
        if path.isdir(full):
            return ''
        return f'; warning: path {full} does not exist on this controller'

    def path_refusal(self, data=None):
        """
        The path names a directory on the controller and is handed to tar, rsync and
        the queue. Empty, relative and absolute are all valid, and so is a space: an image
        name may hold one and is its default path. A shell character, other whitespace and
        a segment that reads as an option are not.
        """
        given = str((data or {}).get('path') or '')
        if re.search(r'[^\S ]|[`$;&|<>(){}\\*?#!\'"]', given) or any(part.startswith('-') for part in given.split('/')):
            return (f"Invalid request: path {given} is refused: no shell characters, "
                    "no tab or newline and no part that starts with '-'")
        return None

    def last_packed(self, imagefile=None, created=None):
        """
        When this controller recorded the checksum of the image archive, which ends a pack.
        A plugin is free to name the archive, so nothing is read from the file name.
        """
        if not imagefile:
            return 'never'
        return created or 'incomplete'

    @body_checked('osimage')
    def update_osimage(self, name=None, request_data=None):
        """
        This method will create or update a osimage.
        """
        data = {}
        status=False
        response="Internal error"
        create, update, move, oldosimage = False, False, False, None
        current_tag, tagname, new_tagid = None, None, None
        # things we have to set for a group
        items = {
            'grab_filesystems': '/, /boot, /var',
            'grab_exclude': '/proc/*, /sys/*, /dev/*, /tmp/*, /run/*, /opt/*, /var/log/*, /trinity/shared/*, /boot/*, /cm/*, /data/*, /fhgfs/*, /local/*, /scratch/*, /media/*, lost+found/, /tftpboot/*, /etc/aliases.db, /etc/blkid/*, /etc/exports, /etc/fstab, /etc/HOSTNAME, /etc/hostname, /etc/hosts, /etc/lvm/cache/*, /etc/lvm/archive/*, /etc/lvm/backup/*, /etc/mtab, /etc/ntp.conf, /etc/ntp/*, /etc/chrony.conf, /etc/chrony.keys, /etc/chrony/*, /etc/openvpn/*, /etc/postfix/main.cf, /etc/resolv.conf, /etc/sysconfig/network, /etc/sysconfig/network-scripts/*, /etc/NetworkManager/system-connections/*, /etc/network/interfaces.d/*, /etc/udev/rules.d/*-persistent-*, /var/cache/*, /var/lib/dhclient/*, /var/lib/dhcpcd/*, /var/lib/ldap/*, /var/lib/logrotate.status, /var/lib/mlocate/*, /var/lib/nfs/*, /var/lib/ntp/*, /var/lib/chrony/*, /var/lib/rpm/__db.*, /var/lib/sss/*, /var/lib/systemd/random-seed, /var/spool/*, /var/tmp/*',
            'kernelmodules': 'ipmi_devintf, ipmi_si, ipmi_msghandler',
            'architecture': 'x86'
        }
        if request_data:
            data = request_data['config']['osimage'][name]
            refusal = self.path_refusal(data)
            if refusal:
                return False, refusal
            image = Database().get_record(table='osimage', where=f"name = '{name}'")
            if image:
                image_id = image[0]['id']
                if 'tag' in data:
                    current_tag = Database().name_by_id('osimagetag', image[0]['tagid'])
                    tagname = data['tag']
                if 'newosimage' in data:
                    newosimage = data['newosimage']
                    where = f"name = '{newosimage}'"
                    osimage_check = Database().get_record(table='osimage', where=where)
                    if osimage_check:
                        status=False
                        return status, f'Invalid request: {newosimage} Already present in database'
                    else:
                        oldosimage=data['name']
                        data['name'] = data['newosimage']
                        del data['newosimage']
                        data['changed']=1
                        move=True
                update = True
            else:
                if 'newosimage' in data:
                    status=False
                    return status, f'{name} not present in database for rename'
                create = True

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

            if 'tag' in data:
                del data['tag']
            if 'lastpacked' in data:
                del data['lastpacked']

            osimage_columns = Database().get_columns('osimage')
            column_check = Helper().compare_list(data, osimage_columns)
            if column_check:
                if update:
                    if move:
                        status, mesg = OsImager().rename_osimage(oldosimage, data['name'])
                        if not status:
                            return status, mesg
                    if tagname == "": # to clear tag
                        data['tagid'] = ""
                    elif tagname != current_tag:
                        imagetag = Database().get_record(table='osimagetag', where=f"osimageid = '{image_id}' AND name = '{tagname}'")
                        if imagetag:
                            new_tagid = imagetag[0]['id']
                        if (not new_tagid) and image_id:
                            tag_data = {}
                            tag_data['name'] = tagname
                            tag_data['osimageid'] = image_id
                            tag_data['kernelfile'] = image[0]['kernelfile']
                            tag_data['initrdfile'] = image[0]['initrdfile']
                            tag_data['imagefile'] = image[0]['imagefile']
                            tag_row = Helper().make_rows(tag_data)
                            new_tagid = Database().insert('osimagetag', tag_row)
                        if new_tagid:
                            data['tagid'] = new_tagid
                    if not data:
                        status=True
                        return status, f'OS Image {name} updated'
                    where = [{"column": "id", "value": image_id}]
                    row = Helper().make_rows(data)
                    Database().update('osimage', row, where)
                    response = f'OS Image {name} updated' + self.path_warning(data)
                    status=True
                if create:
                    data['name'] = name
                    row = Helper().make_rows(data)
                    Database().insert('osimage', Access().created_row('osimage', row))
                    response = f'OS Image {name} created' + self.path_warning(data)
                    status=True
            else:
                response = 'Invalid request: Columns are incorrect'
                status=False
        else:
            response = 'Invalid request: Did not received data'
            status=False
        return status, response


    def clone_osimage(self, name=None, create_only=False, request_data=None):
        """
        This method will clone a osimage.
        """
        # replication hands us this as text: journal.param is a VARCHAR and the value is stored
        # with str(), so a replicated True arrives as the string 'True'. bare and nocopy below
        # are normalised for the same reason. anything that is not bool-like reads as None here,
        # which keeps an older peer's payload-shaped param out of the create_only decision.
        create_only = Helper().make_bool(create_only)
        data = {}
        status=False
        response="Internal error"
        items = {
            'grab_filesystems',
            'grab_exclude',
            'initrdfile',
            'kernelfile',
            'kernelmodules',
            'kerneloptions',
            'kernelversion',
            'distribution',
            'osrelease',
            'architecture'
        }
        response = {"message": 'Internal error: OS image copy failed. No sign of life of spawned thread'}
        if request_data:
            data = request_data['config']['osimage'][name]
            refusal = self.path_refusal(data)
            if refusal:
                return False, refusal
            bare = False
            nocopy = False
            tag = None
            if 'bare' in data:
                bare = data['bare']
                bare = Helper().make_bool(bare)
                del data['bare']
            if 'nocopy' in data:
                nocopy = data['nocopy']
                nocopy = Helper().make_bool(nocopy)
                del data['nocopy']
            if 'tag' in data and data['tag']:
                tag = data['tag']
                del data['tag']
            if 'lastpacked' in data:
                del data['lastpacked']
            image = Database().get_record(table='osimage', where=f"name = '{name}'")
            if image:
                if 'newosimage' in data:
                    newosimage = data['newosimage']
                    where = f"name = '{newosimage}'"
                    osimage_check = Database().get_record(table='osimage', where=where)
                    if osimage_check:
                        status=False
                        return status, f'Invalid request: {newosimage} Already present in database'
                    else:
                        data['name'] = data['newosimage']
                        for item in items:
                            if (item not in data) and item in image[0] and image[0][item]:
                                data[item]=image[0][item]
                        del data['newosimage']
                        if 'path' in data and data['path'] and path.exists(data['path']):
                            status=False
                            return status, f"Invalid request: Destination path {data['path']} already exists."
                else:
                    status=False
                    return status, 'Invalid request: New OS Image name not provided'
            else:
                status=False
                return status, f'OS Image {name} not present in the database'

            osimage_columns = Database().get_columns('osimage')
            column_check = Helper().compare_list(data, osimage_columns)
            if column_check:
                row = Helper().make_rows(data)
                img_id = Database().insert('osimage', Access().created_row('osimage', row))
                if not img_id:
                    status = False
                    return status, "Internal error: Failed cloning image"
                if nocopy is True or create_only is True:
                    status = True
                    return status, "OS Image cloned successfully"
                request_id  = str(time()) + str(randint(1001, 9999)) + str(getpid())
                if bare is not False:
                    param = f"{name}:{tag}:{data['name']}"
                    task_id, text = Queue().add_task_to_queue(task='clone_osimage', param=param, 
                                                              subsystem='osimage', request_id=request_id)
                else:
                    param = f"{name}:{tag}:{data['name']}"
                    task_id, text = Queue().add_task_to_queue(task='clone_n_pack_osimage', param=param, 
                                                              subsystem='osimage', request_id=request_id)
                if not task_id:
                    self.logger.info("config_osimage_clone cannot get queue_id")
                    status=False
                    return status, f"Internal error: OS image {name}->{data['name']} clone queuing failed"

                if text != "added":
                    # this means we already have an equal request in the queue
                    Queue().log_tasks_in_queue(subsystem='osimage')
                    Status().add_message(text, "luna", f"similar task with id {task_id} is already queued. its progress is listed here")
                    response = f"osimage clone for {data['name']} already queued"
                    #response = {"message": message, "request_id": text}
                    self.logger.info(f"my response [{response}] [{text}]")
                    status=True
                    return status, response, text
                self.logger.info(f"config_osimage_clone added task with id {task_id} to queue")
                Queue().log_tasks_in_queue(subsystem='osimage')
                message = f"queued clone osimage {name}->{data['name']} with id {task_id}"
                Status().add_message(request_id, "luna", message)
                next_id = Queue().next_task_in_queue('osimage')
                if task_id == next_id:
                    executor = ProcessPoolExecutor(max_workers=1)
                    executor.submit(OsImager().osimage_mother_wrapper)
                    executor.shutdown(wait=False)
                else:
                    next_id = Queue().next_parallel_task_in_queue('osimage',name,'queued')
                    if task_id == next_id:
                        # ok, so we are not the first mother running... let's only do our own request
                        executor = ProcessPoolExecutor(max_workers=1)
                        executor.submit(OsImager().osimage_mother_wrapper, request_id)
                        executor.shutdown(wait=False)
                    else:
                        Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
                # we should check after a few seconds if there is a status update for us.
                # if so, that means mother is taking care of things
                sleep(1)
                where = f"request_id = '{request_id}'"
                status = Database().get_record(table='status', where=where)
                if status:
                    response = f"osimage clone for {data['name']} queued"
                    status=True
                    return status, response, request_id
            else:
                response = 'Invalid request: Columns are incorrect'
                status=False
        else:
            response = 'Invalid request: Did not received data'
            status=False
        return status, response


    def delete_osimage(self, name=None, keep_path=False, check_only=False):
        """
        This method will delete a osimage. With check_only it changes nothing and only
        answers whether this controller would refuse the delete.
        """
        filesystem_plugin = 'default'
        if 'IMAGE_FILESYSTEM' in CONSTANT['PLUGINS'] and CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']:
            filesystem_plugin = CONSTANT['PLUGINS']['IMAGE_FILESYSTEM']

        inuse_node = Database().get_record_join(['node.*'], ['osimage.id=node.osimageid'],
                                                f"osimage.name='{name}'")
        inuse_group = Database().get_record_join(['group.*'], ['osimage.id=group.osimageid'],
                                                f"osimage.name='{name}'")
        inuse = []
        if inuse_node:
            inuse += inuse_node                                   
        if inuse_group:
            inuse += inuse_group                                   
        if inuse:
            inuseby=[]
            while len(inuse) > 0 and len(inuseby) < 11:
                node=inuse.pop(0)
                inuseby.append(node['name'])
            response = f"Invalid request: osimage {name} currently in use by "+', '.join(inuseby)+" ..."
            return False, response

        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        osimage_path = None
        if image and not keep_path:
            osimage_path = image[0]['path']
            if (not image[0]['path']):
                os_image_plugin=Helper().plugin_load(self.osimage_plugins,
                                       'osimage/filesystem',filesystem_plugin)
                try:
                    ret, data = os_image_plugin().getpath(image_directory=self.image_directory, osimage=name)
                    if ret is True:
                        osimage_path = data
                except Exception as exp:
                    self.logger.error(f"Plugin exception in getpath: {exp}")
            # Before anything is queued: a tree with a mount below it is refused, and a free
            # tree is moved aside so the delayed delete cannot reach a rebuild of the same path.
            if osimage_path and len(osimage_path) > 2 and osimage_path.startswith('/') and os.path.exists(osimage_path):
                try:
                    targets = OsImager._mount_targets_below(osimage_path)
                    if targets:
                        if not check_only:
                            # the route checks first, so this is a replay with nobody to answer to:
                            # the housekeeper reports the tree for as long as it stays behind
                            Queue().add_task_to_queue(task='check_removed_osimage', param=f'{name}:{osimage_path}',
                                                      subsystem='housekeeper', request_id='__image_delete__', when='5m')
                        return False, f"Invalid request: osimage {name} not removed: still mounted below {osimage_path}: {', '.join(targets)}"
                    if not check_only:
                        removed_path = f"{osimage_path.rstrip('/')}.removed-{int(time())}"
                        os.rename(osimage_path, removed_path)
                        osimage_path = removed_path
                except (RuntimeError, OSError) as exp:
                    return False, f"Invalid request: osimage {name} not removed: {exp}"
            else:
                # nothing was moved aside, so there is no tree for the delayed delete
                osimage_path = None
        if check_only:
            return True, f"osimage {name} can be removed"
        if image:
            for item in ['kernelfile','initrdfile','imagefile']:
                if image[0][item]:
                    queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_file', param=image[0][item],
                                                                        subsystem='housekeeper', request_id='__image_delete__', when='1h')
            if image[0]['imagefile']:
                queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_provisioning', param=image[0]['imagefile'],
                                                                    subsystem='housekeeper', request_id='__image_delete__', when='1h')
            if osimage_path:
                queue_id,queue_response = Queue().add_task_to_queue(task='remove_osimage_path', param=osimage_path,
                                                                    subsystem='housekeeper', request_id='__image_delete__')
        tag_details = Database().get_record_join(
            ['osimagetag.id as tagid','osimagetag.*','osimage.id as osimageid'],
            ['osimagetag.osimageid=osimage.id'],
            [f"osimage.name='{name}'"]
        )
        if tag_details:
            for tag_detail in tag_details:
                for item in ['kernelfile','initrdfile','imagefile']:
                    if tag_detail[item]:
                        queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_file', param=tag_detail[item],
                                                                            subsystem='housekeeper', request_id='__tag_delete__', when='1h')
                if tag_detail['imagefile']:
                    queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_provisioning', param=tag_detail['imagefile'],
                                                                        subsystem='housekeeper', request_id='__tag_delete__', when='1h')
                status, response = Model().delete_record_by_id(
                    id = tag_detail['tagid'],
                    table = 'osimagetag',
                    table_cap = 'OS image tag'
                )
        Queue().log_tasks_in_queue(subsystem='housekeeper')
        # The checksums go with the image, here rather than only through the file
        # cleanup above. That cleanup is deferred by an hour, and a task deferred
        # past the queue's selection window is never picked up - so relying on it
        # alone leaves rows describing an osimage that no longer exists, with
        # nothing that would ever remove them. This is keyed on the osimage, so it
        # covers the tagged generations deleted just above as well.
        Hashes().delete_hashes(object_type='osimage', name=name)
        status, response = Model().delete_record(
            name = name,
            table = self.table,
            table_cap = self.table_cap
        )
        return status, response


    def delete_osimagetag(self, name=None, tagname=None):
        """
        This method will delete an osimagetag.
        """
        tag_details = Database().get_record_join(
            ['osimagetag.id as tagid','osimagetag.*','osimage.id as osimageid','osimage.kernelfile as osimagekernelfile',
             'osimage.initrdfile as osimageinitrdfile','osimage.imagefile as osimageimagefile'],
            ['osimagetag.osimageid=osimage.id'],
            [f"osimage.name='{name}'",f"osimagetag.name='{tagname}'"]
        )
        if not tag_details:
            status = False
            return status, f"image {name} and/or tag {tagname} not found or incorrect combination"
        cur_tag = Database().get_record(table='osimage', where=f"name='{name}'")
        if cur_tag and cur_tag[0]['tagid'] == tag_details[0]['tagid']:
            udata={}
            udata['tagid'] = ""
            where = [{"column": "id", "value": tag_details[0]['osimageid']}]
            row = Helper().make_rows(udata)
            Database().update('osimage', row, where)
        status, response = Model().delete_record_by_id(
            id = tag_details[0]['tagid'],
            table = 'osimagetag',
            table_cap = 'OS image tag'
        )
        for item in ['kernelfile','initrdfile','imagefile']:
            if tag_details[0][item]:
                if tag_details[0]['osimage'+item] == tag_details[0][item]:
                    # meaning: we are still using one for osimage itself! Antoine
                    continue
                queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_file', param=tag_details[0][item],
                                                                    subsystem='housekeeper', request_id='__tag_delete__', when='1h')
                if item == 'imagefile':
                    queue_id,queue_response = Queue().add_task_to_queue(task='cleanup_old_provisioning', param=tag_details[0][item],
                                                                        subsystem='housekeeper', request_id='__tag_delete__', when='1h')
        Queue().log_tasks_in_queue(subsystem='housekeeper')
        return status, response


    def grab(self, node=None, request_data=None):
        """
        This method will grab a osimage.
        """
        data = {}
        status=False
        response="Internal error"
        if request_data:
            data = request_data['config']['node'][node]
            bare=False
            if 'bare' in data:
                bare = Helper().make_bool(data['bare'])
            nodry = False
            # means default dry=True
            if 'nodry' in data:
                nodry = Helper().make_bool(data['nodry'])
            osimage = None
            if 'osimage' in data:
                osimage=data['osimage']
            else:
                image_details = Database().get_record_join(
                    ['osimage.name as osimagename', 'osimage.id as osimageid'],
                    ['osimage.id=node.osimageid'],
                    [f"node.name='{node}'"]
                )
                if not image_details:
                    #meaning, node does not have osimage override. we check the group
                    image_details = Database().get_record_join(
                        ['osimage.name as osimagename', 'osimage.id as osimageid'],
                        ['group.id=node.groupid', 'osimage.id=group.osimageid'],
                        [f"node.name='{node}'"]
                    )
                if image_details:
                    osimage=image_details[0]['osimagename']
                else:
                    status=False
                    ret_msg=f"Invalid request: Grab failed for {osimage}. This node has an osimage or group configured?"
                    return status, ret_msg

            request_id = str(time()) + str(randint(1001, 9999)) + str(getpid())
            task_id, text = None, None
            if (bare is not False) or (nodry is False):
                param = f'{node}:{osimage}:{nodry}'
                task_id, text = Queue().add_task_to_queue(task='grab_osimage', param=param, 
                                                          subsystem='osimage', request_id=request_id)
            else:
                param = f'{node}:{osimage}:{nodry}'
                task_id, text = Queue().add_task_to_queue(task='grab_n_pack_n_build_osimage', param=param,
                                                          subsystem='osimage', request_id=request_id)
            if not task_id:
                self.logger.info("config_osimage_grab cannot get queue_id")
                status=False
                return status, f'Internal error: OS image {osimage} grab queuing failed'
            if text != "added":
                # this means we already have an equal request in the queue
                Queue().log_tasks_in_queue(subsystem='osimage')
                Status().add_message(text, "luna", f"similar task with id {task_id} is already queued. its progress is listed here")
                response = f"osimage grab for {osimage} already queued"
                self.logger.info(f"my response [{response}] [{text}]")
                status=True
                return status, response, text

            self.logger.info(f"config_osimage_grab added task with id {task_id} to queue")
            Queue().log_tasks_in_queue(subsystem='osimage')
            message = f"queued grab osimage {osimage} with id {task_id}"
            Status().add_message(request_id, "luna", message)

            next_id = Queue().next_task_in_queue('osimage')
            if task_id == next_id:
                # we're first in the queue. wake up mother!
                executor = ProcessPoolExecutor(max_workers=1)
                executor.submit(OsImager().osimage_mother_wrapper)
                executor.shutdown(wait=False)
                # OsImager().osimage_mother(request_id)
                # we should check after a few seconds if there is a status update for us.
                # if so, that means mother is taking care of things
            else:
                next_id = Queue().next_parallel_task_in_queue('osimage',osimage,'queued')
                if task_id == next_id:
                    # ok, so we are not the first mother running... let's only do our own request
                    executor = ProcessPoolExecutor(max_workers=1)
                    executor.submit(OsImager().osimage_mother_wrapper, request_id)
                    executor.shutdown(wait=False)
                else:
                    Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
            sleep(1)
            status = Database().get_record(table='status', where=f"request_id = '{request_id}'")
            if status:
                response = f"osimage grab from {node} to {osimage} queued"
                status=True
                self.logger.info(f"my response [{response}] [{request_id}]")
                return status, response, request_id
        status=False
        return status, "Invalid request: osimage grab request is missing data"


    def push(self, entity_name=None, request_data=None):
        """
        This method will push a osimage.
        """
        data = {}
        status=False
        response="Internal error"
        if request_data:
            data, to_group = None, False
            if 'group' in request_data['config']:
                data = request_data['config']['group'][entity_name]
                to_group = True
            else:
                data = request_data['config']['node'][entity_name]
            nodry = False
            # means default dry=True
            if 'nodry' in data:
                nodry = Helper().make_bool(data['nodry'])
            osimage=None
            if 'osimage' in data:
                osimage=data['osimage']
            else:
                image_details = None
                if to_group is True:
                    image_details = Database().get_record_join(
                        ['osimage.name as osimagename', 'osimage.id as osimageid'],
                        ['osimage.id=group.osimageid'],
                        [f'`group`.name="{entity_name}"']
                    )
                else:
                    image_details = Database().get_record_join(
                        ['osimage.name as osimagename', 'osimage.id as osimageid'],
                        ['osimage.id=node.osimageid'],
                        [f"node.name='{entity_name}'"]
                    )
                    if not image_details:
                        # meaning, node does not have osimage override. we check the group
                        image_details = Database().get_record_join(
                            ['osimage.name as osimagename', 'osimage.id as osimageid'],
                            ['group.id=node.groupid', 'osimage.id=group.osimageid'],
                            [f"node.name='{entity_name}'"]
                        )
                if image_details:
                    osimage=image_details[0]['osimagename']
                else:
                    status=False
                    ret_msg=f"Invalid request: Push failed for {osimage}. No osimage configured for this node or group?"
                    return status, ret_msg

            request_id = str(time()) + str(randint(1001, 9999)) + str(getpid())
            task_id, text = None, None
            if to_group is True:
                param = f'{entity_name}:{osimage}:{nodry}'
                task_id, text = Queue().add_task_to_queue(task='push_osimage_to_group', param=param,
                                                          subsystem='osimage', request_id=request_id)
            else:
                param = f'{entity_name}:{osimage}:{nodry}'
                task_id, text = Queue().add_task_to_queue(task='push_osimage_to_node', param=param,
                                                          subsystem='osimage', request_id=request_id)
            if not task_id:
                self.logger.info("config_osimage_push cannot get queue_id")
                status=False
                return status, f'Internal error: OS image {osimage} push queuing failed'
            if text != "added":
                # this means we already have an equal request in the queue
                Queue().log_tasks_in_queue(subsystem='osimage')
                Status().add_message(text, "luna", f"similar task with id {task_id} is already queued. its progress is listed here")
                response = f"osimage push for {osimage} already queued"
                status=True
                self.logger.info(f"my response [{response}] [{text}]")
                return status, response, text

            self.logger.info(f"config_osimage_push added task with id {task_id} to queue")
            Queue().log_tasks_in_queue(subsystem='osimage')
            message = f"queued push osimage {osimage} with id {task_id}"
            Status().add_message(request_id, "luna", message)

            next_id = Queue().next_task_in_queue('osimage')
            if task_id == next_id:
                # w're first in the queue. let's wake up mother
                executor = ProcessPoolExecutor(max_workers=1)
                executor.submit(OsImager().osimage_mother_wrapper)
                executor.shutdown(wait=False)
                # OsImager().osimage_mother(request_id)
                # we should check after a few seconds if there is a status update for us.
                # if so, that means mother is taking care of things
            else:
                next_id = Queue().next_parallel_task_in_queue('osimage',osimage,'queued')
                if task_id == next_id:
                    # We're not the first mother running... we only do our own stuff
                    executor = ProcessPoolExecutor(max_workers=1)
                    executor.submit(OsImager().osimage_mother_wrapper, request_id)
                    executor.shutdown(wait=False)
                else:
                    Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
            sleep(1)
            status = Database().get_record(table='status', where=f"request_id = '{request_id}'")
            if status:
                status=True
                response = f"osimage push from {entity_name} to {osimage} queued"
                self.logger.info(f"my response [{response}] [{request_id}]")
                return status, response, request_id
        status=False
        return status, "Invalid request: osimage push request is missing data"


    def pack(self, name=None, request_id=None):
        """
        This method will pack requested osimage. A caller already being polled on a status
        stream hands its id in and the chain writes there, so the EOF that ends that stream
        belongs to this chain; with no id it mints its own, exactly as it always has.
        """
        status=False
        response="unknown state"
        response = {"message": f'Internal error: OS image {name} packing failed. No sign of life of spawned thread'}
        # Antoine
        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        if not image:
            return False, f"OS image {name} does not exist"
        force = False
        # force lets a genuinely-changed image rebuild despite a recent identical request (staleness),
        # but it must never create a second concurrent chain: if this image is already being packed,
        # fall through to the normal dedup so this request attaches to the running pack and streams
        # its progress. Leave 'changed' set in that case so the running chain's result is not mistaken
        # for one that already contains this change - the next pack will rebuild.
        if image and 'changed' in image[0] and image[0]['changed'] \
                and not Queue().tasks_in_queue(subsystem='osimage', subitem=name, exactmatch=True):
            force=True
            where = [{"column": "name", "value": name}]
            row = [{"column": "changed", "value": '0'}]
            Database().update('osimage', row, where)
        supplied = request_id
        request_id = request_id or str(time()) + str(randint(1001, 9999)) + str(getpid())
        queue_id, queue_response = Queue().add_task_to_queue(task='pack_n_build_osimage', param=name,
                                                             subsystem='osimage', request_id=request_id, force=force)
        if not queue_id:
            self.logger.info("config_osimage_pack cannot get queue_id")
            status=False
            return status, f'Internal error: OS image {name} pack queuing failed'
        if queue_response != "added":
            # this means we already have an equal request in the queue
            Queue().log_tasks_in_queue(subsystem='osimage')
            Status().add_message(queue_response, "luna", f"similar task with id {queue_id} is already queued. its progress is listed here")
            if supplied and supplied != queue_response:
                # the caller is being polled on its own stream and the deduped chain writes to a
                # different one, so nothing will ever write here again. say where to look and end
                # it, or the operator polls for ever.
                Status().add_message(supplied, "luna", f"a similar task is already queued. its progress is listed under {queue_response}")
                Status().add_message(supplied, "luna", "EOF")
            response = f"osimage pack for {name} already queued"
            self.logger.info(f"my response [{response}] [{queue_response}]")
            status=True
            return status, response, queue_response

        self.logger.info(f"config_osimage_pack added task with id {queue_id} to queue")
        Queue().log_tasks_in_queue(subsystem='osimage')
        message = f"queued pack osimage {name} with id {queue_id}"
        Status().add_message(request_id, "luna", message)

        next_id = Queue().next_task_in_queue('osimage')
        if queue_id == next_id:
            # w're first in the queue. let's wake up mother
            executor = ProcessPoolExecutor(max_workers=1)
            executor.submit(OsImager().osimage_mother_wrapper)
            executor.shutdown(wait=False)
            # OsImager().osimage_mother(request_id)
            # we should check after a few seconds if there is a status update for us.
            # if so, that means mother is taking care of things
        else:
            next_id = Queue().next_parallel_task_in_queue('osimage',name,'queued')
            if queue_id == next_id:
                # We're not the first mother running... we only do our own stuff
                executor = ProcessPoolExecutor(max_workers=1)
                executor.submit(OsImager().osimage_mother_wrapper, request_id)
                executor.shutdown(wait=False)
            else:
                Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
        sleep(1)
        status = Database().get_record(table='status', where=f"request_id = '{request_id}'")
        if status:
            status=True
            response = f"osimage pack for {name} queued"
            self.logger.info(f"my response [{response}] [{request_id}]")
            return status, response, request_id
        return status, response


    def pack_in_queue(self, name=None):
        """
        This method will answer the request id and queue status of the image's own pack while it is
        in the queue, whether scheduled or running: the task the boot pause also counts as a pack.
        A grab, clone or create reaches that task on its own request id, and is answered from then on.
        Before that, a create of the image answers, until its pack is in the queue. The status is the
        queue row's own (queued, in progress, parked, stuck), whether the row is the pack or the create.
        Both None means no pack or create is queued for this image, not that nothing is happening anywhere.
        """
        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        if not image:
            return False, f"OS image {name} does not exist"
        task = Queue().tasks_in_queue(subsystem='osimage', task='pack_n_build_osimage', subitem=name, details=True) or {}
        if not task:
            task = Queue().tasks_in_queue(subsystem='osimage', task='create_osimage', subitem=name, details=True) or {}
        return True, {'request_id': task.get('request_id'), 'status': task.get('status')}


    # how long a cancelled worker gets to stop on SIGTERM before it is killed
    CANCEL_GRACE_SECONDS = 5

    def cancel_create(self, name=None):
        """
        Stop a create that a builder took and is still building: the create plugin knows the
        builder. The builder ends the stream itself, so nothing is written to it here. A plugin
        without a cancel method is one written before cancel existed, and holds no build.
        """
        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        if image:
            # resolved as create_osimage resolves it, so cancel reaches the plugin that took the build
            distribution = str(image[0]['distribution'] or 'redhat').lower()
            osrelease = str(image[0]['osrelease'] or '')
            plugin = Helper().plugin_load(self.osimage_plugins, 'osimage/operations/create',
                                          [name, distribution, osrelease])
            cancel = getattr(plugin(), 'cancel', None)
            if cancel:
                return cancel(name=name)
        return False, f"no builder holds a build of osimage {name}"


    def cancel_pack(self, name=None):
        """
        Cancel an in-flight pack for an image: stop the owning worker's (isolated) process group so
        its dracut/tar children die with it, then abort the chain - EOF the waiting client and remove
        its tasks. The signal only ever reaches a worker positively identified by its stamped pid and
        start-time; a reused or vital pid is refused by Helper().safe_kill_worker. Local and transient,
        so it is not replicated.
        """
        tasks = Database().get_record(table='queue',
            where=f"subsystem='osimage' AND status='in progress' AND param='{name}' AND owner_pid IS NOT NULL AND owner_pid != ''")
        if not tasks:
            return False, f"no active pack found for osimage {name}"
        owner_pid = tasks[0]['owner_pid']
        owner_started = tasks[0].get('owner_started')
        request_id = tasks[0]['request_id']
        chain_tasks = Database().get_record(table='queue', where=f"request_id='{request_id}'")
        self.logger.warning(f"cancel_pack: cancelling osimage {name} chain {request_id} "
                            f"(worker pid {owner_pid}); {len(chain_tasks or [])} task(s) to clear")
        # SIGTERM lets a cooperative worker clean up. If SIGKILL is needed, daemon core
        # removes every mount below the image without relying on the selected plugin.
        signalled = Helper().safe_kill_worker(owner_pid, owner_started, signal.SIGTERM)
        deadline = time() + self.CANCEL_GRACE_SECONDS
        while signalled and Helper().pid_alive(owner_pid, owner_started) and time() < deadline:
            sleep(0.2)
        cleanup_failure = None
        if signalled and Helper().pid_alive(owner_pid, owner_started):
            killed = Helper().safe_kill_worker(owner_pid, owner_started, signal.SIGKILL)
            if killed:
                try:
                    cleanup_ok, cleanup_message = OsImager().cleanup_image_mounts(name)
                except Exception as exp:
                    cleanup_ok = False
                    cleanup_message = f"could not inspect or clean image mounts: {exp}"
                if not cleanup_ok:
                    cleanup_failure = cleanup_message
                    self.logger.error(f"cancel_pack: worker {owner_pid} was killed, but "
                                      f"mount cleanup failed: {cleanup_message}")
                else:
                    self.logger.warning(f"cancel_pack: worker {owner_pid} killed after ignoring "
                                        f"SIGTERM; {cleanup_message}")
        self.logger.warning(f"cancel_pack: worker for osimage {name} "
                            f"{'stopped' if signalled else 'was already gone'} (pid {owner_pid})")
        # abort the chain either way - the kill was delivered, or the worker was already gone.
        for chain_task in (chain_tasks or []):
            self.logger.warning(f"  cancel removing queue task {chain_task['id']}: {chain_task['task']} "
                                f"{chain_task.get('param')} [{chain_task['status']}]")
        Status().add_message(request_id=request_id, username_initiator="luna",
                             message=f"pack for osimage {name} cancelled", status=501)
        Status().add_message(request_id=request_id, username_initiator="luna", message="EOF")
        Queue().remove_task_from_queue_by_request_id(request_id)
        detail = "worker stopped" if signalled else "worker already gone"
        self.logger.warning(f"cancel_pack for osimage {name}: {detail} (pid {owner_pid}); "
                            f"chain cleared ({len(chain_tasks or [])} task(s)), client EOF'd")
        if cleanup_failure:
            return False, f"pack worker killed but mount cleanup failed: {cleanup_failure}"
        return True, f"cancelled pack for osimage {name} ({detail})"


    def update_certs(self, name=None):
        """
        This method will refresh the RHSM CA certificates (/etc/rhsm/ca/) inside
        the requested osimage by copying them from the controller. The Satellite/
        Katello and Red Hat CA keys are rotated roughly every 6 months, and a
        stale CA breaks every dnf call inside the image.
        """
        status=False
        response = {"message": f'Internal error: OS image {name} certificate update failed. No sign of life of spawned thread'}
        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        if not image:
            return False, f'OS image {name} does not exist'
        request_id = str(time()) + str(randint(1001, 9999)) + str(getpid())
        queue_id, queue_response = Queue().add_task_to_queue(task='updatecerts_osimage', param=name,
                                                             subsystem='osimage', request_id=request_id)
        if not queue_id:
            self.logger.info("config_osimage_updatecerts cannot get queue_id")
            status=False
            return status, f'Internal error: OS image {name} certificate update queuing failed'
        if queue_response != "added":
            # this means we already have an equal request in the queue
            Queue().log_tasks_in_queue(subsystem='osimage')
            Status().add_message(queue_response, "luna", f"similar task with id {queue_id} is already queued. its progress is listed here")
            response = f"osimage certificate update for {name} already queued"
            self.logger.info(f"my response [{response}] [{queue_response}]")
            status=True
            return status, response, queue_response

        self.logger.info(f"config_osimage_updatecerts added task with id {queue_id} to queue")
        Queue().log_tasks_in_queue(subsystem='osimage')
        message = f"queued update certs osimage {name} with id {queue_id}"
        Status().add_message(request_id, "luna", message)

        next_id = Queue().next_task_in_queue('osimage')
        if queue_id == next_id:
            # we're first in the queue. let's wake up mother
            executor = ProcessPoolExecutor(max_workers=1)
            executor.submit(OsImager().osimage_mother_wrapper)
            executor.shutdown(wait=False)
        else:
            next_id = Queue().next_parallel_task_in_queue('osimage',name,'queued')
            if queue_id == next_id:
                # We're not the first mother running... we only do our own stuff
                executor = ProcessPoolExecutor(max_workers=1)
                executor.submit(OsImager().osimage_mother_wrapper, request_id)
                executor.shutdown(wait=False)
            else:
                Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
        sleep(1)
        status = Database().get_record(table='status', where=f"request_id = '{request_id}'")
        if status:
            status=True
            response = f"osimage certificate update for {name} queued"
            self.logger.info(f"my response [{response}] [{request_id}]")
            return status, response, request_id
        return status, response


    def create_image(self, name=None):
        """
        This method will have the content of the requested osimage built, and packed once
        the build is done. Who builds it is a plugin's decision: ours hands the job to the
        builder beside this controller, a site's copy may build it here and take an hour
        over it. That is why this is a queue entry and not work done in this thread.
        """
        status=False
        response = {"message": f'Internal error: OS image {name} creation failed. No sign of life of spawned thread'}
        image = Database().get_record(table='osimage', where=f"name = '{name}'")
        if not image:
            return False, f'OS image {name} does not exist'
        request_id = str(time()) + str(randint(1001, 9999)) + str(getpid())
        # noeof, because the EOF on this stream is never this task's to write when it succeeds:
        # either the pack chain it queues owns it, or the builder that took the job does.
        queue_id, queue_response = Queue().add_task_to_queue(task='create_osimage', param=name,
                                                             subsystem='osimage', request_id=request_id,
                                                             noeof=True)
        if not queue_id:
            self.logger.info("config_osimage_create cannot get queue_id")
            status=False
            return status, f'Internal error: OS image {name} creation queuing failed'
        if queue_response != "added":
            # this means we already have an equal request in the queue
            Queue().log_tasks_in_queue(subsystem='osimage')
            Status().add_message(queue_response, "luna", f"similar task with id {queue_id} is already queued. its progress is listed here")
            response = f"osimage creation for {name} already queued"
            self.logger.info(f"my response [{response}] [{queue_response}]")
            status=True
            return status, response, queue_response

        self.logger.info(f"config_osimage_create added task with id {queue_id} to queue")
        Queue().log_tasks_in_queue(subsystem='osimage')
        message = f"queued create osimage {name} with id {queue_id}"
        Status().add_message(request_id, "luna", message)

        next_id = Queue().next_task_in_queue('osimage')
        if queue_id == next_id:
            # we're first in the queue. let's wake up mother
            executor = ProcessPoolExecutor(max_workers=1)
            executor.submit(OsImager().osimage_mother_wrapper)
            executor.shutdown(wait=False)
        else:
            next_id = Queue().next_parallel_task_in_queue('osimage',name,'queued')
            if queue_id == next_id:
                # We're not the first mother running... we only do our own stuff
                executor = ProcessPoolExecutor(max_workers=1)
                executor.submit(OsImager().osimage_mother_wrapper, request_id)
                executor.shutdown(wait=False)
            else:
                Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
        sleep(1)
        status = Database().get_record(table='status', where=f"request_id = '{request_id}'")
        if status:
            status=True
            response = f"osimage creation for {name} queued"
            self.logger.info(f"my response [{response}] [{request_id}]")
            return status, response, request_id
        return status, response


    def kernel_is_in_image(self, name=None, image=None, kernelversion=None):
        """
        A registered kernel has to exist in the image tree, or a typo is stored as a fact
        and only the pack, much later, fails. A tree that is not on this controller cannot
        be checked; it is said so, and the registration goes through.
        """
        image_path = image.get('path') or os.path.join(self.image_directory, name)
        if not os.path.isdir(image_path):
            self.logger.warning(f"osimage {name}: tree {image_path} is not on this controller, "
                                f"kernel {kernelversion} registered unchecked")
            return True, ''
        kernels = kernels_in_image(image_path)
        if kernelversion not in kernels:
            listed = ', '.join(kernels) if kernels else 'no kernel at all'
            return False, (f"Invalid request: kernel {kernelversion} is not in osimage {name}, "
                           f"which carries {listed}")
        return True, ''

    def change_kernel(self, name=None, request_data=None):
        """
        This method will change the kernel of an image and pack again that image.
        """
        data = {}
        status=False
        response="Internal error"
        if request_data:
            data = request_data['config']['osimage'][name]
            refusal = self.path_refusal(data)
            if refusal:
                return False, refusal
            bare = False
            if 'bare' in data:
                bare = data['bare']
                bare = Helper().make_bool(bare)
                del data['bare']
            image = Database().get_record(table='osimage', where=f"name = '{name}'")
            if image:
                image_id = image[0]['id']
                osimage_columns = Database().get_columns('osimage')
                column_check = Helper().compare_list(data, osimage_columns)
                if column_check:
                    if data.get('kernelversion'):
                        status, response = self.kernel_is_in_image(name, image[0], data['kernelversion'])
                        if status is False:
                            return status, response
                    where = [{"column": "id", "value": image_id}]
                    row = Helper().make_rows(data)
                    img_id = Database().update('osimage', row, where)
                    if not img_id:
                        status = False
                        return status, "Internal error: Failed updating image"
                    if bare is True:
                        status=True
                        response = f'OS Image {name} Kernel updated'
                        return status, f'OS Image {name} Kernel updated'
                    request_id = str(time()) + str(randint(1001, 9999)) + str(getpid())
                    task_id, text = None,None
                    task_id, text = Queue().add_task_to_queue(task='pack_n_build_osimage', param=name,
                                                              subsystem='osimage', request_id=request_id)
                    if not task_id:
                        self.logger.info("config_osimage_kernel cannot get queue_id")
                        status=False
                        return status, f'Internal error: OS image {name} pack queuing failed'
                    if text != "added":
                        # this means we already have an equal request in the queue
                        Queue().log_tasks_in_queue(subsystem='osimage')
                        Status().add_message(text, "luna", f"similar task with id {task_id} is already queued. its progress is listed here")
                        response = f"osimage pack for {name} already queued"
                        self.logger.info(f"my response [{response}] [{text}]")
                        status=True
                        return status, response, text
                    self.logger.info(f"config_osimage_kernel added task with id {task_id} to queue")
                    Queue().log_tasks_in_queue(subsystem='osimage')
                    message = f"queued pack osimage {name} with id {task_id}"
                    Status().add_message(request_id, "luna", message)
                    next_id = Queue().next_task_in_queue('osimage')
                    if task_id == next_id:
                        # we're first in the queue, let's wake up mother
                        executor = ProcessPoolExecutor(max_workers=1)
                        executor.submit(OsImager().osimage_mother_wrapper)
                        executor.shutdown(wait=False)
                    else:
                        next_id = Queue().next_parallel_task_in_queue('osimage',name,'queued')
                        if task_id == next_id:
                            # there is another mother running so we focus on our own stuff
                            executor = ProcessPoolExecutor(max_workers=1)
                            executor.submit(OsImager().osimage_mother_wrapper, request_id)
                            executor.shutdown(wait=False)
                        else:
                            Status().add_message(request_id, "luna", f"other task with id {next_id} is being processed first. please wait")
                    # we should check after a few seconds if there is a status update for us.
                    # if so, that means mother is taking care of things
                    sleep(1)
                    where = f"request_id = '{request_id}'"
                    status = Database().get_record(table='status', where=where)
                    if status:
                        response = f"osimage pack for {name} queued"
                        status=True
                        return status, response, request_id
                else:
                    response = 'Invalid request: Columns are incorrect'
                    status=False
            else:
                response = f'OS Image {name} does not exist'
                status=False
                return status, response
        else:
            response = 'Invalid request: Did not receive data'
            status=False
        return status, response


    def set_tag(self, name=None, request_data=None):
        """
        This method will change the tag of an image.
        """
        data = {}
        status=False
        response="Internal error"
        if request_data:
            data = request_data['config']['osimage'][name]
            if 'tag' in data:
                image = Database().get_record(table='osimage', where=f"name = '{name}'")
                if image:
                    image_id = image[0]['id']
                    tagname, new_tagid = data['tag'], None
                    if tagname == "":
                        new_tagid = ""
                    else:
                        imagetag = Database().get_record(table='osimagetag', where=f"osimageid = '{image_id}' AND name = '{tagname}'")
                        if imagetag:
                            new_tagid = imagetag[0]['id']
                        if not new_tagid:
                            tag_data = {}
                            tag_data['name'] = tagname
                            tag_data['osimageid'] = image_id
                            tag_data['kernelfile'] = image[0]['kernelfile']
                            tag_data['initrdfile'] = image[0]['initrdfile']
                            tag_data['imagefile'] = image[0]['imagefile']
                            tag_data['kerneloptions'] = image[0]['kerneloptions']
                            tag_row = Helper().make_rows(tag_data)
                            new_tagid = Database().insert('osimagetag', tag_row)
                    if new_tagid is not None:
                        udata={}
                        udata['tagid'] = new_tagid
                        where = [{"column": "id", "value": image_id}]
                        row = Helper().make_rows(udata)
                        res = Database().update('osimage', row, where)
                        if res:
                            response=f"Tag {tagname} updated for OS Image {name}"
                            status=True
                    else:
                        response=f"Internal error: Could not create tag for OS Image {name}"
                        status=False
                else:
                    response=f"OS Image {name} does not exist"
                    status=False
            else:
                response="Invalid request: Required field 'tag' not supplied"
                status=False
        else:
            response = 'Invalid request: Did not receive data'
            status=False
        return status, response

