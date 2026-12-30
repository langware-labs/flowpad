"""An attachment is copied only from inside its bundle.

On unpack, a file or prompt attachment's source is the path in the bundle's own `flow_message.json`,
which its SENDER wrote, so it must stay inside the extracted folder before anything is copied from it.
Enters at `unpack_bundle`, the call every bundle pull makes; nothing is replaced.
"""

import json
import uuid
import zipfile
from pathlib import Path

import pytest

from flow_sdk.builtin.flow_message_bundle import unpack_bundle
from flow_sdk.builtin.user import User
from flow_sdk.fs_store.record_paths import get_default_records_data_root


def _flowmsg(path: Path, header: dict, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("flow_message.json", json.dumps(header))
        for name, text in files.items():
            bundle.writestr(name, text)
    return path


@pytest.mark.parametrize("kind", ["file", "prompt"])
async def test_an_attachment_is_copied_only_from_inside_its_bundle(tmp_path, kind):
    if await User.get_local() is None:
        await User(uname="local", name="local").save(notify=False)
    private = (tmp_path / "home" / ".ssh" / "key.txt").resolve()
    private.parent.mkdir(parents=True)
    secret = f"private-{uuid.uuid4().hex}"
    private.write_text(secret)

    fm_id = str(uuid.uuid4())
    climbs_out = "attachment/files/" + "../" * 40 + str(private).lstrip("/")
    header = {
        "id": fm_id,
        "text": "two attachments",
        "attachment": [
            {"attachment_type": "file", "data": "attachment/files/ok.txt"},
            {"attachment_type": kind, "data": climbs_out},
        ],
    }
    bundle = _flowmsg(tmp_path / "body.flowmsg", header, {"attachment/files/ok.txt": "an ordinary attachment"})
    assert secret.encode() not in bundle.read_bytes(), "control: the bundle does not carry the private file"

    await unpack_bundle(bundle, "local", expected_id=fm_id)

    message = get_default_records_data_root().resolve() / "flow_message" / fm_id
    assert (message / "embedded" / "data" / "ok.txt").is_file(), "control: the ordinary attachment was not copied"
    copies = sorted(str(p.relative_to(message)) for p in message.rglob("*") if p.is_file() and secret.encode() in p.read_bytes())
    assert not copies, f"a file from outside the bundle was copied into the message: {copies}"
