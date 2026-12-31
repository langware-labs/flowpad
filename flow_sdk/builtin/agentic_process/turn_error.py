"""Why a turn failed, for every worker: the ONE reading of a CLI's error into ``error.turn.<reason>``.

A driver only hands over what its CLI wrote (``status_detail``): the code when there is one, and the
sentence. What they mean is decided here, so a reason reads the same whichever worker failed.
"""

from __future__ import annotations

from flow_sdk.transcript_analyzer.entries.worker_unavailable import classify_limit_reason
from flow_sdk.transcript_analyzer.worker_status import StatusDetail

#: The CLI's own code (or the HTTP status it got) -> the reason. A code outranks the sentence.
_CODES = {
    **dict.fromkeys(("refusal", "cyber_policy"), "refused"),
    **dict.fromkeys(("rate_limit", "usage_limit_exceeded", "429"), "limit"),
    **dict.fromkeys(("authentication_failed", "authentication_error", "unauthorized", "401"), "signed_out"),
}
_SIGNED_OUT = ("not logged in", "please run /login", "invalid api key", "unauthorized", "unauthenticated", "401",
               "login expired", "sign in again", "login reached its time limit")


def turn_error_reason(detail: StatusDetail | None) -> str:
    """One of ``session_status.TURN_ERROR_REASONS``, or ``""`` when the CLI names no known cause."""
    if detail is None:
        return ""
    if detail.code in _CODES:
        return _CODES[detail.code]
    text = detail.text.lower()
    if any(words in text for words in _SIGNED_OUT):
        return "signed_out"
    return "limit" if classify_limit_reason(text) else ""
