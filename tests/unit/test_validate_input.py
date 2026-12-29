#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Unit tests for common.validate_input free functions.

Data-driven from cases/validate_cases.py -- add cases there. The extra test
below covers mutation behaviour (parse_item rewrites a nested structure in
place) that the value table cannot capture cleanly.
"""

import re

import pytest

from cases.validate_cases import CASES


@pytest.fixture(autouse=True)
def validate_state():
    """
    filter_data/parse_item read module globals that the input_filter and
    validate_name decorators set at request time. Outside a request they are
    undefined, so we initialise them to the decorators' default (non-strict)
    state before each test -- exactly what a non-strict route would see.
    """
    import common.validate_input as validate_input
    validate_input._st().strict_name = False
    validate_input._st().strict_match = None
    validate_input._st().error = None
    validate_input._st().skip_list = []


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_validate_case(case):
    func = case["func"]
    args = case.get("args", [])
    kwargs = case.get("kwargs", {})
    if "raises" in case:
        with pytest.raises(case["raises"]):
            func(*args, **kwargs)
    else:
        assert func(*args, **kwargs) == case["expected"]


def test_parse_item_filters_nested_strings():
    """Quotes are stripped recursively through dicts and lists."""
    from common.validate_input import parse_item
    data = {"outer": ["a'b", {"inner": 'c"d'}]}
    result = parse_item(data)
    assert result["outer"][0] == "ab"
    assert result["outer"][1]["inner"] == "cd"


def test_a_quoted_name_is_rejected_rather_than_cleaned_into_a_valid_one():
    """
    The regex has to see what the caller sent.

    filter_data returns a copy with the quotes taken out, but validate_name
    discards that return and calls the route with the original kwargs. So the
    value that gets approved and the value that reaches the query are not the
    same string, and the check is meaningless for exactly the character that
    matters: "osimage'--" cleans to "osimage--", which is a perfectly good
    strictname, while the original arrives at the where clause with its quote
    intact - closing the first condition and commenting the rest away.

    Observed live before this: /hash/osimage'--/<name> returned every row for
    the object type instead of the one asked for, because the name predicate
    had been commented out.
    """
    import common.validate_input as validate_input
    from common.validate_input import filter_data

    for payload in ("osimage'--", 'osimage"--', "compute' OR '1'='1", "node'"):
        validate_input._st().error = None
        filter_data(payload, 'object_type')
        assert validate_input._st().error, f"{payload!r} must be rejected, not cleaned into a valid name"

    validate_input._st().error = None
    assert filter_data('osimage', 'object_type') == 'osimage'
    assert not validate_input._st().error, "an ordinary value must still pass"


def test_the_network_key_takes_an_address_as_well_as_a_name():
    """The key is a name in interface payloads and the address in the network table; a domain-name rule refused every `network add`."""
    import common.validate_input as validate_input
    from common.validate_input import filter_data

    for payload in ('10.150.0.0/24', '10.150.0.0', 'fd00:1::/64', 'ipmi', 'ipmi.cluster'):
        validate_input._st().error = None
        assert filter_data(payload, 'network') == payload
        assert not validate_input._st().error, f"{payload!r} is a valid network value and was refused"

    for payload in ("ipmi' OR '1'='1", '10.150.0.0/24;', 'IPMI', 'a b'):
        validate_input._st().error = None
        filter_data(payload, 'network')
        assert validate_input._st().error, f"{payload!r} must be rejected"


def test_a_profile_name_that_can_be_created_can_also_be_assigned():
    """A profile created under one rule and assigned under another (`profiles`, a csv) could never be assigned."""
    import common.validate_input as validate_input
    from common.validate_input import filter_data, STRICT_MATCHES

    validate_input._st().strict_name = True
    validate_input._st().strict_match = STRICT_MATCHES.get('config_profile_post')
    try:
        for name in ('slurm-node', 'ntp.v2'):
            for key in ('name', 'newprofilename', 'profiles', 'profile'):
                validate_input._st().error = None
                filter_data(name, key)
                assert not validate_input._st().error, f"{name!r} refused as {key}: {validate_input._st().error}"
        for name in ('Slurm_Node', 'ntp v2', 'node"--'):
            for key in ('name', 'newprofilename', 'profile'):
                validate_input._st().error = None
                filter_data(name, key)
                assert validate_input._st().error, f"{name!r} accepted as {key} but the assignment list would refuse it"
    finally:
        validate_input._st().strict_name = False
        validate_input._st().strict_match = None
        validate_input._st().error = None


def test_cleaning_still_happens_for_fields_with_no_regex():
    """
    Only the check moved to the raw value; the sanitising is untouched. A field
    with no MATCH entry has no regex to fail, so it is cleaned and passed on
    exactly as before - which is what parse_item's callers rely on.
    """
    from common.validate_input import filter_data
    assert filter_data("it's fine", 'some_unregistered_field') == 'its fine'


# ---------------------------------------------------------------------------
# Registration-list guards.
#
# The input validator is keyed on the field name and on the route function
# name (MATCH, STRICT_NAMES). Both are hand-maintained lists paired with a
# declarative reality nothing enforces: a field a base class accepts, a route
# that puts a URL segment into a where clause. Forgetting the list is silent -
# the value passes unchecked. These tests derive the lists from the code and
# fail when they drift, so the miss is caught in CI rather than live.
#
# Each was written after finding a live drift: three rename fields absent from
# MATCH (one produced an unaddressable route; another a route name accepted via
# a where clause with no regex), and the route couple/decouple endpoints
# carrying @token_required but not @validate_name - probed live, a name of
# "x' OR '1'='1" changed the query's truth.
# ---------------------------------------------------------------------------

import ast
import os

DAEMON_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'daemon')


def _rename_fields_accepted_by_base():
    """
    Every 'new<thing>name'-style key a base class reads from a request. These
    become an object's stored name, so each must be validated like the name it
    replaces. Derived by walking base/ for string subscripts of that shape.
    """
    found = {}
    base_dir = os.path.join(DAEMON_DIR, 'base')
    for name in os.listdir(base_dir):
        if not name.endswith('.py'):
            continue
        path = os.path.join(base_dir, name)
        with open(path, encoding='utf-8') as source:
            tree = ast.parse(source.read(), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                if value.startswith('new') and value.endswith('name') and value not in ('new', 'name'):
                    found.setdefault(value, name)
    return found


def test_every_base_rename_field_is_registered_in_MATCH():
    """A rename field absent from MATCH is stored with no regex and no length bound."""
    from common.validate_input import MATCH
    fields = _rename_fields_accepted_by_base()
    missing = {field: origin for field, origin in fields.items() if field not in MATCH}
    assert not missing, (
        "rename fields accepted by a base class but not in MATCH (stored unvalidated): "
        + ', '.join(f'{field} (base/{origin})' for field, origin in sorted(missing.items())))


def _routes_with_name_in_path():
    """
    Every route function whose URL carries a <string:...> segment, paired with
    the decorators applied to it. Those segments are interpolated into where
    clauses downstream, so each such function must carry @validate_name.
    """
    routes_dir = os.path.join(DAEMON_DIR, 'routes')
    functions = []
    for name in os.listdir(routes_dir):
        if not name.endswith('.py'):
            continue
        path = os.path.join(routes_dir, name)
        with open(path, encoding='utf-8') as source:
            tree = ast.parse(source.read(), filename=path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            decorators = []
            has_string_path = False
            for dec in node.decorator_list:
                if isinstance(dec, ast.Name):
                    decorators.append(dec.id)
                elif isinstance(dec, ast.Attribute):
                    decorators.append(dec.attr)
                elif isinstance(dec, ast.Call):
                    if isinstance(dec.func, ast.Name):
                        decorators.append(dec.func.id)
                    elif isinstance(dec.func, ast.Attribute):
                        decorators.append(dec.func.attr)
                    for arg in dec.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                                and '<string:' in arg.value:
                            has_string_path = True
            if has_string_path:
                functions.append((f'{name}:{node.name}', decorators))
    return functions


# Routes whose <string:...> segment does NOT reach a query, checked by hand and
# listed with the reason - the segment's fate, not "it looked fine". A route added
# here escapes the guard, so the reason has to be that the value genuinely cannot
# reach SQL, not that validating it is inconvenient.
PATH_SEGMENT_NOT_A_QUERY = {
    'config_rack.py:config_inventory_get_subset':
        "subset is only ever compared in Python (== 'configured'/'unconfigured'); "
        "it never reaches a query",
    'files.py:files_get':
        "filename is a filesystem path served on the tokenless early-boot path; it is "
        "not a SQL value, and File.get_file handles its own path containment. Its risk "
        "class is traversal, not injection - guard it there, not with a name regex",
}


def test_every_route_with_a_name_in_its_path_validates_it():
    """
    A URL name segment reaches a where clause. Without @validate_name it is
    unchecked - the couple/decouple SQL-injection hole. token_required proves
    who is calling, not what they sent, so it is not a substitute here.

    Broad by design: it flags every <string:...> segment and forces each that
    does not validate to be either fixed or named in PATH_SEGMENT_NOT_A_QUERY
    with the reason it cannot reach SQL. Narrowing the test to "only segments
    that reach a query" would hide the next one that quietly starts to.
    """
    offenders = [
        function for function, decorators in _routes_with_name_in_path()
        if 'validate_name' not in decorators and 'input_filter' not in decorators
        and function not in PATH_SEGMENT_NOT_A_QUERY
    ]
    assert not offenders, (
        "routes with a <string:...> path segment but neither @validate_name nor "
        "@input_filter (the segment reaches a query unvalidated): " + ', '.join(sorted(offenders)))


def test_every_url_segment_has_a_rule():
    """@validate_name only refuses a segment that has a MATCH rule; without one the raw value reaches the query."""
    import glob, re
    from common.validate_input import MATCH
    segments = set()
    for path in glob.glob(os.path.join(DAEMON_DIR, 'routes', '*.py')):
        with open(path, encoding='utf-8') as source:
            segments |= set(re.findall(r'<string:([a-z_]+)>', source.read()))
    # action is matched against a fixed set in base/control.py and never reaches a query;
    # a rule on it once refused every power action (test_profiles pins that)
    unruled = sorted(segment for segment in segments - {'action'} if segment not in MATCH)
    assert unruled == [], f"URL segments without a rule, so their raw value reaches a query: {unruled}"


def test_a_tag_name_may_carry_a_colon_or_a_plus_but_never_a_quote():
    """Tags like ubuntu:22.04 or v1+debug existed before the rule was anchored; the anchoring is what keeps the quote out."""
    import common.validate_input as validate_input
    from common.validate_input import filter_data
    for key in ('osimagetag', 'tag', 'tagname'):
        for value in ('ubuntu:22.04', 'v1+debug', 'stable', ''):
            validate_input._st().error = None
            filter_data(value, key)
            assert not validate_input._st().error, f"{value!r} refused as {key}"
        for value in ("v1' OR '1'='1", 'v1"--', 'a/b'):
            validate_input._st().error = None
            filter_data(value, key)
            assert validate_input._st().error, f"{value!r} accepted as {key}"


def test_validation_state_is_per_thread():
    """
    Four requests share one process under gthread. With module globals, one
    request's refusal was reset by another entering its decorator, and the
    quoted name reached the query; a strict rule leaked the other way. The
    state is thread-local now, so a neighbour cannot touch it.
    """
    import threading
    import common.validate_input as validate_input
    from common.validate_input import filter_data

    validate_input._st().error = None
    filter_data("osimage'--", 'object_type')
    assert validate_input._st().error, 'the quoted name must be refused'
    seen = {}

    def neighbour():
        seen['before'] = validate_input._st().error
        validate_input._st().error = None
        validate_input._st().strict_name = True

    thread = threading.Thread(target=neighbour)
    thread.start()
    thread.join()
    assert seen['before'] is None, 'a new thread must start with no error from another request'
    assert validate_input._st().error, "the neighbour's reset must not clear this request's refusal"
    assert validate_input._st().strict_name is False, "the neighbour's strict rule must not apply here"
    validate_input._st().error = None


def test_the_default_script_plugin_can_be_asked_for():
    """
    The strict name rule carries a reserved list, and 'default' is on it. A
    boot script segment mapped to that rule refused /boot/scripts/default, and
    the installer, which greps error messages away, wrote an empty script.
    """
    import common.validate_input as validate_input
    from common.validate_input import filter_data
    for segment in ('script', 'role'):
        validate_input._st().error = None
        filter_data('default', segment)
        assert not validate_input._st().error, f'{segment}: {validate_input._st().error}'
    filter_data('default"--', 'script')
    assert validate_input._st().error
    validate_input._st().error = None


def _skip_app(skip_list, checks):
    """Two routes as the tracker has them: a list-form skip and a string-form skip."""
    import json as jsonlib
    from flask import Flask, request
    from common.validate_input import input_filter
    app = Flask(__name__)

    @app.route('/list', methods=['POST'])
    @input_filter(checks=checks, skip=skip_list)
    def list_form():
        return jsonlib.dumps({'ok': True}), 200

    @app.route('/string', methods=['POST'])
    @input_filter(checks=None, skip='other')
    def string_form():
        return jsonlib.dumps(request.data), 200
    return app.test_client()


def test_a_refused_structure_leaves_no_skip_list_on_the_thread():
    """
    The decorator resets the error and the strict state on entry but used to leave
    the skip list to the success path, so a request refused on its structure left
    its skip list on the thread for the next request to inherit.
    """
    import json as jsonlib
    client = _skip_app(['note'], ['config'])
    assert client.post('/list', json={'nothing': 1}).status_code == 400
    filtered = jsonlib.loads(client.post('/string', json={'note': "it's"}).get_data(as_text=True))
    assert filtered['note'] == 'its', 'the next request must filter the field the refused one skipped'


def test_the_decorators_own_list_is_never_mutated():
    """
    The list form bound the decorator's list object itself, so a later string-form
    append on the same thread grew that list for every request in the process.
    """
    shared = ['note']
    client = _skip_app(shared, ['config'])
    client.post('/list', json={'nothing': 1})
    client.post('/string', json={})
    assert shared == ['note'], 'the decorator argument must not change under it'


def test_reserved_words_are_the_rules_own_not_the_name_rules():
    """
    A rule with its own reserved list must refuse only its own words. The lookup
    used the name rule's list for every rule, which only went unnoticed because
    no field maps to the one rule whose list differs.
    """
    import common.validate_input as validate_input
    from common.validate_input import filter_data
    validate_input.MATCH['freeform'] = 'anything'
    try:
        assert filter_data('inventory', 'freeform') == 'inventory'
        assert validate_input._st().error is None, "the anything rule does not reserve 'inventory'"
        filter_data('default', 'freeform')
        assert validate_input._st().error, "the anything rule does reserve 'default'"
    finally:
        del validate_input.MATCH['freeform']
        validate_input._st().error = None


def test_a_journal_object_with_a_colon_still_replicates():
    """The journal's `object` field is free-form: an image sync entry carries
    `unpack_osimage:<image>`. A name rule keyed on that field name would make the
    receiving controller answer 400 and wedge replication, and it has happened.
    The chmod family's URL segment is validated under its own key instead."""
    import common.validate_input as validate_input
    from common.validate_input import filter_data

    validate_input._st().error = None
    assert filter_data('unpack_osimage:compute-image', 'object') == 'unpack_osimage:compute-image'
    assert not validate_input._st().error, "a journal object must not be held to a name rule"

    validate_input._st().error = None
    filter_data("node001'--", 'objectname')
    assert validate_input._st().error, "the chmod family's object segment keeps the name rule"
    validate_input._st().error = None


