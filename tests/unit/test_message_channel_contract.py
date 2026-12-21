"""The message channel contract (``docs/message_channels.md``): one base, one capabilities value with every
field stated, and a loader that refuses a channel whose value and code disagree."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.base import Family
from flow_sdk.sources.capabilities import ChannelCapabilitiesSpec
from flow_sdk.sources.families import MessageChannel, capability_problems
from flow_sdk.sources.testing.capabilities import no_capabilities

DRIVERS = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver"


def _channels() -> list[str]:
    names = sorted(p.name for p in DRIVERS.iterdir() if (p / "data_driver.json").is_file())
    return [n for n in names if getattr(DataDriver.loaded(n).cls, "family", None) is Family.MESSAGE]


@pytest.mark.parametrize("name", _channels())
def test_every_shipped_channel_declares_capabilities_its_code_agrees_with(name):
    cls = DataDriver.loaded(name).cls
    assert issubclass(cls, MessageChannel)
    assert capability_problems(cls) == []


def test_a_capabilities_value_has_no_defaults():
    stated = no_capabilities().model_dump()
    for field in ChannelCapabilitiesSpec.model_fields:
        with pytest.raises(ValidationError):
            ChannelCapabilitiesSpec(**{k: v for k, v in stated.items() if k != field})


def test_a_channel_states_a_folded_flag_only_in_its_capabilities():
    with pytest.raises(TypeError, match="replies"):

        class _Stray(MessageChannel):
            replies = False


def test_a_channel_with_no_value_of_its_own_or_one_its_code_contradicts_is_named():
    class _Base(MessageChannel):
        capabilities = no_capabilities()

    class _Inherits(_Base):
        pass

    class _Reacts(MessageChannel):
        capabilities = no_capabilities(verify=True)

        async def react(self, target, emoji):  # Reacting, undeclared
            ...

        async def unreact(self, target, emoji=""):
            ...

    assert capability_problems(_Inherits) == ["_Inherits declares no `capabilities` of its own"]
    assert capability_problems(_Reacts) == [
        "_Reacts: `reactions_out` is not declared but Reacting is present",
        "_Reacts: `verify` is declared but Verifiable is missing",
    ]
