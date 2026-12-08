#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This code is part of the TrinityX software suite
# Copyright (C) 2026  ClusterVision Solutions b.v.

"""
What the operator is told when the builder refuses a create.

trixd refuses a create for different reasons under different codes: a name or an
architecture its rules do not build, a build of that name already running, a field that
is missing, a build the system would not start. Each answer names its reason. The create
plugin's message is the only line of it the operator's stream carries, so the reason has
to be in that message and not only in this daemon's log.

The builder here is a real HTTP listener reached through the addon's own requests call,
so the token exchange, the status handling and the plugin are the shipped code.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

# Bodies as trixd shapes them: its own errors carry "message", a field FastAPI refuses
# carries "detail".
REFUSALS = {
    400: ({'message': 'no luna2-client is published for ppc64le'},
          'no luna2-client is published for ppc64le'),
    409: ({'message': 'a build named compute is running'},
          'a build named compute is running'),
    422: ({'detail': [{'type': 'string_type', 'loc': ['body', 'osrelease'],
                       'msg': 'Input should be a valid string', 'input': None}]},
          'osrelease'),
    503: ({'message': 'the build of compute could not be started'},
          'the build of compute could not be started'),
}


class Recorder():
    """A logger that keeps what it was told."""

    def __init__(self):
        self.errors = []

    def error(self, message):
        self.errors.append(str(message))

    def info(self, message):
        pass

    debug = warning = info


@pytest.fixture
def builder(tmp_path, monkeypatch):
    """
    A listener that gives a token and answers a create with the code and body it is set
    to. Where trixd answers and the token it gave are held in module globals for the life
    of the process, so they are reset here.
    """
    import plugins.addons.trixd as addon

    state = {'code': 200, 'body': {}, 'creates': []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            sent = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
            if self.path.endswith('/auth/token'):
                code, body = 200, {'token': 'a-token'}
            else:
                state['creates'].append((self.path, sent))
                code, body = state['code'], state['body']
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    ini = tmp_path / 'trixd.ini'
    ini.write_text(f"[API]\nPROTOCOL = http\nBIND = 127.0.0.1:{server.server_port}\n"
                   f"USERNAME = luna\nPASSWORD = secret\n")
    monkeypatch.setenv('TRIXD_INI', str(ini))
    monkeypatch.setattr(addon, '_resolved', None)
    monkeypatch.setattr(addon, '_token', None)
    monkeypatch.setattr(addon, '_me', lambda: '127.0.0.1')

    state['log'] = Recorder()

    class Logs:
        @staticmethod
        def get_logger():
            return state['log']

    monkeypatch.setattr(addon, 'Log', Logs)
    yield state
    server.shutdown()
    server.server_close()


def _create():
    import plugins.osimage.operations.create.default as plugin_module
    return plugin_module.Plugin().create(
        name='compute', architecture='x86', distribution='redhat', osrelease='9',
        path='/trinity/images/compute', request_id='r7')


def test_the_builder_is_reached_and_an_accepted_create_says_so(builder):
    """The listener is what the plugin talks to: without this the refusals below prove nothing."""
    builder['code'], builder['body'] = 200, {'accepted': True}

    status, message, build_state = _create()

    assert [path for path, _ in builder['creates']] == ['/api/v1/osimage/create']
    assert builder['creates'][0][1]['image'] == 'compute'
    assert status is True and build_state == 'accepted'
    assert 'accepted' in message


@pytest.mark.parametrize('code', sorted(REFUSALS))
def test_a_refused_create_tells_the_operator_why(builder, code):
    """
    The builder's reason is in the message the plugin returns. The create fails either
    way; without the reason the operator has one line that fits every refusal.
    """
    builder['code'], (builder['body'], reason) = code, REFUSALS[code]

    status, message, _build_state = _create()

    assert len(builder['creates']) == 1, 'the builder was never asked'
    assert status is False
    assert any(reason in line for line in builder['log'].errors), \
        'the reason did not reach this daemon at all'
    assert reason in message, f'trixd answered {code} with a reason the operator is not told'


def test_a_field_the_builder_refuses_is_named_with_what_was_wrong(builder):
    """A 422 carries a list, not a line: the operator gets the field and its fault."""
    builder['code'], (builder['body'], _reason) = 422, REFUSALS[422]

    _status, message, _build_state = _create()

    assert message == ('the builder refused the build of osimage compute: '
                       'body.osrelease: Input should be a valid string')


@pytest.mark.parametrize('code, body', [(404, {'detail': 'Not Found'}), (500, {}), (502, [])])
def test_a_refusal_without_a_reason_still_asks_after_the_builder(builder, code, body):
    """
    A trixd without the osimage plugin has no such route and answers 404 with no reason
    of its own. The question about the plugin is the useful line there, so it stays.
    """
    builder['code'], builder['body'] = code, body

    status, message, _build_state = _create()

    assert len(builder['creates']) == 1, 'the builder was never asked'
    assert status is False
    assert 'did not take the build of osimage compute' in message
    assert 'trix-daemon' in message


def test_submit_still_answers_none_to_a_caller_that_asks_for_no_reason(builder):
    """Cancel and a site's own plugin read None as not taken, and pass nothing more."""
    import plugins.addons.trixd as addon
    builder['code'], (builder['body'], _reason) = 409, REFUSALS[409]

    assert addon.submit(path='/osimage/create', payload={'image': 'compute'}) is None
    assert len(builder['creates']) == 1, 'the builder was never asked'
