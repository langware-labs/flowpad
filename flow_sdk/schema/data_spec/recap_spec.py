"""``session.recap`` — where a session stands, and what a person could do next.

One line to decide on, and at most three suggestions. A suggestion's ``label`` is
written to be a button's text (three words at most); its ``description`` is the one
line sent to the session as a prompt when the button is clicked.
"""

from typing import ClassVar, Literal

from pydantic import Field, field_validator

from flow_sdk.schema.data_spec.spec import DataSpec

MAX_SUGGESTIONS = 3
MAX_LABEL_WORDS = 3
MAX_EXTRA_MINUTES = 30


def _one_line(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValueError("must not be empty")
    return text


def button_label(value: str) -> str:
    """A button's label: one line, ``MAX_LABEL_WORDS`` words at most."""
    text = _one_line(value)
    if len(text.split()) > MAX_LABEL_WORDS:
        raise ValueError(f"a label is {MAX_LABEL_WORDS} words at most, got {text!r}")
    return text


class RecapSuggestion(DataSpec):
    spec_kind: ClassVar[str] = "session.recap.suggestion"

    label: str
    description: str

    _label = field_validator("label")(button_label)
    _description = field_validator("description")(_one_line)


class RecapSpec(DataSpec):
    spec_kind: ClassVar[str] = "session.recap"

    summary: str
    suggestions: list[RecapSuggestion] = Field(default=[], max_length=MAX_SUGGESTIONS)
    #: Only for a turn that read as timed out: is it ``stuck``, still ``working`` (for
    #: ``extra_minutes`` more), or ``done`` (it ended and the tail misread it)?
    verdict: Literal["stuck", "working", "done"] | None = None
    extra_minutes: int | None = Field(default=None, ge=1, le=MAX_EXTRA_MINUTES)

    _line = field_validator("summary")(_one_line)

    @field_validator("verdict", mode="before")
    @classmethod
    def _known_verdict(cls, value: object) -> object:
        return value if value in ("stuck", "working", "done") else None

    @field_validator("extra_minutes", mode="before")
    @classmethod
    def _bounded_minutes(cls, value: object) -> int | None:
        """An estimate out of range is clamped, not refused: the summary is what the person came for."""
        try:
            return None if value is None else min(max(int(value), 1), MAX_EXTRA_MINUTES)
        except (TypeError, ValueError):
            return None
