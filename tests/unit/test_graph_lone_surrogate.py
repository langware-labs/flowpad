"""A stored string with half an emoji (a lone UTF-16 surrogate, e.g. "\\ud83d" from text cut in a
JavaScript/Claude payload) must not turn a graph read into a 500.

On 2026-12-01 ``GET graph/flow_message`` and ``graph/agentic_process/<id>`` answered 500
"'utf-8' codec can't encode character '\\ud83d' ... surrogates not allowed" on such data.
"""

from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.builtin.flow_message import FlowMessage
from tests.unit._graph_client import call_local

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

LONE = "cut emoji \ud83d here"


async def _message(text: str) -> FlowMessage:
    m = FlowMessage(id=str(uuid.uuid4()), text=text, conversation_id=str(uuid.uuid4()))
    await m.save(notify=False)
    return m


async def test_get_by_id_with_a_lone_surrogate_answers():
    m = await _message(LONE)
    res = await call_local("GET", f"flow_message/{m.id}")
    assert res.status_code == 200, res.text
    assert res.json()["data"]["text"] == "cut emoji � here"


async def test_list_with_a_lone_surrogate_answers():
    m = await _message(LONE)
    flt = {"match": {"op": "$IN", "operands": ["id", [m.id]]}}
    res = await call_local("GET", "flow_message", params={"filter": json.dumps(flt)})
    assert res.status_code == 200, res.text
    assert [d["text"] for d in res.json()["data"]] == ["cut emoji � here"]


async def test_a_whole_emoji_is_kept():
    m = await _message("whole \U0001F600 emoji")
    res = await call_local("GET", f"flow_message/{m.id}")
    assert res.status_code == 200, res.text
    assert res.json()["data"]["text"] == "whole \U0001F600 emoji"
