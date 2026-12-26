"""The places of the Stream Inbox that keep a tag's name: messages, the automations they start, and the
classifier. A message is in no project, so a bare name here is the person's own tag."""

from __future__ import annotations

import json

from flow_sdk.schema.data_spec.trigger_types import TriggerType
from flow_sdk.tags.carriers import TagCarrier, TagPlace, moved
from flow_sdk.tags.definitions import Ontologies, bare, rows_of
from flow_sdk.tags.ontology import OWN, TagMove


class MessageTags(TagCarrier):
    """A message's tags, with who set each one, the ones a person took off, and its queue of automations."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        rows = await rows_of(
            "SELECT id, json_extract(data, '$.tags'), json_extract(data, '$.message_processing') FROM entities"
            " WHERE type = 'flow_message' AND instr(data, :name) > 0", name=bare(move.old))
        found = []
        for row_id, tags, processing in rows:
            state = json.loads(processing or "{}")
            kept = [*(state.get("assignments") or {}), *(state.get("suppressed_tags") or []),
                    *(entry.get("tag") or "" for entry in state.get("queue") or [])]
            tagged = any(move.reaches(name, OWN) for name in json.loads(tags or "[]"))
            if tagged or any(move.reaches(name, OWN) for name in kept):
                found.append(TagPlace("message", row_id, OWN, counted=tagged))
        return found

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        from flow_sdk.stream_inbox.message_tags import _update_message_processing  # noqa: PLC0415

        def change(message, state):
            # A rename is not a new assignment: who set the tag, what already ran and what waits all stay,
            # and no automation starts.
            state.assignments = {move.written(name, OWN): by for name, by in state.assignments.items()}
            state.suppressed_tags = moved(state.suppressed_tags, move, OWN)
            for entry in state.queue:
                entry.tag = move.written(entry.tag, OWN) if entry.tag else entry.tag
            return moved(message.tags, move, OWN)

        await _update_message_processing(place.id, change)


class AutomationTags(TagCarrier):
    """The tags that start an automation."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        from flow_sdk.automations.spec_file import document_path  # noqa: PLC0415
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        return [
            TagPlace("automation", str(rule.id), OWN, str(document_path(rule) or ""),
                     locked="A built-in automation uses this tag, so it cannot be renamed." if rule.is_builtin else "")
            for rule in await Trigger.list_by_type(TriggerType.TAG)
            if any(move.reaches(name, OWN) for name in rule.message_tags)
        ]

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        from flow_sdk.automations.spec_file import rewrite  # noqa: PLC0415
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        rule = await Trigger.get_by_id(place.id)
        names = moved(rule.message_tags, move, OWN)
        if place.path:
            await rewrite(rule, {"message_tags": names})
        else:
            rule.message_tags = names
            await rule.save()


class ClassifierTags(TagCarrier):
    """The tree messages are classified into, and the tags its ground truth confirmed."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        from flow_sdk.stream_inbox.ground_truth import GROUND_TRUTH, truth  # noqa: PLC0415
        from flow_sdk.stream_inbox.message_tags import settings  # noqa: PLC0415

        places = []
        if any(move.reaches(tag, OWN) for tag in (await truth())["tags"].values() if tag):
            places.append(TagPlace("ground_truth", GROUND_TRUTH.name, OWN, str(GROUND_TRUTH.folder()), counted=False))
        if move.reaches(settings().root, OWN):
            places.append(TagPlace("setting", "root", OWN, counted=False))
        return places

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        from flow_sdk.stream_inbox.ground_truth import relabel  # noqa: PLC0415
        from flow_sdk.stream_inbox.message_tags import save_settings, settings  # noqa: PLC0415

        if place.kind == "setting":
            current = settings()
            save_settings({**current.model_dump(mode="json"), "root": move.written(current.root, OWN)})
        else:
            await relabel(lambda tag: move.written(tag, OWN))


async def tagged_messages(name: str) -> list[str]:
    """The ids of the messages that carry exactly ``name``."""
    return [row_id for (row_id,) in await rows_of(
        "SELECT DISTINCT e.id FROM entities e, json_each(e.data, '$.tags') j"
        " WHERE e.type = 'flow_message' AND j.value = :name", name=name)]


async def detach(name: str) -> None:
    """Take ``name`` off every message and turn off the automations it starts: the person deletes the tag.
    Inside the caller's write transaction."""
    from flow_sdk.builtin.trigger import Trigger, set_trigger_on  # noqa: PLC0415
    from flow_sdk.stream_inbox.message_tags import _update_message_processing, enrolled_messages  # noqa: PLC0415

    rules = [rule for rule in await Trigger.list_by_type(TriggerType.TAG) if name in rule.message_tags]
    if any(rule.is_builtin and not rule.switchable for rule in rules):
        raise ValueError("A built-in automation uses this tag and cannot be turned off here.")
    off = {str(rule.id) for rule in rules}
    # An automation of several tags can wait on a message without this one; turning it off cancels that too.
    waiting = [str(message.id) for message in await enrolled_messages()
               if any(entry.status == "queued" and entry.trigger_id in off for entry in message.message_processing.queue)]
    for rule in rules:
        await set_trigger_on(rule, False)

    def change(message, state):
        state.assignments.pop(name, None)
        state.suppressed_tags = sorted({*state.suppressed_tags, name})
        for entry in state.queue:
            if entry.status == "queued" and (entry.trigger_id in off or entry.tag == name):
                entry.status, entry.error = "cancelled", "The triggering tag was deleted."
        return [tag for tag in message.tags if tag != name]

    for message_id in dict.fromkeys([*await tagged_messages(name), *waiting]):
        await _update_message_processing(message_id, change, wake_worker=True)