def test_every_request_id_the_daemon_hands_out_can_be_followed():
    """The daemon queues its own tasks under ids like __internal__, and an equal request is
    answered with that id; a status route refusing it leaves the client polling for ever."""
    import glob, re
    import common.validate_input as validate_input
    from common.validate_input import filter_data
    issued = set()
    for path in glob.glob(os.path.join(DAEMON_DIR, '**', '*.py'), recursive=True):
        with open(path, encoding='utf-8') as source:
            issued |= set(re.findall(r"request_id\s*=\s*['\"](__[a-z_]+__)['\"]", source.read()))
    assert '__internal__' in issued, 'the scan found none of the ids it exists to check'
    for value in sorted(issued) + ['1790167416.123456781234']:
        validate_input._st().error = None
        filter_data(value, 'request_id')
        assert not validate_input._st().error, f"{value!r} refused as request_id"
    for value in ("__internal__'--", "1790' OR '1'='1", '__x__/..'):
        validate_input._st().error = None
        filter_data(value, 'request_id')
        assert validate_input._st().error, f"{value!r} accepted as request_id"
    validate_input._st().error = None


def test_an_architecture_is_one_of_three_words_and_never_empty():
    """
    The field takes a word the DHCP templates can render a boot file for, not free text,
    and it is reverted by naming another word -- so empty is a refusal here, where most
    fields read it as a clear. The refusal has to name all three, or the operator is told
    only that it was wrong.
    """
    import common.validate_input as validate_input
    from common.validate_input import filter_data
    for value in ('x86', 'arm64', 'openpower'):
        validate_input._st().error = None
        filter_data(value, 'architecture')
        assert not validate_input._st().error, f"{value!r} refused"
    for value in ('x86_64', 'aarch64', 'ARM64', 'ppc64le', 'x86 arm64', ''):
        validate_input._st().error = None
        filter_data(value, 'architecture')
        assert validate_input._st().error, f"{value!r} accepted"
        missing = [w for w in ('x86', 'arm64', 'openpower') if w not in validate_input._st().error]
        assert not missing, f"{validate_input._st().error} does not name {missing}"
    validate_input._st().error = None


