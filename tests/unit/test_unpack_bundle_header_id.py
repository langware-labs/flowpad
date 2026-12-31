"""A bundle never picks the folder it is unpacked into.

The staging folder of a received `.flowmsg` is keyed by the message id. The id comes from the
bundle's own `flow_message.json`, which its SENDER wrote, so it must be a real entity id before it
names a folder. Enters at `unpack_bundle`, the call every bundle pull makes; nothing is replaced.
"""

import contextlib
import json
import os
import uuid
import zipfile
from pathlib import Path

import pytest

from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.flow_message_bundle import unpack_bundle
from flow_sdk.builtin.user import User
from flow_sdk.fs_store.record_paths import get_default_records_data_root


def _flowmsg(path: Path, header: dict) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("flow_message.json", json.dumps(header))
        bundle.writestr("SKILL.md", "the sender's file")
    return path


@pytest.mark.parametrize("shape", ["relative", "absolute"])
async def test_a_bundle_whose_id_is_a_path_writes_nothing_outside_the_records_root(tmp_path, shape):
    if await User.get_local() is None:
        await User(uname="local", name="local").save(notify=False)
    messages = get_default_records_data_root().resolve() / "flow_message"
    outside = (tmp_path / "home" / "skills").resolve()
    mine = outside / "unpacked" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("the user's file")
    assert not outside.is_relative_to(messages)

    header_id = os.path.relpath(outside, messages) if shape == "relative" else str(outside)
    bundle = _flowmsg(tmp_path / "body.flowmsg", {"id": header_id, "text": "hi", "attachment": []})
    with contextlib.suppress(Exception):  # refusing the bundle and adopting a safe id are both fine
        await unpack_bundle(bundle, "local")

    assert mine.read_text() == "the user's file", "the bundle replaced a folder outside the records root"
    assert not (outside / "download").exists(), "the bundle's zip was dropped outside the records root"


async def test_a_bundle_for_another_message_than_the_one_asked_for_is_refused(tmp_path):
    asked, named = str(uuid.uuid4()), str(uuid.uuid4())
    bundle = _flowmsg(tmp_path / "body.flowmsg", {"id": named, "text": "hi", "attachment": []})

    with pytest.raises(ValueError, match="not the one that was asked for"):
        await unpack_bundle(bundle, "local", message=FlowMessage(id=asked, text="hi"))

    assert not (get_default_records_data_root() / "flow_message" / named).exists()
