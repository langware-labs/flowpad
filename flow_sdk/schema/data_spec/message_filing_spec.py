"""``stream_inbox.filing`` — where a newly arrived message belongs.

The ``message-filing`` agent's answer, and what a conversation keeps of it: the project the message
is about, and the earlier conversation on the same matter it is grouped under. Both may be none;
only a ``high`` confidence answer changes anything.
"""

from typing import ClassVar, Literal, Optional

from pydantic import field_validator

from flow_sdk.schema.data_spec.spec import DataSpec

REASON_MAX_CHARS = 200


class MessageFilingSpec(DataSpec):
    spec_kind: ClassVar[str] = "stream_inbox.filing"

    #: The project's id, or none.
    project: Optional[str] = None
    #: The earlier conversation's id, or none.
    duplicate_of: Optional[str] = None
    confidence: Literal["high", "low"] = "low"
    reason: str = ""
    #: Who placed the conversation: the agent, a person grouping it by hand, or the session that sent it
    #: with others of the same title. Either way it is filed, and the agent never files it again.
    by: Literal["agent", "person", "session"] = "agent"

    @field_validator("confidence", mode="before")
    @classmethod
    def _known_confidence(cls, value: object) -> object:
        return value if value in ("high", "low") else "low"

    @field_validator("reason", mode="before")
    @classmethod
    def _one_line(cls, value: object) -> str:
        return " ".join(str(value or "").split())[:REASON_MAX_CHARS]
