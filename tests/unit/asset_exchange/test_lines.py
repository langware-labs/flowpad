"""What a conversation shows for an asset, from its messages and from what is on this machine. No database, no hub."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import flow_sdk.asset_exchange
from flow_sdk.asset_exchange.reading import Facts, line_of, read
from flow_sdk.builtin.flow_message import FlowMessage, value_attachment
from flow_sdk.schema.data_spec.asset_exchange_spec import ExchangedAsset

ASSET = ExchangedAsset(typeid="skill-11111111-aaaa-4bbb-9ccc-000000000001", name="release-notes")
OTHER = "skill-11111111-aaaa-4bbb-9ccc-000000000002"
PEOPLE = {"me": "Noa Bar", "dana": "Dana Levi", "omer": "Omer Katz"}


def message(n: int, said: str, *, asset=ASSET, attached=None, sent=None, body="ready") -> FlowMessage:
    """``"dana share"`` → the n-th message of the conversation."""
    who, what = said.split()
    value = {"asset": asset.model_dump(mode="json")} | ({"sent": sent or asset.typeid} if what == "share" else {})
    files = [{"attachment_type": "type_id", "data": attached or asset.typeid}] if what in ("share", "file") else []
    values = [value_attachment(f"asset_{what}", asset.id, value)] if what != "file" else []
    return FlowMessage(
        id=f"22222222-aaaa-4bbb-9ccc-{n:012d}", sender_id=who, sender_name=PEOPLE[who], text=said, body_status=body,
        attachment=[*values, *files],
    )


HERE, HUB = Facts(local=ASSET.typeid), Facts(on_hub=True, published_by="Dana Levi")

TABLE = {
    "nobody has said where it is": (["dana need"], Facts(asking_hub=True), dict(state="checking")),
    "nowhere to be found": (["dana need"], Facts(), dict(state="not_found", requesters=[])),
    "I have it, nobody asked": (["dana need"], HERE, dict(state="available", requesters=[], removable=False)),
    "on the hub": (["dana need"], HUB, dict(state="install", source="hub", source_name="Dana Levi")),
    "shared here": (["dana need", "dana share"], Facts(), dict(state="install", source="conversation", source_name="Dana Levi")),
    "the hub comes first": (["dana need", "omer share"], HUB, dict(state="install", source="hub", source_name="Dana Levi")),
    "shared, and the hub is still asked": (["dana share"], Facts(asking_hub=True), dict(state="checking")),
    "I asked": (["dana need", "me request"], Facts(), dict(state="requested", asks=["Noa Bar"], sent_to=["Dana Levi", "Omer Katz"])),
    "I asked twice": (["me request", "me request"], Facts(), dict(state="requested", asks=["Noa Bar"])),
    "somebody else asked": (["omer request"], Facts(), dict(state="not_found", asks=["Omer Katz"], sent_to=[])),
    "we both asked": (["omer request", "me request"], Facts(), dict(state="requested", asks=["Omer Katz", "Noa Bar"])),
    "asked of me": (["omer request"], HERE, dict(state="available", asks=["Omer Katz"], shared_with=[])),
    "I gave it": (["omer request", "me share"], HERE, dict(state="available", asks=[], shared_with=["Omer Katz"])),
    "somebody else gave it": (["omer request", "dana share"], HERE, dict(state="available", asks=[], shared_with=[])),
    "two gave it": (["dana share", "omer share"], Facts(), dict(state="install", source_name="Omer Katz")),
    "asked, and here after all": (["me request"], HERE, dict(state="available", asks=[])),
    "attached to an ordinary message": (["dana file", "omer need"], Facts(), dict(state="install", source_name="Dana Levi")),
    "installed from the hub": (["dana need"], Facts(local=ASSET.typeid, removable=True, on_hub=True, published_by="Dana Levi"), dict(state="available", source="hub", source_name="Dana Levi")),
    "their clock is behind mine": (["dana share", "me request"], Facts(), dict(state="install", asks=[])),
    "installing": (["dana share"], Facts(installing=True), dict(state="installing", source_name="Dana Levi")),
    "failed": (["dana share"], Facts(failure="the download stopped"), dict(state="failed", reason="the download stopped")),
    "failed, then found here": (["dana share"], Facts(local=ASSET.typeid, failure="x"), dict(state="available", reason="")),
}


@pytest.mark.parametrize("case", TABLE)
def test_the_line(case):
    said, facts, wanted = TABLE[case]
    [exchange] = read([message(n, s) for n, s in enumerate(said)], {"me"})
    line = line_of(exchange, facts, ["Dana Levi", "Omer Katz"])
    asks = wanted.pop("asks", None)
    assert {k: getattr(line, k) for k in wanted} == wanted
    assert asks is None or [p.name for p in line.requesters] == asks
    assert line.message_id.endswith("0" * 12), "the line stands after the first message that named the asset"
    assert line.needed == any(s.endswith("need") for s in said)


NOT_AN_ASSET_GIVEN = {
    "it attaches another asset": dict(attached=OTHER),
    "it says another asset is this one": dict(attached=OTHER, sent=OTHER),
    "another type": dict(sent="mcp-11111111-aaaa-4bbb-9ccc-000000000001", attached="mcp-11111111-aaaa-4bbb-9ccc-000000000001"),
    "its files are still going up": dict(body="uploading"),
    "its files never went up": dict(body="failed"),
}


@pytest.mark.parametrize("case", NOT_AN_ASSET_GIVEN)
def test_a_message_that_does_not_give_what_it_says_gives_nothing(case):
    [exchange] = read([message(0, "dana need"), message(1, "dana share", **NOT_AN_ASSET_GIVEN[case])], {"me"})
    assert exchange.shares == []


@pytest.mark.parametrize("value", ["{}", "not json", '{"asset": {"typeid": "skill-1", "name": "x"}}', '{"asset": 7}'])
def test_a_broken_value_is_no_value(value):
    broken = message(0, "dana request")
    broken.attachment[0].prompt_preview = value
    assert read([broken], {"me"}) == []


def test_an_attached_asset_nobody_named_has_no_line():
    assert read([message(0, "dana file")], {"me"}) == []


def test_what_is_not_an_asset_is_not_exchanged():
    person = ExchangedAsset(typeid="user-11111111-aaaa-4bbb-9ccc-000000000001", name="Dana")
    assert read([message(0, "omer request", asset=person)], {"me"}) == []


def test_it_knows_nothing_of_what_an_asset_is_used_for():
    """The module stands alone: no import of the conversation apps, from any file of it."""
    for path in Path(flow_sdk.asset_exchange.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in getattr(node, "names", [])] if isinstance(node, ast.Import) else []
            assert not [n for n in names if "nano_app" in n or "conversation_app" in n or "active_app" in n], path.name
