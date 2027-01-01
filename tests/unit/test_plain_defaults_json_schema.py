"""The schema generator's short way for plain defaults writes what pydantic writes."""

from __future__ import annotations

from datetime import timedelta
from enum import Enum
from typing import Any, Optional

import pytest
from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema

from flow_sdk.db.drivers.db_base_record import PlainDefaultsJsonSchema

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


class Colour(str, Enum):
    RED = "red"


class Inner(BaseModel):
    size: int = 1


class Defaults(BaseModel):
    none: Optional[str] = None
    text: str = "a"
    flag: bool = True
    count: int = 3
    ratio: float = 0.5
    items: list[str] = []
    filled: list[Any] = [1, "b", None]
    empty: dict[str, int] = {}
    mapping: dict[str, Any] = {"a": [1]}
    pair: tuple[int, ...] = ()
    colour: Colour = Colour.RED
    wait: timedelta = timedelta(seconds=5)
    inner: Inner = Inner(size=2)


@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_the_schema_is_the_one_pydantic_writes(mode):
    ours = Defaults.model_json_schema(schema_generator=PlainDefaultsJsonSchema, mode=mode)
    assert ours == Defaults.model_json_schema(schema_generator=GenerateJsonSchema, mode=mode)
