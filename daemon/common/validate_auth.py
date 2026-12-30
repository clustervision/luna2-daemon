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
This File is a wrapper for the TOKEN verification.
Correct Token Should be supplied to access any Luna POST API.
If Get API Has the Token, it will get the access to fetch more data.

"""

__author__      = "Sumit Sharma"
__copyright__   = "Copyright 2025, Luna2 Project"
__license__     = "GPL"
__version__     = "2.2"
__maintainer__  = "Sumit Sharma"
__email__       = "sumit.sharma@clustervision.com"
__status__      = "Development"

import re
from functools import wraps
from flask import request, json, g
import jwt
from utils.log import Log
from common.constant import CONSTANT
from base.authentication import POST_BOOT_AUDIENCE
from common.route_grammar import requirement, GrammarError
from common.validate_input import REG_EXP
from utils.access import Access
from utils.audit import Audit

LOGGER = Log.get_logger()


def token_required(function=None, *, requires=None):
    """
    Input - Token; optionally what the route requires, when the path grammar would
            read it wrong: a kind such as 'rootus', or an (entity, bit) pair.
    Process - After validate the Token, Return the arguments
    and keyword arguments Of The API.
    Output - Success or Failure.
    """
    def wrap(function):
        @wraps(function)
        def decorator(*args, **kwargs):
            token = None
            if 'x-access-tokens' in request.headers:
                token = request.headers['x-access-tokens']
            if not token:
                LOGGER.error('A valid token is missing. None supplied')
                response = {'message': 'A valid token is missing'}
                code = 401
                _audit('refused', code, response['message'])
                return json.dumps(response), code
            try:
                claims = jwt.decode(token, CONSTANT['API']['SECRET_KEY'], algorithms=['HS256']) ## Decoding Token
            except jwt.exceptions.DecodeError:
                LOGGER.error('Token is invalid. Cannot decode')
                response = {'message': 'Token is invalid'}
                code = 401
                _audit('refused', code, response['message'])
                return json.dumps(response), code
            except Exception as exp:
                LOGGER.error(f'Token is invalid. {exp}')
                response = {'message': 'Token is invalid'}
                code = 401
                _audit('refused', code, response['message'])
                return json.dumps(response), code
            if claims.get('scope') == 'provision':
                LOGGER.error('Provision-scoped token rejected on a protected endpoint')
                response = {'message': 'Token is not permitted for this endpoint'}
                _audit('refused', 403, response['message'])
                return json.dumps(response), 403
            g.userid = claims.get('id')
            g.requirement = _requirement(kwargs, requires)
            refused = _refused()
            if refused:
                return refused
            # the view may edit the parsed body in place; the trail records what was sent
            g.sent = (_changed(), _verb_value())
            return _audited(function(**kwargs))
        decorator.requires = requires
        return decorator
    return wrap(function) if function is not None else wrap


VERB_FIELDS = {'_chmod': ('access', 'accessmode'), '_chgrp': ('usergroups', 'namelist'), '_chown': ('owners', 'namelist')}


def _audit(outcome, code, detail=None):
    """
    One line in the trail for this call: who, what, which object, what came of it. The
    caller record is what the check already read; a token whose user is gone carries
    only the id. Never the body.
    """
    caller = getattr(g, 'caller', None) or {}
    requirement = getattr(g, 'requirement', None)
    if requirement and requirement.get('entity') == 'usergroupmap' and not requirement.get('name'):
        requirement = dict(requirement, name=_map_entry())
    changed, value = getattr(g, 'sent', None) or (_changed(), _verb_value())
    Audit().record(userid=getattr(g, 'userid', None), username=caller.get('username'), source=caller.get('source'),
                   method=request.method, path=request.path, requirement=requirement,
                   outcome=outcome, code=code, detail=detail, changed=changed, value=value)


def _map_entry():
    """
    A map entry has no name in its path: its key is source and external_group in the body.
    A directory group name is not input-filtered, so the key is written only when it holds
    no quote and no control character, so a body cannot write a line of its own; else ?.
    """
    try:
        body = request.get_json(force=True, silent=True)['config']['usergroupmap']
        key = f"{body['source']}:{body['external_group']}"
    except (KeyError, TypeError, AttributeError):
        return None
    return key if re.fullmatch(r'[^\x00-\x1f\x7f"]{1,256}', key) else '?'


def _object_body():
    """
    What the request body holds for its object, config.<segment>.<name>, or None.
    """
    try:
        found = next(iter(request.get_json(force=True, silent=True)['config'].values()))
        name = (request.view_args or {}).get('name') or (request.view_args or {}).get('objectname')
        found = found[name] if name else found
    except (KeyError, TypeError, AttributeError, StopIteration):
        return None
    return found if isinstance(found, dict) else None


def _changed():
    """
    The names of the fields the request body sets on its object, for the trail. Names only,
    never a value. A name that is not a plain word is written as ?, so a body cannot write
    into the trail.
    """
    found = _object_body()
    if not found:
        return None
    return sorted(key if re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', str(key)) else '?' for key in found)


def _verb_value():
    """
    What chmod, chgrp or chown was asked to set, for the trail: who was given what is the
    question a trail is read for, and none of it is a secret. Written as the caller sent it,
    and only when it is what the input filter accepts for that field; otherwise as ?.
    """
    rule = request.url_rule.rule if request.url_rule else ''
    field, pattern = VERB_FIELDS.get(rule.rstrip('/').split('/')[-1], (None, None))
    found = _object_body()
    if not field or not found or field not in found:
        return None
    value = found[field]
    if pattern == 'namelist' and isinstance(value, list) and all(isinstance(item, str) for item in value):
        # the CLI sends a comma-separated list as a JSON list; it is written the way a string would be
        value = ', '.join(value)
    return value if isinstance(value, str) and re.match(REG_EXP[pattern]['regexp'], value) else '?'


def _audited(response):
    """
    An allowed call that changes state is recorded after the view answered, with the code
    it answered, so a write the base class refused is on record as such.
    """
    if Audit.state_changing(request.method, request.url_rule.rule if request.url_rule else None,
                            (request.view_args or {}).get('action')):
        code = int(response[1] if isinstance(response, tuple) and len(response) > 1 else 200)
        # a view or base class that says no after the gate let the call through is still a
        # refusal: the generic access verbs and the create rules answer their own 403 and 404
        outcome = 'allowed' if code < 400 else ('refused' if code in (401, 403, 404) else 'failed')
        _audit(outcome, code, _message_of(response) if code >= 400 else None)
    return response


def _message_of(response):
    """
    The message a view answered with, for the trail; None when there is none to read.
    """
    body = response[0] if isinstance(response, tuple) else response
    try:
        parsed = json.loads(body) if isinstance(body, (str, bytes)) else body
        return parsed.get('message') if isinstance(parsed, dict) else None
    except (ValueError, AttributeError):
        return None


def _refused():
    """
    The bit check on what the route requires. None when the caller may proceed, else the
    response to answer with: 404 for an object the caller may not see, 403 for a bit it
    lacks, both with the reason.
    """
    allowed, code, message = Access().check(g.userid, g.requirement)
    if allowed:
        return None
    LOGGER.warning(f'refused: user {g.userid} {request.method} {request.path}: {message}')
    _audit('refused', code, message)
    return json.dumps({'message': message}), code


def _requirement(kwargs, requires=None):
    """
    What this route asks of which object: what it declared, else the grammar. A route
    neither can place is logged and carries no requirement; the derived test keeps that
    from reaching a shipped route.
    """
    try:
        return requirement(request.url_rule.rule, request.method, kwargs, requires)
    except GrammarError as exp:
        LOGGER.error(f'route without a requirement: {exp}')
        return None


def _post_boot_report(token, node):
    """
    Whether this is the post-boot token of this node, reporting install.booted and nothing
    else. Any other token, a provision token included, is no and goes the usual way.
    """
    try:
        claims = jwt.decode(token, CONSTANT['API']['SECRET_KEY'], algorithms=['HS256'], audience=POST_BOOT_AUDIENCE)
        return bool(node) and claims.get('node') == node and (
            request.get_json(silent=True) == {'monitor': {'status': {node: {'state': 'install.booted'}}}})
    except Exception:
        return False


def provision_token_required(function=None, *, node_in_payload=None, only=None, requires=None, post_boot=False):
    """
    Input - Token; optionally node_in_payload, only, and requires as for
            token_required.
    Process - A user token goes through the same access check as in
    token_required. A node-scoped provision token must carry the 'node' claim
    of the node in the request: the node/name path segment by default, or the
    payload field named by node_in_payload where the path names something
    else (an importer, say). `only` restricts a provision token to the named
    values of the route's name segment. Its body may not set the access
    columns, create a node, or name what Access().provision_body refuses.
    With post_boot the route also takes the token post-boot keeps, for its
    own node and the one state it reports.
    Output - Success or Failure.
    """
    def wrap(function):
        @wraps(function)
        def decorator(*args, **kwargs):
            token = None
            if 'x-access-tokens' in request.headers:
                token = request.headers['x-access-tokens']
            if not token:
                LOGGER.error('A valid token is missing. None supplied')
                response = {'message': 'A valid token is missing'}
                return json.dumps(response), 401
            if post_boot and _post_boot_report(token, kwargs.get('node')):
                return function(**kwargs)
            try:
                claims = jwt.decode(token, CONSTANT['API']['SECRET_KEY'], algorithms=['HS256'])
            except jwt.exceptions.DecodeError:
                LOGGER.error('Token is invalid. Cannot decode')
                response = {'message': 'Token is invalid'}
                return json.dumps(response), 401
            except Exception as exp:
                LOGGER.error(f'Token is invalid. {exp}')
                response = {'message': 'Token is invalid'}
                return json.dumps(response), 401
            if claims.get('scope') == 'provision':
                if only is not None and kwargs.get('name') not in only:
                    LOGGER.error(f"Provision token for {claims.get('node')} used on {kwargs.get('name')}")
                    response = {'message': 'Token is not permitted for this endpoint'}
                    return json.dumps(response), 403
                if node_in_payload:
                    # a dict, or a list of dicts, each naming a host; a host may be
                    # given as an FQDN while the token carries the short node name
                    payload = request.get_json(silent=True)
                    entries = payload if isinstance(payload, list) else [payload]
                    targets = [entry.get(node_in_payload) for entry in entries if isinstance(entry, dict)]
                    if not targets or any(not target or str(target).split('.')[0] != claims.get('node')
                                          for target in targets):
                        LOGGER.error(f"Provision token for {claims.get('node')} used for {targets}")
                        response = {'message': 'Token is not valid for this node'}
                        return json.dumps(response), 403
                else:
                    target = kwargs.get('node') or kwargs.get('name')
                    if target and claims.get('node') != target:
                        LOGGER.error(f"Provision token for {claims.get('node')} used on {target}")
                        response = {'message': 'Token is not valid for this node'}
                        return json.dumps(response), 403
            g.userid = claims.get('id')
            g.requirement = _requirement(kwargs, requires)
            if claims.get('scope') != 'provision':
                refused = _refused()
                if refused:
                    return refused
                g.sent = (_changed(), _verb_value())
                return _audited(function(**kwargs))
            # a node reports on itself; who owns it and who may reach it is not the node's to say
            allowed, code, message = Access().provision_body(g.requirement)
            if not allowed:
                LOGGER.error(f"Provision token for {claims.get('node')}: {message}")
                return json.dumps({'message': message}), code
            return function(**kwargs)
        decorator.requires = requires
        return decorator
    return wrap(function) if function is not None else wrap


def agent_check(function):
    """
    This decorator will check if request is coming from tool or other client.
    """
    @wraps(function)
    def cli_check(*args, **kwargs):
        """
        This method will check HTTP_USER_AGENT.
        """
        kwargs['cli'] = False
        if 'HTTP_USER_AGENT' in request.environ:
            if 'Luna2-web' not in request.environ.get('HTTP_USER_AGENT'):
                kwargs['cli'] = True
        return function(**kwargs)
    return cli_check
