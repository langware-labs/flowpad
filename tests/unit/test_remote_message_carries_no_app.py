"""1228-AUTHZ-2 root cause: a new message from the hub keeps fields only this machine may set."""
import uuid

from flow_sdk.app.actions.materialize_flow_message import materialize_flow_message
from flow_sdk.builtin.conversation import Conversation


async def test_a_new_message_from_the_hub_is_not_an_app_message_of_this_machine():
    conversation = await Conversation(id=str(uuid.uuid4()), title="rca").save(notify=False)
    message = {"id": str(uuid.uuid4()), "type": "flow_message", "text": "hello", "app": {"header": "x"}}

    row = await materialize_flow_message(message, str(conversation.id), someone_typeid=None, remote=True, notify=False)

    assert row.remote and row.text == "hello"
    assert row.app is None, "the sender's `app` was stored on a new remote row: it now counts as an app posted here"
