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
Plugin Class ::  Default Power Control
"""

__author__      = 'Antoine Schonewille'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Antoine Schonewille'
__email__       = 'antoine.schonewille@clustervision.com'
__status__      = 'Development'

from utils.helper import Helper

class Plugin():
    """
    This is default class for power control plugin.
    """

    def __init__(self):
        """
        on, off, reset, status, cycle, identify, no_identify, sel_list, sel_clear,
        boot_bios, boot_status and boot_clear are required methods
        """

    def power_on(self, device=None, username=None, password=None):
        """
        This method will be used for power on.
        """
        try:
            return self.execute(device, 'chassis', 'power on', username, password)
        except Exception as exp:
            return False, f"{exp}"


    def power_off(self, device=None, username=None, password=None):
        """
        This method will be used for power off.
        """
        try:
            return self.execute(device, 'chassis', 'power off', username, password)
        except Exception as exp:
            return False, f"{exp}"


    def power_reset(self, device=None, username=None, password=None):
        """
        This method will be used for power reset.
        """
        try:
            return self.execute(device, 'chassis', 'power reset', username, password)
        except Exception as exp:
            return False, f"{exp}"


    def power_status(self, device=None, username=None, password=None):
        """
        This method will be used to check power status.
        """
        try:
            return self.execute(device, 'chassis', 'power status', username, password)
        except Exception as exp:
            return False, f"{exp}"

    def power_cycle(self, device=None, username=None, password=None):
        """
        This method will be used for power cycle.
        """
        try:
            return self.execute(device, 'chassis', 'power cycle', username, password)
        except Exception as exp:
            return False, f"{exp}"

    def identify(self, device=None, username=None, password=None):
        """
        This method will be used to get identify device.
        """
        try:
            return self.execute(device, 'chassis', 'identify', username, password)
        except Exception as exp:
            return False, f"{exp}"
        return True, "success"

    def no_identify(self, device=None, username=None, password=None):
        """
        This method will be used to get identify device.
        """
        try:
            # ipmitool has no noidentify; an identify interval of 0 switches the LED off
            return self.execute(device, 'chassis', 'identify 0', username, password)
        except Exception as exp:
            return False, f"{exp}"
        return True, "success"

    def sel_clear(self, device=None, username=None, password=None):
        """
        This method will be used to clear sel logs on device.
        """
        try:
            return self.execute(device, 'sel', 'clear', username, password)
        except Exception as exp:
            return False, f"{exp}"
        return True, "success"

    def sel_list(self, device=None, username=None, password=None, newlines=True):
        """
        This method will be used to get sel logs from device.
        """
        try:
            return self.execute(device, 'sel', 'elist', username, password, newlines=newlines)
        except Exception as exp:
            return False, f"{exp}"
        return True, "success"


    def boot_bios(self, device=None, username=None, password=None):
        """
        Boot targets are Redfish only. The IPMI boot flags are not reliable, and a
        reset sent without a confirmed override is an ordinary reboot that reads as
        success, so this refuses rather than tries.
        """
        return False, 'boot targets need Redfish; this node has no redfishsetup or Redfish inventory'

    def boot_status(self, device=None, username=None, password=None):
        return False, 'boot targets need Redfish; this node has no redfishsetup or Redfish inventory'

    def boot_clear(self, device=None, username=None, password=None):
        return False, 'boot targets need Redfish; this node has no redfishsetup or Redfish inventory'

    def execute(self, device=None, subsystem=None, action=None, username=None, password=None, newlines=False):
        """
        This is an private method.
        """
        status = False
        response = ''
        # The cipher suite the board wants, set on this instance by the caller
        # from the node's bmcsetup. 3 (HMAC-SHA1) is what every board has
        # accepted for years and stays the default when nothing is configured;
        # a board in a hardened configuration may require 17 (HMAC-SHA256) and
        # refuse to authenticate on 3, which looks like a wrong password.
        cipher = getattr(self, 'cipher', None)
        cipher = 3 if cipher is None else cipher
        bash_command = f'ipmitool -I lanplus -C{cipher} -U "{username}" -P "{password}" -H "{device}" '
        bash_command += f'{subsystem} {action}'
        # 10s. This runs inline in the API request worker, so it is not just how
        # long we wait for this BMC - it is how long this worker is unavailable
        # to everyone else. Measured on a six-worker daemon: twelve stuck BMC
        # calls took an unrelated /config/node from 0.02s to 17s, tracking this
        # number second for second. Long enough for a healthy BMC, short enough
        # that a dead one is an inconvenience rather than an outage.
        output, exit_code = Helper().runcommand(bash_command, True, 10)
        if output and exit_code == 0:
            response = str(output[0].decode())
            response = response.replace('Chassis Power is ', '')
            response = response.replace('Chassis Power Control: ', '')
            if not newlines:
                response = response.replace('\n', '')
            response = response.lower()
            if not response:
                response = action
            status = True
        else:
            if len(output)>1:
                response = str(output[1].decode())
            response = f"Command execution failed with exit code {exit_code}: {response}"
        return status, response

