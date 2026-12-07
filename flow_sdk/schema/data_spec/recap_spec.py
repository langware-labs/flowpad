"""``session.recap`` — where a session stands, and what a person could do next.

One line to decide on, and at most three suggestions. A suggestion's ``label`` is
written to be a button's text (three words at most); its ``description`` is the one
line sent to the session as a prompt when the button is clicked.
"""

from typing import ClassVar

from pydantic import Field, field_validator

from flow_sdk.schema.data_spec.spec import DataSpec

MAX_SUGGESTIONS = 3
MAX_LABEL_WORDS = 3


def _one_line(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValueError("must not be empty")
    return text


class RecapSuggestion(DataSpec):
    spec_kind: ClassVar[str] = "session.recap.suggestion"

    label: str
    description: str

    _lines = field_validator("label", "description")(_one_line)

    @field_validator("label")
    @classmethod
    def _fits_a_button(cls, value: str) -> str:
        if len(value.split()) > MAX_LABEL_WORDS:
            raise ValueError(f"a label is {MAX_LABEL_WORDS} words at most, got {value!r}")
        return value


class RecapSpec(DataSpec):
    spec_kind: ClassVar[str] = "session.recap"

    summary: str
    suggestions: list[RecapSuggestion] = Field(default=[], max_length=MAX_SUGGESTIONS)

    _line = field_validator("summary")(_one_line)
