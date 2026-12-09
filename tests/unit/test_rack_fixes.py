"""
Rack inventory and rack updates. A height of 0 is allowed for otherdevices (a PDU) only,
decided by the type posted for a new entry and by the table of an existing one. A rack
update the database refuses (a rename onto a name in use) is reported and stops there.
"""
import pytest


@pytest.fixture
def racks(db):
    """The rack tables and their device tables beside the db fixture's node table."""
    from utils.dbstructure import DBStructure
    from utils.helper import Helper
    for table in ['rack', 'rackinventory', 'switch', 'otherdevices', 'controller']:
        db.create(table, DBStructure().get_database_table_structure(table))
    db.insert('otherdevices', Helper().make_rows({'name': 'pdu01'}))
    db.insert('node', Helper().make_rows({'name': 'node001'}))
    return db


def inventory(*devices):
    return {'config': {'rack': {'inventory': list(devices)}}}


def test_a_new_otherdevice_may_have_0_height(racks):
    from base.rack import Rack

    status, message = Rack().update_inventory(inventory({'name': 'pdu01', 'type': 'otherdevices', 'height': 0}))

    assert status, message
    rows = racks.get_record(table='rackinventory', where="tableref = 'otherdevices'")
    assert [str(row['height']) for row in rows] == ['0']


def test_a_new_node_may_not_have_0_height(racks):
    from base.rack import Rack

    status, message = Rack().update_inventory(inventory({'name': 'node001', 'type': 'node', 'height': 0}))

    assert not status
    assert 'not allowed to have 0 height' in message
    assert not racks.get_record(table='rackinventory')


def test_an_existing_node_posted_as_otherdevice_may_not_have_0_height(racks):
    from base.rack import Rack
    assert Rack().update_inventory(inventory({'name': 'node001', 'type': 'node', 'height': 1}))[0]

    status, message = Rack().update_inventory(inventory({'name': 'node001', 'type': 'otherdevices', 'height': 0}))

    assert not status
    assert 'not allowed to have 0 height' in message


def test_renaming_a_rack_onto_an_existing_name_is_refused_and_writes_nothing_further(racks):
    from base.rack import Rack
    for name in ['r1', 'r2']:
        assert Rack().update_rack(name, {'config': {'rack': {name: {}}}})[0]
    body = {'config': {'rack': {'r1': {'newrackname': 'r2', 'devices': [
        {'name': 'pdu01', 'type': 'otherdevices', 'position': 3}]}}}}

    status, message = Rack().update_rack('r1', body)

    assert not status
    assert message.startswith('Invalid request:')
    assert sorted(row['name'] for row in racks.get_record(table='rack')) == ['r1', 'r2']
    assert not racks.get_record(table='rackinventory')
