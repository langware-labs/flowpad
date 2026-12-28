"""A rule the hub creates on this machine starts off and undecided: only the person here turns it on."""
import uuid

import pytest

from flow_sdk.builtin.trigger import Trigger
from flow_sdk.cloud_client.hub_bridge import HubWsBridge


@pytest.mark.parametrize("says", [{}, {"enabled": True, "decided": True}], ids=["says nothing", "says on"])
async def test_a_rule_that_arrives_from_the_hub_starts_off_and_undecided(says):
    rule_id = str(uuid.uuid4())
    frame = {
        "op": "child_created",
        "to_entity": f"conversation-{uuid.uuid4()}",
        "from_entity": f"trigger-{rule_id}",
        "data": {"id": rule_id, "type": "trigger", "name": "from the hub", "trigger_type": "hook",
                 "mask": {"hook_event_name": f"Never-{rule_id}"}, **says},
    }

    await HubWsBridge()._on_data_op(frame)

    rule = await Trigger.get_by_id(rule_id)
    assert rule is not None and rule.remote
    assert not rule.enabled and not rule.decided
