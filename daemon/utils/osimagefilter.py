# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.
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
The osimage_filter a new group starts with.

An empty filter means no filter: a sync or auto install converges the disk to
the image and removes everything the image does not carry. The minimum excludes
below keep a healthy disk's own state across that -- the running kernel's NVIDIA
modules, the sssd cache, the machine's logs, mail spool and crontabs.

DEFAULT is the document an operator reads and edits per group or node;
DEFAULT_B64 is how the column stores it. The value is a constant rather than
something assembled at write time because a group create replicates as a
request: both controllers apply their own default, so the two must be identical
byte for byte or the group table hashes apart.
"""

from base64 import b64encode

DEFAULT = """{
  "preserve": [
    ".autofsck",
    "boot/grub2/grub.cfg",
    "lib/modules/*/kernel/drivers/video/nvidia*.ko",
    "usr/lib/modules/*/kernel/drivers/video/nvidia*.ko",
    "var/log/***",
    "var/spool/mail/***",
    "var/lib/logrotate.status",
    "var/lib/systemd/random-seed",
    "var/lib/sss/***",
    "var/spool/cron/***",
    "var/spool/anacron/***"
  ],
  "preserve_empty": ["tmp", "var/tmp", "var/spool/postfix", "home", "scratch", "data", "local"],
  "no_new_files": ["boot/efi", "proc", "sys", "lost+found", ".autorelabel"]
}
"""

DEFAULT_B64 = b64encode(DEFAULT.encode()).decode('ascii')
