#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
TRIX-1128: the IPMI event log keeps one entry per line.

The daemon turns the line ends of a listed log into the ;; separators its clients
split on, so a plugin that returns the log as one run of text leaves them with
nothing to split.
"""

import pytest

SEL = (b'   1 | 08/28/2026 | 12:15:29 | Processor CPU0_Status | Presence detected | Asserted\n'
       b'   2 | 08/28/2026 | 12:15:37 | Power Supply PS1_Status | Presence detected | Asserted\n')


@pytest.fixture
def plugin(monkeypatch):
    from plugins.control.default import Plugin
    import utils.helper as helper_module
    answer = {'output': SEL}
    monkeypatch.setattr(helper_module.Helper, 'runcommand',
                        lambda self, c, r=False, t=7200: ([answer['output']], 0))
    instance = Plugin()
    instance.answer = answer
    return instance


def test_a_listed_log_keeps_its_entries_apart(plugin):
    status, response = plugin.sel_list(device='10.148.0.1', username='admin', password='secret')
    assert status is True
    entries = [entry for entry in response.split('\n') if entry]
    assert len(entries) == 2
    assert entries[0].endswith('| presence detected | asserted')
    assert entries[1].startswith('   2 |')


def test_a_power_status_is_still_a_single_word(plugin):
    plugin.answer['output'] = b'Chassis Power is on\n'
    assert plugin.power_status(device='10.148.0.1', username='admin', password='secret') == (True, 'on')
