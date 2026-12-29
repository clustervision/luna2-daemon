"""
The MTU belongs to the parent of a VLAN: one parent may serve several, and all of them follow it.
An interface that carries a VLAN itself is that parent, also when it names itself as vlan_parent.
"""
import pytest

from regression.test_bond_vlan_render import NM_DISTRIBUTIONS, db, rendered_files, seed

pytestmark = pytest.mark.regression


@pytest.fixture(params=['node', 'group'])
def interface(request, db):
    """Configure an interface of a node or of a group, and read what is stored for it."""
    from utils.config import Config
    seed(db, 'redhat', '9', [])
    table = f'{request.param}interface'

    def configure(name, **columns):
        if request.param == 'group':
            return Config().group_interface_config(1, name, network='cluster', **columns)
        return Config().node_interface_config(1, name, **columns)

    def stored(name):
        rows = db.get_record(table=table, where=f"interface='{name}'")
        return rows[0] if rows else None
    return configure, stored


def test_an_interface_that_is_its_own_parent_takes_an_mtu(interface):
    configure, stored = interface
    ok, message = configure('ens4', vlanid='1152', vlan_parent='ens4', mtu='9000')
    assert ok, message
    assert stored('ens4')['mtu'] == '9000'
    ok, message = configure('ens4', mtu='8000')
    assert ok, message
    assert stored('ens4')['mtu'] == '8000'


def test_naming_itself_as_parent_keeps_the_mtu(interface):
    configure, stored = interface
    configure('ens4', vlanid='1152', mtu='9000')
    assert configure('ens4', vlan_parent='ens4')[0]
    assert stored('ens4')['mtu'] == '9000'


def test_a_vlan_on_another_parent_is_refused_and_told_where(interface):
    configure, stored = interface
    ok, message = configure('ens4.1153', vlanid='1153', vlan_parent='ens4', mtu='9000')
    assert not ok and 'with a vlan_parent' in message
    assert stored('ens4.1153') is None
    assert message.endswith('Set the MTU on parent interface ens4')
    configure('ens4.1153', vlanid='1153', vlan_parent='ens4')
    ok, message = configure('ens4.1153', mtu='9000')
    assert not ok and message.endswith('Set the MTU on parent interface ens4')
    assert stored('ens4.1153')['mtu'] is None


def test_moving_to_another_parent_still_clears_the_mtu(interface):
    configure, stored = interface
    configure('ens5', vlanid='1154', mtu='9000')
    assert configure('ens5', vlan_parent='ens4')[0]
    assert stored('ens5')['mtu'] is None


def test_several_vlans_leave_the_parent_and_each_other_alone(interface):
    configure, stored = interface
    configure('ens4', vlanid='1152', vlan_parent='ens4', mtu='9000')
    configure('ens4.1153', vlanid='1153', vlan_parent='ens4')
    configure('ens4.1154', vlanid='1154', vlan_parent='ens4')
    parent, other = stored('ens4'), stored('ens4.1154')
    assert configure('ens4.1153', vlanid='1163')[0]
    assert stored('ens4') == parent and stored('ens4.1154') == other


@pytest.mark.parametrize('distribution,osrelease', NM_DISTRIBUTIONS + [('ubuntu', '24')])
def test_its_own_name_as_parent_renders_as_no_parent(db, distribution, osrelease):
    child = ({'interface': 'ens4.1153', 'vlanid': '1153', 'vlan_parent': 'ens4'}, '10.142.0.5')
    port = {'interface': 'ens4', 'vlanid': '1152', 'mtu': '9000'}
    seed(db, distribution, osrelease, [(port, '10.141.0.5'), child])
    without = rendered_files(distribution, osrelease)
    db.update('nodeinterface', [{'column': 'vlan_parent', 'value': 'ens4'}],
              [{'column': 'interface', 'value': 'ens4'}])
    named = rendered_files(distribution, osrelease)
    assert {name: named[name] for name in named if name} == {name: without[name] for name in without if name}
    assert 'mtu' in named['ens4'][1] and '9000' in named['ens4'][1]
