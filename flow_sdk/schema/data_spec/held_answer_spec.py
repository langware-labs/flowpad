"""An answer to an invitation that its calendar did not take, kept until it does."""
from __future__ import annotations

from typing import ClassVar

from pydantic import AwareDatetime, ConfigDict

from flow_sdk.schema.data_spec._types import NonBlank
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.values.items import CalendarAnswer


class HeldAnswerSpec(DataSpec):
    """What the person answered, and why it did not go: the calendar keeps it (``DataSource.held_answers``), so the
    page can say so after a reload, and so it is sent once the calendar works again."""

    spec_kind: ClassVar[str] = "ingest.calendar.held_answer"
    model_config = ConfigDict(frozen=True)

    #: The entry it answers (a ``SourceItem`` of the calendar).
    item_id: NonBlank
    #: Set when the answer was for every date of a repeating meeting: which one.
    series: str = ""
    answer: CalendarAnswer
    #: What the entry's answer was when this one was given: another one since then is newer, and stands.
    was: CalendarAnswer = CalendarAnswer.NONE
    title: str = ""
    at: AwareDatetime
    #: Why it did not go: the failure's code and its words.
    code: str = ""
    detail: str = ""
    #: The calendar could not be reached or did not accept the sign-in: it goes by itself once that is fixed. A
    #: calendar that refused the answer itself would refuse it again, so that one waits for the person.
    sends_itself: bool = False

    @property
    def about(self) -> str:
        """What it answers: one entry has one answer, and so does a whole repeating meeting."""
        return self.series or self.item_id


__all__ = ["HeldAnswerSpec"]
