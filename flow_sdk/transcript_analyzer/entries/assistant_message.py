"""``AssistantMessageEntry`` — an assistant text/thinking line (no tool_use)."""

from __future__ import annotations

from typing import Any

from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
    FlowData,
    FlowDataType,
    FlowElementType,
)

from .._helpers import render_block
from ..entry import EntryKind, TranscriptEntry


class AssistantMessageEntry(TranscriptEntry):
    kind = EntryKind.ASSISTANT_MESSAGE

    def __init__(
        self,
        *,
        text: str,
        thinking: str | None = None,
        phase: str | None = None,
        is_api_error: bool = False,
        is_cut: bool = False,
        **base: Any,
    ) -> None:
        super().__init__(**base)
        self.text = text
        self.thinking = thinking
        # The vendor wrote this line to report a failed API call ("API Error: …",
        # "Credit balance is too low"), not as the model's answer.
        self.is_api_error = is_api_error
        # The message hit the model's output limit; the turn's next message picks it up where it stopped.
        self.is_cut = is_cut
        # Codex-specific: ``"final_answer"`` vs ``"commentary"``. Claude
        # has no equivalent — left None for claude lines.
        self.phase = phase

    def to_flow_data(self) -> list[FlowData]:
        out: list[FlowData] = []
        if self.thinking:
            out.append(
                FlowData(
                    flow_value=self.thinking,
                    created_time=self.timestamp,
                    attributes={
                        "element-type": FlowElementType.REASONING,
                        "data-type": FlowDataType.TEXT,
                        "role": "assistant",
                    },
                )
            )
        if self.text:
            out.append(
                FlowData(
                    flow_value=self.text,
                    created_time=self.timestamp,
                    attributes={
                        "element-type": FlowElementType.CHAT,
                        "data-type": FlowDataType.TEXT,
                        "role": "assistant",
                    },
                )
            )
        return out

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "text": self.text,
            "thinking": self.thinking,
            "phase": self.phase,
        }

    def _body_lines(self) -> list[str]:
        out: list[str] = []
        if self.phase:
            out.append(f"phase: {self.phase}")
        out.extend(render_block("thinking", self.thinking))
        out.extend(render_block("text", self.text))
        return out
