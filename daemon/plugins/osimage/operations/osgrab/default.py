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
This Is the default OS Grab plugin, which takes care of grabbing a life filesystem into an image

"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import shlex
import subprocess

from utils.log import Log
from utils.helper import Helper
from utils.kernels import newest_kernel


class Plugin():
    """
    Class for grabbing a life filesystem
    """
    """
    This plugin class requires 1 mandatory method:
    -- grab
    """

    def __init__(self):
        self.logger = Log.get_logger()
        # core names a file of the grab's own here, on the instance and not as a keyword,
        # so a site's plugin with the old grab signature is still called
        self.output = '/tmp/osgrab.out'

    def rsync(self, arguments, mode):
        """
        Run rsync with its output in self.output. Each argument reaches rsync as it is:
        no shell reads the image path or the filters. Returns what runcommand returns.
        """
        command = ['rsync'] + arguments
        self.logger.info(f"{shlex.join(command)} [output to {self.output}]")
        try:
            with open(self.output, mode, encoding='utf-8') as output:
                done = subprocess.run(command, stdout=output, stderr=subprocess.PIPE)
        except OSError as error:
            return (b'', error), 1
        return (b'', done.stderr), done.returncode

    def grab(self,osimage,image_path,node,grab_filesystems=[],grab_exclude=[],nodry=False):

        # let's build the rsync command line parameters
        # a filter written for the shell that used to read it keeps its meaning
        try:
            excludes=[f"--exclude={Helper().unquoted(ex)}" for ex in grab_exclude]
            grab_filesystems=[Helper().unquoted(grab) for grab in grab_filesystems]
        except ValueError as error:
            return False,f"{error} in the filters {grab_filesystems} {grab_exclude}"
        dry = [] if nodry is True else ['-n'] # nodry is True means it's for real
        subprocess.run(['mkdir', '-p', image_path], stderr=subprocess.DEVNULL, check=False)

        self.logger.debug(f"excludes = {excludes}, grab_filesystems = {grab_filesystems}, grab_exclude = {grab_exclude}")
        exit_code,message=1,None
        if len(grab_filesystems)>0:
            Helper().runcommand(f"truncate -s 0 '{self.output}'")
            exit_code=0
            for grab in grab_filesystems:
                if exit_code == 0:
                    message,exit_code = self.rsync(['-aHvR'] + dry + ['--numeric-ids', '--one-file-system', '--delete-after']
                                                   + excludes + [f"{node}:/.{grab}", f"{image_path}/"], 'a')
                    self.logger.debug(f"exit_code = {exit_code}")
        else:
            message,exit_code = self.rsync(['-aHv'] + dry + ['--numeric-ids', '--delete-after']
                                           + excludes + [f"{node}:/*", f"{image_path}/"], 'w')

        if exit_code != 0:
            if len(message) > 0:
                message=message[1]
            return False,f"{message}. See {self.output} for details"

        kernel_version, kernels = newest_kernel(image_path)
        self.logger.debug(f"kernels in {image_path}: {kernels}, registering {kernel_version}")
        message = f"Success. See {self.output} for details"
        if len(kernels) > 1:
            message += (f"; the image carries {len(kernels)} kernels ({', '.join(kernels)}), "
                        f"the newest, {kernel_version}, is registered")
        if kernel_version:
            return True, message, kernel_version
        return True, message