# ── the fields of an OS image that reach a command on the controller ────────
# path, imagefile, kernelfile and initrdfile are named to tar, rsync, rm and the torrent
# maker, and grab_filesystems and grab_exclude are read by the shell that runs rsync.
# Their keys mean other things in other bodies, so the rules hold inside an osimage or
# osimagetag only: by name in a route body, as rows in a cluster import.

IMAGE_PATHS_REFUSED = ['/trinity/images/a$(id)', '/trinity/images/a`id`', '/trinity/images/a;id', '/trinity/images/a|b',
                       '/trinity/images/a&b', '/trinity/images/a>b', '/trinity/images/a\\b', '/trinity/images/a*',
                       "/trinity/images/a'b", '/trinity/images/a"b', '-a', '--help',
                       '..', '../x', 'a/../b', '/trinity/images/..', '/trinity/images/../../root/.ssh']
IMAGE_PATHS_TAKEN = ['', 'compute', 'sub/compute', '/trinity/images/my image', '/trinity/images/-x', '!!undefined!!',
                     '/data/images/rocky-9.4_x86+test@site:1,a=b~c%d', '/trinity/images/rocky..9', '/a/..b', '/a/b..',
                     '/a/...', '/a/./b', '.']
IMAGE_FILES_REFUSED = ['a;id', 'a$(id)', 'a`id`', 'a|id', 'a&id', 'a>b', '../a', 'a/b', 'a\\', 'a*', "a'b", 'a"b']
IMAGE_FILES_TAKEN = ['', 'compute-1792764835.tar.bz2', 'my image-1792764835.tar.bz2', '!!my image-1792764835.tar.bz2!!',
                     'debian-1792764789-initramfs-6.12.38+deb13-amd64', 'kickstart']


