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
This File is use for authentication purpose.
"""

__author__      = 'Sumit Sharma'
__copyright__   = 'Copyright 2025, Luna2 Project'
__license__     = 'GPL'
__version__     = '2.2'
__maintainer__  = 'Sumit Sharma'
__email__       = 'sumit.sharma@clustervision.com'
__status__      = 'Development'

import logging
import os
from time import time
from datetime import datetime, timedelta
from re import search, split, sub
from base64 import b64decode
from urllib.parse import unquote_to_bytes
from secrets import token_hex
from jwt import encode, decode, exceptions
from cryptography.hazmat.primitives.asymmetric.ec import ECDSA, SECP256R1, EllipticCurvePublicKey
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import load_der_public_key
from utils.log import Log
from utils.database import Database
from base.user import User
from base.monitor import Monitor
from utils.helper import Helper
from utils.audit import Audit
from common.constant import CONSTANT
from common.validate_input import control_char_re

# Files with these extensions are handed out by the file server only with a token;
# anything else is served to whoever can reach the port, unless it is an OS image:
# the database says what is one, not the name. Kept here, where it is enforced,
# and read by whatever else must agree.
TOKEN_GATED_EXTENSIONS = ('.gz', '.tar', '.bz', '.bz2', '.torrent')

# The audience of the token post-boot keeps on a node's disk. A decode that names no
# audience refuses a token that has one, so only the status route can take it.
POST_BOOT_AUDIENCE = 'luna-post-boot'

# The audience of the challenge a node signs with its TPM key: as above, no decode that
# takes a token takes a challenge. A node has TPM_CHALLENGE_SECONDS to answer one.
TPM_CHALLENGE_AUDIENCE = 'tpm-challenge'
TPM_CHALLENGE_SECONDS = 120

# Why a sign-in is refused, as luna node show gives it: by what was not accepted, or by
# the outcome of the TPM key proof.
SIGN_IN_REFUSED = {
    'value': 'TPM value missing or different',
    'account': 'account or password not accepted',
    'check': 'TPM key check failed, see the controller log',
    'no proof': 'TPM key not proven (no proof)',
    'proof failed': 'TPM key not proven (proof failed)',
    'other key': 'TPM key not proven (other key)',
    'not registered': 'TPM key not proven (not registered)',
}

# How long after a password login its token may be renewed, when [API] RENEW says nothing.
RENEW_DEFAULT = 7*24*60*60


def served_file(uri=None):
    """
    The file below /files the web server serves for a raw request target, read as nginx
    reads it: no query string or fragment, decoded once, slashes merged, dots resolved.
    Output - the name below /files, or None when the target is no file there.
    """
    path = split(r'[?#]', str(uri), maxsplit=1)[0]
    if not path.startswith('/') or search(r'%(?![0-9A-Fa-f]{2})|%00', path):
        return None
    # the header arrives as latin-1: raw bytes and their percent-encoding are one name
    path = unquote_to_bytes(path.encode('latin-1', 'replace')).decode('utf-8', 'replace')
    path = os.path.normpath('/' + path.lstrip('/'))
    return path[len('/files/'):] if path.startswith('/files/') else None


class Authentication():
    """
    This class is responsible to authenticate tokens.
    """

    def __init__(self):
        """
        This constructor will initialize all required variables here.
        """
        self.logger = Log.get_logger()


    def get_token(self, request_data=None):
        """
        This method will provide a PyJWT encoded token.
        """
        status = False
        message, jwt_token = "", ""

        if request_data and 'token' in request_data and 'username' not in request_data:
            return self.renew(request_data['token'])
        if request_data:
            if 'username' in request_data:
                username = request_data['username']
                if 'password' in request_data:
                    password = request_data['password']
                    api_expiry = timedelta(seconds=int(CONSTANT['API']['EXPIRY']))
                    expiry_time = datetime.utcnow() + api_expiry
                    api_key = CONSTANT['API']['SECRET_KEY']
                    if username and password:
                        on_behalf_of = request_data.get('on_behalf_of')
                        if CONSTANT['API']['USERNAME'] != username:
                            self.logger.info(f'Username {username} does not belong to INI.')
                            user_id, message = self.login(username, password)
                            if user_id is not None and on_behalf_of:
                                # the delegate vouched for somebody: the token is that person's
                                user_id, message = self.delegate(user_id, username, on_behalf_of)
                            if user_id is not None:
                                claims = {'id': user_id, 'exp': expiry_time}
                                if not on_behalf_of:
                                    # only a password login can be renewed, and until RENEW after it
                                    claims['auth_time'] = int(time())
                                jwt_token = encode(claims, api_key, 'HS256')
                                message = f'Authentication token generated, Token {jwt_token}'
                                self.logger.debug(message)
                                status = True
                                # the source the chain just recorded on the user row, so the line says how they got in
                                user = Database().get_record(select=['source'], table='user', where=f"id = '{user_id}'")
                                Audit().record(userid=user_id, username=on_behalf_of or username,
                                               source=user[0]['source'] if user else None, method='POST', path='/token',
                                               outcome='delegated' if on_behalf_of else 'login', code=201,
                                               detail=f'by {username}' if on_behalf_of else None)
                            else:
                                self.logger.warning(message)
                                Audit().record(username=username, method='POST', path='/token',
                                               outcome='refused', code=403 if on_behalf_of else 401,
                                               detail=f'on behalf of {on_behalf_of}: {message}' if on_behalf_of else message)
                        elif on_behalf_of:
                            message = 'The configuration-file account is not a delegate'
                            self.logger.warning(message)
                            Audit().record(username=username, method='POST', path='/token', outcome='refused', code=403,
                                           detail=f'on behalf of {on_behalf_of}: {message}')
                        else:
                            if CONSTANT['API']['PASSWORD'] != password:
                                shown = password if self.logger.isEnabledFor(logging.DEBUG) else '******'
                                message = f'Incorrect password {shown}, check luna.ini'
                                self.logger.warning(message)
                            else:
                                # Creating Token via JWT with default id =1, expiry time
                                # and Secret Key from conf file, and algo Sha 256
                                jwt_token = encode({'id': 0, 'exp': expiry_time}, api_key, 'HS256')
                                message = f'Authentication token generated, Token {jwt_token}'
                                self.logger.debug(message)
                                status = True
                    else:
                        message = 'Please provide the username and password'
                        self.logger.error(message)
                else:
                    message = 'Password Is Required'
                    self.logger.error(message)
            else:
                message = 'Username Is Required'
                self.logger.error(message)
        else:
            message = 'Login Required'
            self.logger.error(message)
        response = {'token' : jwt_token} if jwt_token else {'message' : message}
        if not jwt_token and request_data and request_data.get('on_behalf_of'):
            # a delegation refused is a forbidden act by an authenticated caller, not a bad login
            response['code'] = 403
        return status, response


    def renew(self, token=None):
        """
        A token from a password login is exchanged for a new one without the password, until
        [API] RENEW after that login. The person must still be enabled and still be who the
        source they logged in through says they are; the new token keeps the login time.
        Output - as get_token.
        """
        api_key = CONSTANT['API']['SECRET_KEY']
        claims, user, user_id = {}, {}, None
        try:
            claims = decode(str(token), api_key, algorithms=['HS256'], options={'verify_exp': False})
        except exceptions.InvalidTokenError:
            message = 'Token is invalid'
        else:
            period = CONSTANT['API'].get('RENEW')
            if 'auth_time' not in claims:
                message = 'This token cannot be renewed, log in with your password'
            elif claims['auth_time'] + int(RENEW_DEFAULT if period in (None, '') else period) <= time():
                message = 'This login is too old to be renewed, log in with your password'
            else:
                rows = Database().get_record(table='user', where=f"id = '{claims.get('id')}'")
                user = rows[0] if rows else {}
                message = 'The user of this token does not exist any more'
        if user:
            user_id, message = self.resolved_login([user['source']], user['username'],
                                                   user['external_id'] or user['username'])
        if user_id is None:
            self.logger.warning(f'token not renewed: {message}')
            Audit().record(userid=claims.get('id'), username=user.get('username'), source=user.get('source'),
                           method='POST', path='/token', outcome='refused', code=401, detail=f'renewal: {message}')
            return False, {'message': message}
        expiry_time = datetime.utcnow() + timedelta(seconds=int(CONSTANT['API']['EXPIRY']))
        jwt_token = encode({'id': user_id, 'exp': expiry_time, 'auth_time': claims['auth_time']}, api_key, 'HS256')
        self.logger.debug(f"Authentication token of {user['username']} renewed")
        Audit().record(userid=user_id, username=user['username'], source=user['source'], method='POST',
                       path='/token', outcome='renewed', code=201)
        return True, {'token': jwt_token}


    def delegate(self, delegate_id=None, delegate_name=None, person=None):
        """
        A user carrying the delegate flag vouches for a person: the person is resolved through
        the chain without a credential, the way a login would have found them, and becomes a
        Luna user by the same path. A program that vouches never acts as itself.
        Output - the person's id and a message, or None and the reason.
        """
        rows = Database().get_record(table='user', where=f"id = '{delegate_id}'")
        if not rows or not Helper().make_bool(rows[0]['delegate']):
            return None, f'User {delegate_name} may not obtain a token on behalf of others'
        if person == CONSTANT['API']['USERNAME']:
            return None, 'The configuration-file account cannot be delegated to'
        user_id, message = self.resolved_login(self.chain(), person)
        if user_id is not None and self._is_delegate(user_id):
            return None, f'User {person} is a delegate and cannot be delegated to'
        return user_id, message


    def resolved_login(self, sources=None, person=None, external_id=None):
        """
        The first of the sources that knows the person without a credential makes them a
        Luna user through login_identity. Given an external_id, the source must still name
        that id for them.
        Output - the person's id and a message, or None and the reason.
        """
        from utils.journal import Journal
        plugins_path = CONSTANT['PLUGINS']['PLUGINS_DIRECTORY']
        auth_plugins = Helper().plugin_finder(f'{plugins_path}/auth')
        for source in sources:
            try:
                plugin_class = Helper().plugin_load(auth_plugins, 'auth', [source])
                if not plugin_class:
                    continue
                known, result = plugin_class().resolve(person)
            except Exception as exp:
                self.logger.error(f"authentication source {source} is unavailable: {exp}")
                continue
            if not known:
                continue
            if external_id is not None and str(result.get('external_id') or person) != str(external_id):
                return None, f'User {person} is not the same person at source {source} any more'
            journaled, message = Journal().add_request(function="User.login_identity", object=source, payload=result)
            if not journaled:
                self.logger.warning(f"login of {person} without a credential not journaled: {message}; the table sync repairs the peer")
            return User().login_identity(source, result)
        return None, f'User {person} is not known to any authentication source'


    def _is_delegate(self, userid=None):
        rows = Database().get_record(table='user', where=f"id = '{userid}'")
        return bool(rows) and Helper().make_bool(rows[0]['delegate']) is True


    def chain(self):
        """
        Output - the authentication sources in the order they are asked, from [AUTH] CHAIN;
        local then pam when the ini says nothing.
        """
        named = CONSTANT.get('AUTH', {}).get('CHAIN') or 'local, pam'
        return [source.strip().lower() for source in named.split(',') if source.strip()]


    def login(self, username=None, password=None):
        """
        This method walks the chain. The first source that knows the name decides: verified
        becomes a Luna user through login_identity, refused stops the chain. A source that
        cannot work is logged and skipped, so a local user still gets in.
        Output - the user's id and a message, or None and the reason.
        """
        # the journal imports every base class, and one of them imports this module
        from utils.journal import Journal
        plugins_path = CONSTANT['PLUGINS']['PLUGINS_DIRECTORY']
        auth_plugins = Helper().plugin_finder(f'{plugins_path}/auth')
        for source in self.chain():
            try:
                plugin_class = Helper().plugin_load(auth_plugins, 'auth', [source])
                if not plugin_class:
                    self.logger.error(f"authentication source {source} has no plugin; skipped")
                    continue
                status, result = plugin_class().authenticate(username, password)
            except Exception as exp:
                self.logger.error(f"authentication source {source} is unavailable: {exp}")
                continue
            if status is None:
                self.logger.debug(f"authentication source {source} does not know {username}: {result}")
                continue
            if status is False:
                return None, result
            journaled, message = Journal().add_request(function="User.login_identity", object=source, payload=result)
            if not journaled:
                self.logger.warning(f"login of {username} not journaled: {message}; the table sync repairs the peer")
            return User().login_identity(source, result)
        return None, f'User {username} is not known to any authentication source'


    def node_token(self, request_data=None, nodename=None):
        """
        This method will provide a PyJWT encoded token for a node.
        """
        status=False
        if not isinstance(request_data, dict):
            return False, 'Invalid request: the body must be an object'
        if not request_data:
            self.logger.error('Login Required')
            response = 'Login Required'
            status=False

        self.logger.debug(f"TPM auth: {request_data}")

        api_expiry = timedelta(seconds=int(CONSTANT['API']['EXPIRY']))
        expiry_time = datetime.utcnow() + api_expiry
        api_key = CONSTANT['API']['SECRET_KEY']

        cluster = Database().get_record(table='cluster')
        security = bool(cluster and 'security' in cluster[0] and cluster[0]['security'])
        node = Database().get_record(table='node', where=f"name = '{nodename}'")
        # with security on a stored key decides alone; without one a stored TPM string does, as
        # before; a node with neither passes the account check and has to prove a key
        key = security and node and node[0]['tpm_pubkey']
        string = security and node and not key and node[0]['tpm_sha256']
        if security:
            self.logger.info(f"cluster security = {cluster[0]['security']}")
        if string:
            if 'tpm_sha256' not in request_data:
                self.node_refused(node, 'value')
                return False, 'no result'
            if request_data['tpm_sha256'] != string:
                self.node_refused(node, 'value')
                return False, {'message' : 'invalid TPM information'}
        elif not key:
            fstatus, fresponse = self.node_login(request_data, nodename)
            if fstatus is False:
                if security:
                    self.node_refused(node, 'account')
                return fstatus, fresponse
        if not node:
            self.logger.warning(f'TPM auth for {nodename} refused: Luna has no such node')
            return False, {'message': 'invalid node'}
        required = security and not string
        try:
            challenge, outcome, detail = self.tpm_proof(request_data, node[0], required)
        except Exception as exp:
            if security:
                self.logger.error(f'TPM key check for {nodename} failed, no token is issued with security on: {exp!r}')
                self.node_refused(node, 'check')
                return False, f'The TPM key check for {nodename} failed: see the log of the controller'
            # with security off the check reports and never refuses: a fault in it costs no token
            self.logger.error(f'TPM key check for {nodename} failed, the token is issued without it: {exp!r}')
            challenge, outcome, detail = None, None, None
        if challenge:
            return True, challenge
        if required and outcome not in (None, 'registered'):
            if key:
                fix = f"luna node change {nodename} --tpm_pubkey '' clears the stored key"
            elif outcome == 'not registered':
                fix = "luna node change <node> --tpm_pubkey '' clears the key of the node that holds it"
            else:
                fix = 'the node needs a TPM 2.0 and an image that offers and proves its key'
            message = (f"Security is on and {nodename} has not proven its TPM key "
                       f"({outcome}{': ' + detail if detail else ''}); {fix}")
            self.logger.warning(f'TPM auth for {nodename} refused: {message}')
            Audit().record(username=request_data.get('username'), method='POST', path=f'/tpm/{nodename}',
                           outcome='refused', code=401, detail=message)
            self.node_refused(node, outcome)
            return False, message
        if string and outcome != 'registered':
            Audit().record(username=request_data.get('username'), method='POST', path=f'/tpm/{nodename}',
                           outcome='TPM string only', code=200, detail='no TPM key is stored for the node')
        # with security off we store the string - only a real one, and only when it changed.
        # the write is local to the controller that answered, so one per boot
        # keeps the node table differing between the controllers
        tpm_sha256 = request_data.get('tpm_sha256')
        if not security and tpm_sha256 and node[0]['tpm_sha256'] != tpm_sha256:
            where = [{"column": "name", "value": nodename}]
            row = [{"column": "tpm_sha256", "value": tpm_sha256}]
            Database().update('node', row, where)

        # A node authenticates here for provisioning only, so issue a token scoped to
        # this node - the same shape the boot script embeds - rather than the admin
        # token. provision_token_required then confines it to this node's own endpoints.
        jwt_token = encode({'node': nodename, 'scope': 'provision', 'exp': expiry_time}, api_key, 'HS256')
        self.logger.debug(f'Node token generated successfully, Token {jwt_token}')
        response = {"token" : jwt_token}
        self.logger.debug(f"my response: {response}")
        return True, response


    def node_refused(self, node=None, reason=None):
        """
        Shows a refused sign-in as the state of the node, with the reason as its status.
        """
        if not node:
            return
        name, reason = node[0]['name'], SIGN_IN_REFUSED.get(reason, reason)
        monitoring = Database().get_record(table='monitor', where=f"tableref='node' AND tablerefid='{node[0]['id']}'")
        state, shown = (monitoring[0]['state'], monitoring[0]['status']) if monitoring else (None, None)
        # anybody can be refused in the name of a node, so only a node at sign-in is touched,
        # never a reason the node reported; and it retries, so the same reason again writes nothing
        if state == 'install.discovered' or (state == 'install.refused' and shown != reason
                                             and shown in SIGN_IN_REFUSED.values()):
            Monitor().update_nodestatus(name, {'monitor': {'status': {name: {'state': 'install.refused', 'status': reason}}}})


    def node_login(self, request_data=None, nodename=None):
        """
        The account a node signs in with on /tpm: a node account, or the configuration-file one.
        Output - False and the refusal, or the answer of get_token.
        """
        forward_data={}
        node_account = [user for user in User().node_accounts() if user['username'] == request_data.get('username')]
        if 'username' in request_data and not node_account:
            if request_data['username'] != CONSTANT['API']['USERNAME']:
                # a node signs in as the configuration-file account, never as a person:
                # the authentication chain is not consulted here, whatever the body names
                message = f"Username {request_data['username']} is not the configuration-file account"
                self.logger.warning(f'TPM auth for {nodename} refused: {message}')
                Audit().record(username=request_data['username'], method='POST', path=f'/tpm/{nodename}',
                               outcome='refused', code=401, detail=message)
                return False, message
            forward_data['username']=request_data['username']
        if 'password' in request_data:
            forward_data['password']=request_data['password']
        if node_account:
            # its own digest decides, here: neither the chain nor get_token ever sees this account
            fstatus = (Helper().make_bool(node_account[0]['enabled']) is True
                       and User().verify(str(request_data.get('password') or ''), node_account[0]['password']))
            fresponse = f"The node account {node_account[0]['username']} is disabled or its password is incorrect"
            if fstatus is False:
                self.logger.warning(f'TPM auth for {nodename} refused: {fresponse}')
                Audit().record(userid=node_account[0]['id'], username=node_account[0]['username'], source='local',
                               method='POST', path=f'/tpm/{nodename}', outcome='refused', code=401, detail=fresponse)
        else:
            fstatus,fresponse = self.get_token(forward_data)
        return fstatus, fresponse


    def tpm_proof(self, request_data=None, node=None, required=False):
        """
        The TPM key of a node: challenged when offered, checked against the stored one, and
        stored at the first proof. It reports in the audit trail and refuses nobody: with
        required, what did not hold is left to the caller to refuse and report.
        Output - the challenge to answer with in place of the token or None, the outcome, its detail.
        """
        name, stored, offered = node['name'], node['tpm_pubkey'], request_data.get('tpm_pubkey')
        api_key = CONSTANT['API']['SECRET_KEY']
        outcome, detail = None, None
        if not offered:
            outcome = 'no proof' if stored or required else None
        elif 'tpm_signature' not in request_data:
            claims = {'aud': TPM_CHALLENGE_AUDIENCE, 'node': name, 'jti': token_hex(8),
                      'exp': datetime.utcnow() + timedelta(seconds=TPM_CHALLENGE_SECONDS)}
            return {'challenge': encode(claims, api_key, 'HS256')}, None, None
        else:
            try:
                challenge = str(request_data.get('tpm_challenge'))
                if decode(challenge, api_key, algorithms=['HS256'], audience=TPM_CHALLENGE_AUDIENCE).get('node') != name:
                    raise ValueError('the challenge is for another node')
                key = load_der_public_key(b64decode(offered, validate=True))
                if not isinstance(key, EllipticCurvePublicKey) or not isinstance(key.curve, SECP256R1):
                    raise ValueError('not a P-256 key')
                key.verify(b64decode(request_data['tpm_signature'], validate=True), challenge.encode(), ECDSA(SHA256()))
            except Exception as exp:
                outcome, detail = 'proof failed', f'{type(exp).__name__}: {exp}'
            else:
                # strict base64 by now, so safe in a query; a key held by another node is a copy
                holder = [] if stored else Database().get_record(table='node', where=f"tpm_pubkey = '{offered}'")
                if stored:
                    outcome = None if stored == offered else 'other key'
                elif holder:
                    outcome, detail = 'not registered', f"the key is held by {holder[0]['name']}"
                else:
                    # local to the controller that answered, as tpm_sha256 is
                    Database().update('node', [{"column": "tpm_pubkey", "value": offered}],
                                      [{"column": "name", "value": name}])
                    outcome = 'registered'
        if outcome and (outcome == 'registered' or not required):
            self.logger.info(f'TPM key of {name}: {outcome} {detail or ""}')
            Audit().record(username=request_data.get('username'), method='POST', path=f'/tpm/{name}',
                           outcome=outcome, code=200, detail=detail)
        return None, outcome, detail


    def validate_token(self, request_data=None, request_headers=None):
        """
        This method will tell the web server whether it may hand out the file it was asked for.
        Output - True and "Go", or False and the reason. - Antoine dec 2026
        """
        uri = request_headers.get('X-Original-URI')
        self.logger.debug(f"Auth request made for {uri}")
        if not uri:
            return False, "Missing request uri"
        filename = served_file(uri)
        if filename is None:
            self.logger.error(f'No file below /files in request {uri}.')
            return False, "Invalid request uri"
        return self.file_access(filename, request_headers)


    def file_access(self, filename=None, request_headers=None):
        """
        Whether a file below the files directory is handed out: the one decision for the
        web server and for the daemon's own route. An OS image goes to a node and to the
        configuration-file account only, whatever its name looks like.
        Output - True and "Go", or False and the reason.
        """
        # since some files are requested during early boot stage where no token is available
        # (think: PXE+kernel+ramdisk)
        # we do enforce authentication for specific extensions only, and for every OS image.
        name = os.path.normpath('/' + filename.lstrip('/'))
        # a line break in a name would start a line of its own in a log
        shown = control_char_re.sub(lambda char: repr(char.group())[1:-1], name[1:])
        result = search(r"^.+(\..[^.]+)", name)
        ext = result.group(1) if result else None
        http_token = request_headers.get('x-access-tokens')
        claims, reason = None, "A valid token is missing"
        if http_token:
            try:
                claims = decode(http_token, CONSTANT['API']['SECRET_KEY'], algorithms=['HS256'])
            except exceptions.InvalidTokenError as exp:
                self.logger.error(f'Token is invalid for request {shown}. {exp}')
                reason = "Token is invalid"
        # nodes fetch their image by the thousand: these two tokens cost no lookup
        if claims and (claims.get('scope') == 'provision' or claims.get('id') == 0):
            return True, "Go"
        if claims is None and ext in TOKEN_GATED_EXTENSIONS:
            self.logger.error(f'{reason} for request {shown}.')
            return False, reason
        image = self.osimage_file(name)
        if image is None:
            return False, "The OS images could not be read"
        if image and claims:
            reason = f"{shown} is an OS image: only a node and the configuration-file account download it"
            Audit().record(userid=claims.get('id'), method='GET', path=f'/files/{shown}',
                           outcome='refused', code=401, detail=reason)
        if image:
            self.logger.error(f'{reason} for request {shown}.')
            return False, reason
        return True, "Go"


    def osimage_file(self, name=None):
        """
        Whether a resolved name is the file of an OS image: one an image or a tag names, or one
        still waiting for its clean-up, and the torrent or the half-synced copy of such a file.
        Output - True or False, or None when the database did not answer: unknown is not open.
        """
        # one query, and the name stays out of it: it comes from the request
        rows = Database().get_record_query(
            "SELECT imagefile FROM osimage UNION SELECT imagefile FROM osimagetag "
            "UNION SELECT param FROM queue WHERE task = 'cleanup_old_provisioning'")
        if rows is None:
            return None
        images = {row['imagefile'] for row in rows}
        # as utils/request.py names the copy it is still downloading from the other controller
        name = sub(r'\.part-\d+-[0-9a-f]{8}$', '', name[1:])
        return bool(name) and (name in images or name.removesuffix('.torrent') in images)
