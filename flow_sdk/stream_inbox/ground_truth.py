"""The ground truth of the message tag classifier: the messages whose tag a person confirmed.

Written when a person applies a classification or corrects a message, read by the classifier's eval.
"""
from __future__ import annotations

from typing import Callable

from flow_sdk.core.log_dataset import KeptDataset, rows, spawn
from flow_sdk.schema.data_spec.layout import ROWS_DIR
from flow_sdk.schema.data_spec.stream_inbox_classification_spec import tags_under

GROUND_TRUTH = KeptDataset(
    "stream-inbox-tags", "StreamInboxTags", "stream_inbox.tags.dataset",
    "Stream Inbox messages with the tag a person confirmed: applied classifications and later corrections. "
    "The ground truth the tag classifier's eval runs on. Kept on this instance, never in a project.",
)


async def truth_row(message, tag: str, source: str) -> dict:
    """``message`` belongs under ``tag`` ('' = no tag fits): its ground-truth row, keyed by the message."""
    from flow_sdk.stream_inbox.message_subject import message_state  # noqa: PLC0415
    from flow_sdk.stream_inbox.message_tags import message_context  # noqa: PLC0415

    # ``message_state``: a person applied this by hand, so a message they sent themselves is labelled too.
    return {
        "key": str(message.id),
        "kind": "eval",
        "input": (await message_context(message_state(message))).model_dump(mode="json"),
        "ground_truth": {"tag": tag},
        "data": {"source": source, "conversation_id": str(getattr(message, "conversation_id", "") or "")},
    }


async def truth() -> dict:
    """``{dataset_id, tags: {message id: confirmed tag}}`` -- '' is "no tag fits"; no dataset before the first row."""
    from flow_sdk.builtin.dataset import Dataset  # noqa: PLC0415

    folder = GROUND_TRUTH.folder()
    if not (folder / "dataset.json").is_file():
        return {"dataset_id": None, "tags": {}}
    indexed = await GROUND_TRUTH.indexed()
    held = Dataset.at(folder)
    tags = {row.name: ((held.row(row.name).get("ground_truth") or {}).get("tag") or "") for row in rows(folder)}
    return {"dataset_id": str(indexed.id) if indexed is not None else None, "tags": tags}


async def relabel(key: str, change: Callable[[str], str]) -> None:
    """The confirmed tag of one message through ``change``: its tag was renamed, the label did not change."""
    from flow_sdk.builtin.dataset import Dataset  # noqa: PLC0415

    held = Dataset.at(GROUND_TRUTH.folder()).row(key)
    label = held.get("ground_truth") or {}
    await GROUND_TRUTH.put_many([{**{k: held[k] for k in ("kind", "input", "data") if k in held},
                                  "key": key, "ground_truth": {**label, "tag": change(label.get("tag") or "")}}])


def moderated(message) -> None:
    """A person changed a message's tags: when it is labelled, its ground truth follows (in the background).
    One stat for the usual case -- a message nobody labelled."""
    if message is None or not (GROUND_TRUTH.folder() / ROWS_DIR / str(message.id)).is_dir():
        return
    from flow_sdk.stream_inbox.message_tags import settings  # noqa: PLC0415

    mine = tags_under(message.tags, settings().root)

    async def follow():
        await GROUND_TRUTH.put_many([await truth_row(message, mine[0] if mine else "", "person")])

    spawn(follow())