def _sent(body):
    """The body as a route receives it, or None where the filter refuses it."""
    import copy
    import common.validate_input as validate_input
    data = validate_input.parse_item(copy.deepcopy(body))
    return None if validate_input._st().error else data


def test_every_file_and_grab_column_of_an_image_and_its_path_have_an_image_rule():
    """Derived from the layout, so a file column added later cannot go unruled."""
    from common.database_layout import DATABASE_LAYOUT_osimage, DATABASE_LAYOUT_osimagetag
    from common.validate_input import MATCH
    columns = {column['column'] for column in DATABASE_LAYOUT_osimage + DATABASE_LAYOUT_osimagetag}
    assert {field for field in columns if field == 'path' or field.endswith('file') or field.startswith('grab_')} == \
        {key.split('.', 1)[1] for key in MATCH if key.startswith('osimage.')}


@pytest.mark.parametrize('field,value,taken', [('path', value, False) for value in IMAGE_PATHS_REFUSED] +
                         [('path', value, True) for value in IMAGE_PATHS_TAKEN] +
                         [(field, value, False) for field in ('imagefile', 'kernelfile', 'initrdfile') for value in IMAGE_FILES_REFUSED] +
                         [(field, value, True) for field in ('imagefile', 'kernelfile', 'initrdfile') for value in IMAGE_FILES_TAKEN])
