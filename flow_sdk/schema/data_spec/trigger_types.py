"""Filesystem contracts independent of application entities."""
from flow_sdk._compat import StrEnum


#: The seeded rule that stands for the message classifier (its ``uname``): the first entry of each
#: arriving message's queue, switched like any rule, never armed on the bus.
MESSAGE_CLASSIFIER = "builtin_message_classifier"

#: The tag a script trigger's background process posts to fire it (``flow trigger fire``), with the
#: trigger itself as the target. In ``user_app.*``, the one family the relay route takes from a
#: process outside Flowpad's code (``tags/relay.py``).
SCRIPT_FIRE_TAG = "user_app.trigger.fire"

#: What a script trigger does when its process ends, when the rule does not say.
DEFAULT_SCRIPT_RESTART = "on_exit"


def script_fire_target(trigger_id: str) -> str:
    """The target a script trigger's fire carries: the trigger itself. The row's ``tag_target`` and
    the envelope ``flow trigger fire`` posts are both built here, so they cannot drift apart."""
    from flow_sdk.tags.envelope import target_of  # noqa: PLC0415

    return target_of("trigger", trigger_id)


class TriggerType(StrEnum):
    """Discriminator for Trigger entities. New values: extend here + handle in lifecycle hooks."""

    HOOK = "hook"
    SCHEDULE = "schedule"
    FSOP = "fsop"
    # A unified-bus subscription (docs/flow-events.md phase 4): fires on
    # matching FlowEvents instead of files/cron/hooks.
    TAG = "tag"
