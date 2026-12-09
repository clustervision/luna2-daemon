#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
The repository ships luna.ini and gunicorn.py as examples, never under their live names.

daemon/config/ is where an installation keeps its own luna.ini and gunicorn.py, and
whatever the package carries there under those names replaces them on an update.
"""

import configparser
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG = os.path.join(ROOT, 'daemon', 'config')

LIVE = {'luna.ini', 'gunicorn.py'}
EXAMPLES = {name + '.example' for name in LIVE}


def test_no_file_is_shipped_under_a_live_name():
    shipped = set(os.listdir(CONFIG))
    assert shipped & LIVE == set(), ('daemon/config/ carries a file an installation '
                                     'writes itself; ship it as <name>.example')


def test_every_live_file_has_its_example():
    shipped = set(os.listdir(CONFIG))
    assert EXAMPLES - shipped == set()


def test_luna_ini_example_is_a_readable_ini():
    parser = configparser.RawConfigParser()
    read = parser.read(os.path.join(CONFIG, 'luna.ini.example'), encoding='utf-8')
    assert read != [], 'luna.ini.example is missing'
    assert parser.has_option('API', 'ENDPOINT')