def test_an_image_field_is_judged_in_a_route_body_and_in_an_import(field, value, taken):
    for body in ({'config': {'osimage': {'img': {field: value}}}}, {'osimage': [{'name': 'img', field: value}]},
                 {'osimagetag': [{'name': 'tag', field: value}]}):
        assert (_sent(body) == body) is taken, body


@pytest.mark.parametrize('body', [
    {'config': {'secrets': {'node': {'node001': [{'name': 's', 'path': '/etc/a (1)$x.conf'}]}}}},
    {'config': {'profile': {'p': {'files': [{'name': 'f', 'path': '/etc/a&b#c'}]}}}},
    {'config': {'cluster': {'path': '/mnt/a(b)'}}},
    {'nodesecrets': [{'path': '/etc/-a;b'}], 'profilefile': [{'path': '/x/$y'}]},
    {'config': {'firmwarecatalog': {'fw': {'imagefile': 'BIOS (v2)~1,a=b.bin'}}}},
    {'firmwarecatalog': [{'name': 'fw', 'imagefile': 'BIOS (v2)~1,a=b.bin'}]},
    {'config': {'node': {'node001': {'osimage': 'my image'}}}},
    {'config': {'bios': {'dell': {'grab_exclude': 'JChpZCk='}}}},
])
def test_the_same_keys_outside_an_image_are_left_as_they_are(body):
    """A secret's or a profile file's path, a mount point, a vendor's firmware file, a node's image name."""
    assert _sent(body) == body


