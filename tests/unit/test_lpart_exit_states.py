#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
lpart's exit class decides whether a node retries or parks. The state the installer
reports has to say the same, or `luna node show` hides why a node stopped.

Runs the template's own lpart_phase against a stub lpart-node-installer, so the
mapping is checked as bash executes it, not as the template reads.
"""

import os
import re
import shutil
import subprocess

import pytest

TEMPLATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'daemon', 'templates', 'templ_install_lpart.cfg')

# (lpart exit code, marker left in runtime/, state reported after install.lpart.part)
CASES = [
    (0, None, None),
    (0, 'sanitize.done', 'install.sanitized'),
    (1, None, 'install.error'),
    (2, None, 'install.refused'),
    (2, 'degraded.done', 'install.degraded'),
    (3, None, 'install.fatal'),
]


def _lpart_phase():
    """lpart_phase and the park codes it compares against, as the template has them."""
    with open(TEMPLATE, 'r', encoding='utf-8') as handle:
        body = handle.read()
    match = re.search(r'^function lpart_phase \{\n.*?^\}\n', body, re.M | re.S)
    assert match, 'lpart_phase is not where this test expects it'
    codes = re.findall(r'^LUNA_[A-Z]+_RC=[0-9]+$', body, re.M)
    assert len(codes) == 2, codes
    return '\n'.join(codes) + '\n' + match.group(0)


@pytest.mark.parametrize('code, marker, state', CASES)
def test_an_lpart_stop_reports_its_class(tmp_path, code, marker, state):
    if shutil.which('bash') is None:
        pytest.skip('bash not available')
    install = tmp_path / 'install_files'
    (install / 'runtime').mkdir(parents=True)
    if marker:
        (install / 'runtime' / marker).write_text('')
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    stub = bindir / 'lpart-node-installer'
    stub.write_text(f'#!/bin/sh\nexit {code}\n')
    stub.chmod(0o755)
    states = tmp_path / 'states'
    script = ('update_status() { echo "$1" >> "$STATES"; }\nLPART_FALLBACK=0\n'
              + _lpart_phase().replace('/tmp/install_files', str(install))
              + 'lpart_phase part\n')
    run = subprocess.run(['bash', '-c', script], capture_output=True, timeout=30,
                         env={'PATH': f'{bindir}:/usr/bin:/bin', 'STATES': str(states)})
    reported = states.read_text().split() if states.exists() else []
    assert run.returncode == code, run.stderr.decode('utf-8', 'replace')
    assert reported == ['install.lpart.part'] + ([state] if state else []), reported


CODE = 'missing-bios-boot-partition'
REFUSED = '{"monitor": { "status": { "node001": { "state": "install.refused" } } } }'
REFUSED_WITH_CODE = REFUSED.replace(' } } } }', f', "status": "{CODE}"' + ' } } } }')
FAILURE = f'stage: bootloader\nreason: {CODE}: the layout has no BIOS boot partition\nstderr:\n  x: safety_refusal={CODE} the\n'
# (lpart exit code, marker in runtime/, last-failure.txt as lpart left it, the body posted for it)
POSTS = [
    (2, None, None, REFUSED),
    (2, None, 'stage: bootloader\nreason: lpart-bootloader-finalise exited 2\n', REFUSED),
    (2, None, 'stage: x\nreason: Upper-Case: no code\n', REFUSED),
    (2, None, 'stage: x\nreason: a", "state": "install.booted: quoted\n', REFUSED),
    (2, None, 'stage: x\nreason: $(touch owned): expanded\n', REFUSED),
    (2, None, 'stage: x\nreason: no code\nstderr:\nreason: late-line: not the reason line\n', REFUSED),
    (2, 'degraded.done', FAILURE, REFUSED.replace('refused', 'degraded')),
    (3, None, FAILURE, REFUSED.replace('refused', 'fatal')),
    (1, None, FAILURE, REFUSED.replace('refused', 'error')),
    (2, None, FAILURE, REFUSED_WITH_CODE),
]


def _bodies(tmp_path, template, calls, code=0, stubs=()):
    """What the calls post through the template's own update_status, as curl is handed it."""
    with open(template, 'r', encoding='utf-8') as handle:
        update_status = re.search(r'^function update_status \{\n.*?^\}\n', handle.read(), re.M | re.S).group(0)
    bindir, posted = tmp_path / 'bin', tmp_path / 'posted'
    bindir.mkdir(parents=True)
    for name, body in (('curl', 'while [ $# -gt 1 ]; do [ "$1" = -d ] && echo "$2" >> "$POSTED"; shift; done'), *stubs):
        (bindir / name).write_text(f'#!/bin/sh\n{body}\n')
        (bindir / name).chmod(0o755)
    run = subprocess.run(['bash', '-c', update_status.replace('{{ NODE_NAME }}', 'node001') + calls],
                         capture_output=True, timeout=30, cwd=tmp_path,
                         env={'PATH': f'{bindir}:/usr/bin:/bin', 'POSTED': str(posted)})
    assert run.returncode == code and not (tmp_path / 'owned').exists(), run.stderr.decode('utf-8', 'replace')
    return posted.read_text().splitlines()


def _posted(tmp_path, phase, code, marker, failure):
    """What lpart_phase posts when lpart stops with this exit code, marker and failure file."""
    install = tmp_path / 'install_files'
    for directory in (install / 'runtime', install / 'logs'):
        directory.mkdir(parents=True)
    if marker:
        (install / 'runtime' / marker).write_text('')
    if failure:
        (install / 'logs' / 'last-failure.txt').write_text(failure)
    calls = 'LPART_FALLBACK=0\n' + _lpart_phase().replace('/tmp/install_files', str(install)) + f'lpart_phase {phase}\n'
    return _bodies(tmp_path, TEMPLATE, calls, code, [('lpart-node-installer', f'exit {code}')])


@pytest.mark.skipif(not shutil.which('bash'), reason='needs bash')
@pytest.mark.parametrize('phase', ['pre', 'part', 'post'])
def test_a_refusal_carries_lparts_code_and_nothing_else_does(tmp_path, phase):
    """Only a code of [a-z0-9-] on the reason line is sent; any other post is as it was, byte for byte."""
    running = REFUSED.replace('refused', f'lpart.{phase}')
    for number, (code, marker, failure, body) in enumerate(POSTS):
        assert _posted(tmp_path / str(number), phase, code, marker, failure) == [running, body], failure


@pytest.mark.skipif(not shutil.which('bash'), reason='needs bash')
@pytest.mark.parametrize('template', ['templ_install.cfg', 'templ_install_lpart.cfg'])
def test_every_call_without_a_reason_posts_what_it_always_did(tmp_path, template):
    """update_status takes a reason; each call in the template has none, or an empty one, and posts the old body."""
    path = os.path.join(os.path.dirname(TEMPLATE), template)
    with open(path, 'r', encoding='utf-8') as handle:
        calls = re.findall(r'^ *update_status (.*)$', handle.read(), re.M)
    states = [re.fullmatch(r'"(install\.[a-zA-Z_.${}]+)"( "\$LUNAREASON")?', call) for call in calls]
    assert len(calls) > 10 and all(states), calls
    states = [state.group(1) for state in states]
    script = ''.join(f"update_status '{state}'\nupdate_status '{state}' ''\n" for state in states)
    as_before = [REFUSED.replace('install.refused', state) for state in states for _ in range(2)]
    assert _bodies(tmp_path, path, script + f'update_status install.refused {CODE}\n') == as_before + [REFUSED_WITH_CODE]
