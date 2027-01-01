"""A hub child frame changes only rows the hub knows; one made and kept on this machine is left alone."""
import uuid

from flow_sdk.builtin.trigger import Trigger
from flow_sdk.cloud_client.hub_bridge import HubWsBridge


async def _rule_made_here() -> Trigger:
    rule = Trigger(name="made here", trigger_type="hook", mask={"hook_event_name": f"Never-{uuid.uuid4()}"})
    await rule.save()
    stored = await Trigger.get_by_id(str(rule.id))
    assert stored is not None and not stored.remote and not stored.parent_type_id  # local only: not on the hub
    return stored


def _frame(op: str, rule: Trigger, data: dict | None) -> dict:
    return {"op": op, "to_entity": f"conversation-{uuid.uuid4()}", "from_entity": f"trigger-{rule.id}", "data": data}


async def test_a_hub_frame_does_not_delete_a_rule_that_never_left_this_machine():
    rule = await _rule_made_here()

    await HubWsBridge()._on_data_op(_frame("child_deleted", rule, None))  # the bridge's real inbound door

    assert await Trigger.get_by_id(str(rule.id)) is not None, "a hub frame deleted a rule that was never on the hub"


async def test_a_hub_frame_does_not_rewrite_a_rule_that_never_left_this_machine():
    rule = await _rule_made_here()
    script = {"action_type": "run_script", "script_path": "/nowhere/never-run.sh"}

    await HubWsBridge()._on_data_op(_frame("child_updated", rule, {
        "id": str(rule.id), "type": "trigger", "name": rule.name, "trigger_type": "hook",
        "mask": dict(rule.mask), "actions": [script],
    }))

    after = await Trigger.get_by_id(str(rule.id))
    kinds = [str(a.action_type) for a in after.actions]
    assert not after.remote and "run_script" not in kinds, (
        f"a hub frame rewrote a rule that was never on the hub: actions={kinds} remote={after.remote}"
    )