FILTERS_REFUSED = ['$(id)', '`id`', '/etc;id', '/a|b', '/a&b', '/a>b', '/a<b', '/a{1..3}', '#a', '"/etc/fstab"', "'/var/log/*'",
                   '/var/log/\\*', '/etc\t--delete', '/etc\r--delete', '/etc\x0b/var', '/etc\x00', '/etc\x7f',
                   '-e', '/etc -e', '/etc,--delete', '/etc\n--delete', '/etc\r\n-e']
FILTERS_TAKEN = ['', '/', '/, /boot, /var', '/etc\n/var\r\n/home,/opt', '/boot/vmlinuz-[0-9]*', '/home/?/.cache', '*~',
                 '/etc/udev/rules.d/*-persistent-*', '/var/lib/rpm/__db.*', 'lost+found/', '/etc', 'abcd']
GRAB_FIELDS = ('grab_filesystems', 'grab_exclude')


def _base64(text):
    from base64 import b64encode
    return b64encode(text.encode()).decode('ascii')


def _refused(field, value):
    """Whether the filter refuses the value in a route body and in an import alike."""
    import common.validate_input as validate_input
    answers = set()
    for body in ({'config': {'osimage': {'img': {field: value}}}}, {'osimage': [{'name': 'img', field: value}]}):
        validate_input._st().error = None
        validate_input.parse_item(body)
        answers.add(bool(validate_input._st().error))
    validate_input._st().error = None
    assert len(answers) == 1, f'a route body and an import disagree on {value!r}'
    return answers.pop()


@pytest.mark.parametrize('field', GRAB_FIELDS)
@pytest.mark.parametrize('text', FILTERS_REFUSED)
def test_a_grab_filter_that_a_shell_would_read_as_more_is_refused(field, text):
    """Base64 as the CLI sends it, and plain as an import may: a quote and a control character never arrive plain."""
    assert _refused(field, _base64(text))
    if not re.search(r'[\x00-\x1f\x7f\'"]', text):
        assert _refused(field, text)


