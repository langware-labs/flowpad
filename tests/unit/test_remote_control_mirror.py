"""The hub's copy of a Remote control conversation stays at the hub on a remote-controlled machine."""

from flow_sdk.core.compute import remote_control_mirror as mirror


def test_a_hub_remote_control_row_is_hub_only_on_a_controlled_machine():
    assert mirror.hub_only_row({"id": "c1", "kind": "remote_control"}, controlled=True) is True


def test_the_same_row_is_mirrored_on_a_machine_that_is_not_controlled():
    assert mirror.hub_only_row({"id": "c1", "kind": "remote_control"}, controlled=False) is False


def test_any_other_conversation_is_mirrored_on_a_controlled_machine():
    for kind in ("direct", "helpdesk", "it", None):
        assert mirror.hub_only_row({"id": "c1", "kind": kind}, controlled=True) is False
    assert mirror.hub_only_row(None, controlled=True) is False


def test_the_kind_is_the_one_the_conversation_model_names():
    from flow_sdk.builtin.conversation import ConversationKind

    assert mirror.KIND == ConversationKind.REMOTE_CONTROL.value


def test_a_machine_with_no_store_is_not_controlled(tmp_path):
    assert mirror.controlled_machine(tmp_path / "remote_control.json") is False


def test_a_machine_set_up_for_remote_control_is_controlled(tmp_path):
    from flow_sdk.core.compute import access_keys

    path = tmp_path / "remote_control.json"
    access_keys.set_node("compute_node-n1", "box", locked=True, path=path)
    assert mirror.controlled_machine(path) is True


def test_a_machine_connected_with_flow_connect_is_not_controlled(tmp_path):
    from flow_sdk.core.compute import access_keys

    path = tmp_path / "remote_control.json"
    access_keys.set_node("compute_node-n1", "box", path=path)
    assert mirror.controlled_machine(path) is False


async def test_a_message_of_an_unknown_conversation_is_kept_on_a_machine_that_is_not_controlled(tmp_path):
    assert await mirror.hub_only_conversation("some-conversation", tmp_path / "remote_control.json") is False

