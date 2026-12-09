"""Remote control belongs to one instance: turning it on in one never locks another on the same computer, and each
instance registers on the hub as its own machine."""

from __future__ import annotations

from flow_sdk.core.compute import access_keys


def test_remote_control_set_up_in_one_instance_leaves_another_unlocked(monkeypatch):
    monkeypatch.setenv("FLOW_INSTANCE", "rc-scope-a")
    access_keys.set_node("compute_node-a", "@a", locked=True)
    assert access_keys.this_machine_locked()

    monkeypatch.setenv("FLOW_INSTANCE", "rc-scope-b")
    assert not access_keys.this_machine_locked()
    assert access_keys.read_state()["node_typeid"] is None


def test_each_instance_registers_as_its_own_machine(monkeypatch):
    monkeypatch.setenv("FLOW_INSTANCE", "rc-scope-a")
    a = access_keys.machine_id()
    monkeypatch.setenv("FLOW_INSTANCE", "rc-scope-b")
    b = access_keys.machine_id()
    assert a != b
    monkeypatch.setenv("FLOW_INSTANCE", "rc-scope-a")
    assert access_keys.machine_id() == a