@pytest.mark.parametrize('field', GRAB_FIELDS)
@pytest.mark.parametrize('text', FILTERS_TAKEN)
def test_a_grab_filter_with_wildcards_and_any_separator_is_taken(field, text):
    assert not _refused(field, _base64(text))
    assert not _refused(field, text)


@pytest.mark.parametrize('field', GRAB_FIELDS)
@pytest.mark.parametrize('value', ["JChy\nZWJvb3Qp", "JChy'ZWJvb3Qp", 'JChy"ZWJv\tb3Qp'])
def test_a_grab_filter_is_judged_as_it_will_be_stored(field, value):
    """Quotes and control characters are taken out before the value is stored, and what is left is base64 of $(reboot)."""
    assert _refused(field, value)


def test_the_filters_a_new_image_gets_are_taken(image_routes):
    from utils.database import Database
    code, answer, *_ = image_routes('/config/osimage/new', {'config': {'osimage': {'new': {}}}})
    assert code == 201, answer
    given = Database().get_record(table='osimage', where="name='new'")[0]
    for field in GRAB_FIELDS:
        assert given[field] and not _refused(field, given[field]) and not _refused(field, _base64(given[field]))


class SeesFilters():
    """A grab plugin that keeps the filters the image worker hands it."""
    seen = None

    def grab(self, osimage, image_path, node, grab_filesystems=[], grab_exclude=[], nodry=False):
        SeesFilters.seen = grab_filesystems
        return True, 'Success', None


@pytest.mark.parametrize('stored', [_base64(text) for text in FILTERS_TAKEN[1:]] + FILTERS_TAKEN[1:] +
                         ['YWJj', '/var', _base64('données'), 'données', 'YWJjZA=', _base64('YWJj')])
def test_the_filter_text_judged_is_the_text_the_image_worker_uses(sqlite_db, monkeypatch, tmp_path, stored):
    """Base64 or plain is decided twice, here and in the worker: the two must read one value as one text."""
    import utils.osimage
    import common.validate_input as validate_input
    from utils.database import Database
    from utils.helper import Helper
    stored = validate_input.control_char_re.sub('', stored)
    judged = getattr(validate_input, 'grab_filter_text', lambda value: '')(stored)
    monkeypatch.setattr(utils.osimage, 'sleep', lambda seconds: None)
    monkeypatch.setattr(Helper, 'plugin_load', lambda self, *args: SeesFilters)
    groupid = Database().insert('group', Helper().make_rows({'name': 'compute'}))
    Database().insert('node', Helper().make_rows({'name': 'node001', 'groupid': groupid}))
    Database().insert('osimage', Helper().make_rows({'name': 'img', 'path': str(tmp_path / 'img'), 'grab_filesystems': stored}))
    task = Database().insert('queue', Helper().make_rows({
        'subsystem': 'osimage', 'status': 'in progress', 'request_id': 'r1', 'task': 'grab_osimage',
        'param': 'node001:img:False', 'noeof': 0, 'created': 'NOW'}))
    assert utils.osimage.OsImage().grab_osimage(task, 'r1') is True
    assert [entry for entry in SeesFilters.seen if entry] == [entry for entry in re.split('[ ,]', judged) if entry]


@pytest.mark.parametrize('value', [['$(id)'], [], {'a': '$(id)'}, 1, 1.5, True])
def test_a_ruled_image_field_is_text_or_nothing(value):
    """A list or an object is stored as its JSON text, which no rule has seen and a grab then reads."""
    import common.validate_input as validate_input
    ruled = [key.split('.', 1)[1] for key in validate_input.MATCH if key.startswith('osimage.')]
    assert not [field for field in ruled if not _refused(field, value)]
    assert not [field for field in ruled if _refused(field, None)]


