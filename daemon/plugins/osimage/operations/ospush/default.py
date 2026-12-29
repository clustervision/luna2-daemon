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
This Is the default OS Push plugin, which takes care of pushing an image to a node

"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

import glob
import shlex
import subprocess

from utils.log import Log
from utils.helper import Helper

#import random
#from time import sleep

class Plugin():
    """
    Class for grabbing a life filesystem
    """
    """
    This plugin class requires 1 mandatory method:
    -- push
    """

    def __init__(self):
        self.logger = Log.get_logger()
        self.output = '/tmp/ospush.out'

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

    def sources(self, image_path, below):
        """
        What a shell made of a source with a wildcard: the matches, or the pattern
        itself when nothing matches, so rsync names what is missing.
        """
        return sorted(glob.glob(glob.escape(image_path) + below)) or [image_path + below]

    def push(self,osimage,image_path,node,grab_filesystems=[],grab_exclude=[],nodry=False):
        # let's build the rsync command line parameters
        # a filter written for the shell that used to read it keeps its meaning
        try:
            excludes=[f"--exclude={Helper().unquoted(ex)}" for ex in grab_exclude]
            grab_filesystems=[Helper().unquoted(grab) for grab in grab_filesystems]
        except ValueError as error:
            return False,f"{error} in the filters {grab_filesystems} {grab_exclude}"
        dry = [] if nodry is True else ['-n'] # nodry is True means it's for real

        self.logger.debug(f"excludes = {excludes}, grab_filesystems = {grab_filesystems}, grab_exclude = {grab_exclude}")
        exit_code,message=1,None
        if len(grab_filesystems)>0:
            Helper().runcommand(f"truncate -s 0 '{self.output}'")
            exit_code=0
            for grab in grab_filesystems:
                if exit_code == 0:
                    # /.{grab} anchors the exclude patterns at image_path regardless of how
                    # grab is written; no --delete-after on purpose, a push must not remove node-local state
                    message,exit_code = self.rsync(['-aHvR'] + dry + ['--numeric-ids', '--one-file-system'] + excludes
                                                   + self.sources(image_path, f"/.{grab}") + [f"{node}:/"], 'a')
                    self.logger.debug(f"exit_code = {exit_code}")
        else:
            message,exit_code = self.rsync(['-aHv'] + dry + ['--numeric-ids', '--delete-after'] + excludes
                                           + self.sources(image_path, "/*") + [f"{node}:/"], 'w')

        if exit_code != 0:
            if len(message) > 0:
                message=message[1]
            return False, f"{message}. See {self.output} for details"

        return True, f"Success. See {self.output} for details"
