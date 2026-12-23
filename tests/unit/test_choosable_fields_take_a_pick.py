"""Every field a driver offers a picker for accepts what the picker saves.

The form stores a pick as ``{id, name}`` (``ChoiceEntry``); a ``Config`` field typed as plain text refuses it,
so the source cannot be saved from the form at all.
"""

import json
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.config import ChoiceEntry

ASSETS = Path(__file__).resolve().parents[2] / "flow_sdk" / "system_projects" / "flowpad_assistant" / "agentic-assets"


async def _choosable() -> list[tuple[str, type, str]]:
    out = []
    for path in sorted(ASSETS.glob("data_driver/*/data_driver.json")):
        offered = [k for k, hints in (json.loads(path.read_text()).get("config") or {}).items() if hints.get("choices")]
        if offered:
            driver = await DataDriver.get(path.parent.name)
            out += [(driver.name, driver.config_cls, field) for field in offered]
    return out


async def test_a_picked_choice_is_a_valid_value_of_its_field():
    fields = await _choosable()
    assert fields, "no shipped driver offers a picker: the scan found nothing"
    refused = []
    for name, config, field in fields:
        try:
            TypeAdapter(config.model_fields[field].annotation).validate_python(ChoiceEntry(id="x", name="X").model_dump())
        except ValidationError:
            refused.append(f"{name}.{field}")
    assert not refused, f"a pick cannot be saved in {refused}: type the field Union[str, ChoiceEntry], read it with choice_id"
