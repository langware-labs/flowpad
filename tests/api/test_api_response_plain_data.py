"""A response whose data is already plain JSON is encoded by the C encoder, not walked in Python.

``ApiResponse.model_dump`` runs ``jsonable_encoder`` over the whole payload: several Python calls for
every field of every row, on the event loop. Most handlers hand it rows they already dumped, where that
walk changes nothing. On the Q box (Dec 22, FLOWPAD-2438) a git status of 64,317 changed files and a
session transcript each held the loop for seconds that way.

Counted, never timed: ``jsonable_encoder`` calls made on the event loop's thread while the real route
answers, observed with ``sys.setprofile``. The count must not depend on how many rows the answer has.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import uuid
from collections import namedtuple
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path

import pytest
from fastapi.encoders import jsonable_encoder
from httpx import AsyncClient
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse, Response

from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.responses.response import ApiPageResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.server.routes.graph import _rendered_once

MANY = 200
ERROR_PREVIEW = 300

Counted = namedtuple("Counted", ["data", "encoder_calls"])


async def _get_counting_encoder_calls(client: AsyncClient, url: str, **params: str) -> Counted:
    """GET ``url`` in-process; the app runs on this thread's event loop, so the profile hook sees it all."""
    encoder = jsonable_encoder.__code__
    calls = 0

    def count(frame, event, _arg) -> None:
        nonlocal calls
        if event == "call" and frame.f_code is encoder:
            calls += 1

    sys.setprofile(count)
    try:
        response = await client.get(url, params=params)
    finally:
        sys.setprofile(None)
    assert response.status_code == 200, response.text[:ERROR_PREVIEW]
    return Counted(response.json()["data"], calls)


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_item_work.rules: FAILING? read this tag's rules first; encode
#       plain data with json.dumps, not jsonable_encoder
# flowpad:endcapsule tag
async def test_git_status_encoding_does_not_grow_with_the_changed_files(
    bootstrapped_client, bootstrap_payload, tmp_path: Path
):
    subprocess.run(["git", "-C", str(tmp_path), "init"], check=True, capture_output=True)
    url = f"/api/v1/graph/compute_node/{bootstrap_payload['default_compute_node']['id']}/git-ops/status"

    (tmp_path / "first.txt").write_text("x")
    few = await _get_counting_encoder_calls(bootstrapped_client, url, workdir=str(tmp_path))
    for n in range(MANY):
        (tmp_path / f"new-{n}.txt").write_text("x")
    many = await _get_counting_encoder_calls(bootstrapped_client, url, workdir=str(tmp_path))

    assert (len(few.data["files"]), len(many.data["files"])) == (1, 1 + MANY)
    assert many.encoder_calls == few.encoder_calls


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_item_work.rules: FAILING? read this tag's rules first; encode
#       plain data with json.dumps, not jsonable_encoder
# flowpad:endcapsule tag
async def test_transcript_encoding_does_not_grow_with_the_entries(bootstrapped_client):
    folder = get_instance_settings().claude_projects_dir / f"plain-data-{uuid.uuid4()}"
    folder.mkdir(parents=True)

    async def read_session(prompts: int) -> Counted:
        session_id = str(uuid.uuid4())
        lines = [
            json.dumps(
                {
                    "type": "user",
                    "sessionId": session_id,
                    "uuid": str(uuid.uuid4()),
                    "timestamp": "2026-12-22T10:34:00.000Z",
                    "cwd": str(folder),
                    "message": {"role": "user", "content": f"prompt {n}"},
                }
            )
            for n in range(prompts)
        ]
        (folder / f"{session_id}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return await _get_counting_encoder_calls(
            bootstrapped_client, f"/api/v1/workers/claude/{session_id}/transcript"
        )

    few, many = await read_session(1), await read_session(MANY)

    assert len(many.data["entries"]) - len(few.data["entries"]) == MANY - 1
    assert many.encoder_calls == few.encoder_calls


class _Colour(Enum):
    RED = "red"


class _Named(str, Enum):
    A = "a"


@dataclasses.dataclass
class _Point:
    x: int
    path: Path


class _Aliased(BaseModel):
    some_field: datetime = Field(serialization_alias="someField")
    extra: dict = {}


_NOW = datetime(2026, 12, 22, 10, 34, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {"rows": [{"a": 1, "b": None, "c": 1.0, "d": True, "e": "é \" \\ \n"}], 1: "int key", None: "none key"},
        [_Aliased(some_field=_NOW, extra={"_sa_state": 1, "kept": {1}}), _Point(1, Path("x"))],
        {"when": _NOW, "id": uuid.UUID(int=1), "n": Decimal("1.5"), "raw": b"bytes", "set": {1}, "tuple": (1, 0)},
        {_Colour.RED: _Colour.RED, _Named.A: _Named.A},
        {uuid.UUID(int=1): "uuid key", _NOW: "date key"},
        {"_sa_instance_state": 1, "kept": [{"x": 1, "_sa": 1}], "text": '{"_sa": 1}'},
        {"half an emoji": "\ud83d"},
    ],
)
def test_the_body_is_the_one_the_python_walk_produced(data):
    page = ApiPageResponse(data=data, has_more=True, next_offset=1)
    page.warnings = [{"error_code": "partial", "message": "one row"}]
    for response in (ApiSuccessResponse(data=data), ApiResponse(data=data, request_id="r1"), page):
        walked = json.dumps(response.model_dump(), ensure_ascii=False, separators=(",", ":"))
        assert _rendered_once(response, Response()).body == walked.replace("\ud83d", "\ufffd").encode("utf-8")


def test_a_number_json_cannot_hold_is_still_refused():
    response = ApiSuccessResponse(data={"n": float("nan")})
    with pytest.raises(ValueError):
        JSONResponse(response.model_dump())
    with pytest.raises(ValueError):
        _rendered_once(response, Response())
