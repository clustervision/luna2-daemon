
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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Plugin Class ::  Default OS Image filesystem related plugin. Supports any generic filesystem
"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import os
import re
import shlex
from utils.log import Log
from utils.helper import Helper


class Plugin():
    """
    Class for operating with osimages records.
    """

    def __init__(self):
        """
        three defined methods are mandatory:
        - clone
        - getpath
        - extract
        """
        self.logger = Log.get_logger()

    # ---------------------------------------------------------------------------

    def clone(self, source=None, destination=None):
        """
        Method that does the actual copy task
        """
        if (not destination) or (not source):
            return False,"source/destination not provided"
        command=f"tar -C {shlex.quote(source)}/ --one-file-system --exclude=/proc/* --exclude=/sys/* --xattrs --acls --selinux -cf - . | (cd {shlex.quote(destination)}/ && tar --xattrs --xattrs-include='*' --acls --selinux -xf -)"
        mesg,exit_code = Helper().runcommand(command,True,3600)
        if exit_code == 0:
            return True, "Success"
        return False,mesg

    # ---------------------------------------------------------------------------

    def getpath(self, image_directory=None, osimage=None, tag=None):
        if tag:
            self.logger.info(f"default plugin: Filesystem tag {tag} requested for {osimage} returning {image_directory}/{osimage}")
            #return True,image_directory+'/'+osimage+'@'+tag
        return True,image_directory+'/'+osimage

    # ---------------------------------------------------------------------------

    def sync(self,remote_host=None, remote_image_directory=None, osimage=None, local_image_directory=None):
        """
        Method to sync image data from remote host to local.
        Requires ssh trust between controllers.
        This segment is no being used but kept in place for possible future use.
        """
        if remote_host and remote_image_directory and osimage and local_image_directory:
            command=f"mkdir -p {local_image_directory}"
            message,exit_code = Helper().runcommand(command,True,60)
            command=f"rsync -aHv --numeric-ids --one-file-system --delete-after --exclude=/proc/ --exclude=/dev/ --exclude=/sys/ {remote_host}:{remote_image_directory}/* {local_image_directory}/ > /tmp/syncimage.out"
            self.logger.info(command)
            message,exit_code = Helper().runcommand(command,True,3600)
            self.logger.debug(f"exit_code = {exit_code}")
            if exit_code != 0:
                if len(message) > 0:
                    message=message[1]
                return False,f"{message}"
            return True, "Success"
        else:
            return False, "missing information to handle request"

    # ---------------------------------------------------------------------------

    def extract(self, image_path=None, files_path=None, image_file=None, tmp_directory=None):
        """
        Method to extract image file to local image path.
        Typically called after HA master triggers sync cycle.
        Tad slower but doesn't require ssh trust between controllers.
        """
        if image_path and files_path and image_file:
            if not os.path.exists('/usr/bin/tar'):
                return False, "/usr/bin/tar does not exist. please install tar"
            exit_code=0
            tmp_dir=tmp_directory or '/tmp'
            if not os.path.exists(f"{tmp_dir}/{image_file}.dir"):
                os.makedirs(f"{tmp_dir}/{image_file}.dir")
            if os.path.exists(f"{tmp_dir}/{image_file}.dir"):
                # quoted once: each is one word to the shell, whatever it holds
                unpack_dir=shlex.quote(f"{tmp_dir}/{image_file}.dir")
                archive=shlex.quote(f"{files_path}/{image_file}")
                unpack=f"cd {unpack_dir} && tar --xattrs --xattrs-include='*' --acls --selinux -xf {archive}"
                regex=re.compile(r"^.+\.bz(ip)?2$")
                if regex.match(image_file) and os.path.exists('/usr/bin/lbzip2'):
                    unpack=f"cd {unpack_dir} && lbzip2 -dc < {archive} | tar --xattrs --xattrs-include='*' --acls --selinux -xf -"
                self.logger.info(unpack)
                message,exit_code = Helper().runcommand(unpack,True,600)
                self.logger.debug(f"exit_code: {exit_code}, message: {message[:2000]}...")
                if exit_code == 0:
                    sync,plain=[f"rsync {flags} --numeric-ids --delete-after --exclude=/proc/ --exclude=/dev/ --exclude=/sys/ {unpack_dir}/* {shlex.quote(image_path)}/ > /tmp/extract.out" for flags in ('-aHAXv','-aHv')]
                    self.logger.info(sync)
                    message,exit_code = Helper().runcommand(sync,True,3600)
                    if exit_code == 23:
                        # the image path may not hold ACLs or xattrs: copy as before and say so
                        self.logger.info(plain)
                        message,exit_code = Helper().runcommand(plain,True,3600)
                        if exit_code == 0:
                            self.logger.warning(f"{image_path} does not hold ACLs or extended attributes; unpacked without them")
                    if exit_code != 0:
                        self.logger.error(f"exit_code: {exit_code}, message: {message[:200]}...")
                else:
                    self.logger.error(f"exit_code: {exit_code}, message: {message[:200]}...")
                # always cleanup to save space
                cleanup=f"rm -rf {unpack_dir}"
                Helper().runcommand(cleanup,True,3600)
                if exit_code == 0:
                    return True, "Success"
                return False, message
            else:
                return False, "temporary extraction path could not be created"
        else:
            return False, "missing information to handle request"

