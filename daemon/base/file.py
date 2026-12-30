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
This endpoint is serving files. The location is defined in the configuration file,
see luna2.ini
"""

__author__      = "Sumit Sharma"
__copyright__   = "Copyright 2025, Luna2 Project"
__license__     = "GPL"
__version__     = "2.2"
__maintainer__  = "Sumit Sharma"
__email__       = "sumit.sharma@clustervision.com"
__status__      = "Development"


from flask import send_file
from base.authentication import Authentication
from common.constant import CONSTANT
from utils.log import Log
from utils.files import Files
from utils.database import Database


class File():
    """
    This class is responsible to provide files.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()


    def get_files_list(self):
        """
        This method will provide the list of all available tar files under the files directory.
        """
        status=False
        filelist = Files().list_files()
        if filelist:
            self.logger.info(f'Available tars {CONSTANT["FILES"]["IMAGE_FILES"]} are {filelist}.')
            response = filelist
            status=True
        else:
            response = f'No tar file is present in {CONSTANT["FILES"]["IMAGE_FILES"]}.'
            self.logger.error(response)
            status=False
        return status, response


    def get_file(self, filename=None, request_headers=None, request_ip=None):
        """
        This method will provide the requested file.
        """
        # request_ip serves no other purpose other than just update the status table....
        response = "Internal error"
        status, reason = Authentication().file_access(filename, request_headers)
        if status is False:
            return status, f'Authentication error: {reason}'

        self.logger.debug(f'Request for file: {filename} from IP Address: {request_ip}')
        filepath = Files().check_file(filename)
        if filepath:
            self.logger.info(f'File Path is {filepath}.')
            status=True
            return status, send_file(filepath, as_attachment=True)
        else:
            self.logger.error(f'File {filename} is not present in {CONSTANT["FILES"]["IMAGE_FILES"]}')
            status=False
            return status, f'Service unavailable: {filename} is not present in {CONSTANT["FILES"]["IMAGE_FILES"]}'
        return status, response