@pytest.fixture
def image_routes(sqlite_db, monkeypatch):
    """The real osimage and cluster routes over a database with one image; posts as an admin."""
    import json
    from flask import Flask
    from jwt import encode
    from common.constant import CONSTANT
    from routes.config_cluster import cluster_blueprint
    from routes.config_osimage import osimage_blueprint
    from utils.database import Database
    from utils.ha import HA
    from utils.helper import Helper
    from utils.journal import Journal
    journal = []
    monkeypatch.setattr(HA, 'get_hastate', lambda self: False)
    monkeypatch.setattr(Journal, 'add_request', lambda self, **entry: journal.append(entry) or (True, 'recorded'))
    Database().insert('osimage', Helper().make_rows({'name': 'img', 'path': '/trinity/images/img', 'imagefile': 'img-1.tar.bz2'}))
    app = Flask(__name__)
    for blueprint in (osimage_blueprint, cluster_blueprint):
        app.register_blueprint(blueprint)
    token = encode({'id': 0}, CONSTANT['API']['SECRET_KEY'], 'HS256')

    def post(path, body):
        response = app.test_client().post(path, headers={'x-access-tokens': token}, data=json.dumps(body),
                                          content_type='application/json')
        stored = Database().get_record(table='osimage', where="name='img'")
        return response.status_code, response.get_data(as_text=True), journal, stored and (stored[0]['path'], stored[0]['imagefile'])
    return post


def _by_name(**fields):
    return {'config': {'osimage': {'img': fields}}}


@pytest.mark.parametrize('route,body', [
    ('/config/osimage/img', _by_name(path='/trinity/images/a$(id)')),
    ('/config/osimage/img', _by_name(path="/trinity/images/a'b")),
    ('/config/osimage/img', _by_name(imagefile='img-1.tar.bz2;id')),
    ('/config/osimage/img', _by_name(grab_exclude=_base64('/proc/*, $(id)'))),
    ('/config/osimage/img', _by_name(grab_filesystems=_base64('/\t--remove-source-files'))),
    ('/config/osimage/img/_clone', _by_name(newosimage='img2', path='/trinity/images/a$(id)')),
    ('/config/osimage/img/kernel', _by_name(path='/trinity/images/a$(id)', bare=True)),
    ('/config/cluster/import', {'osimage': [{'name': 'img', 'path': '/trinity/images/a$(id)'}]}),
    ('/config/cluster/import', {'osimagetag': [{'name': 'tag', 'initrdfile': 'a`id`'}]}),
    ('/config/cluster/import', {'osimage': [{'name': 'img', 'grab_exclude': '/proc/*, /etc;id'}]}),
    ('/config/osimage/img', _by_name(grab_exclude=['$(id)'])),
    ('/config/osimage/img', _by_name(path={'a': '$(id)'})),
    ('/config/osimage/img/_clone', _by_name(newosimage='img2', grab_filesystems=['$(id)'])),
    ('/config/cluster/import', {'osimage': [{'name': 'img', 'grab_exclude': ['$(id)']}]}),
    ('/config/cluster/import', {'OSImage': [{'name': 'img', 'path': '/trinity/images/a$(id)'}]}),
])
def test_a_route_refuses_a_bad_image_field_before_anything_is_stored_or_replicated(image_routes, route, body):
    code, answer, journal, stored = image_routes(route, body)
    assert (code, journal, stored) == (400, [], ('/trinity/images/img', 'img-1.tar.bz2')), answer
    assert 'field osimage.' in answer


def test_an_edit_that_sends_back_what_was_shown_is_still_stored(image_routes, tmp_path):
    """An edit form returns the path and the file names as GET gave them, a missing file's marks included."""
    shown = tmp_path / 'my image'
    shown.mkdir()
    code, answer, journal, stored = image_routes('/config/osimage/img', _by_name(
        path=str(shown), imagefile='!!my image-1.tar.bz2!!', kernelfile='!!my image-1-vmlinuz-6.12.38+deb13!!',
        initrdfile=None, grab_filesystems=_base64('/, /boot'), grab_exclude=_base64('/proc/*\n/var/log/*')))
    assert (code, stored[0]) == (204, str(shown)), answer
    assert [entry['function'] for entry in journal] == ['OSImage.update_osimage']
