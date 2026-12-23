"""Why a call through a hub ``APIEndpoint`` did not produce its value, as one closed word."""

from __future__ import annotations

from typing import Any, Literal

EndpointCallFailure = Literal[
    "invalid_request",  # the request does not fit the capability, or the vendor refused its shape
    "no_endpoint",  # nothing this user may call serves the kind, or no dialect speaks its vendor
    "auth",
    "not_allowed",  # the endpoint does not allow this request: its path (the model is in it) or its method
    "rate_limited",  # too many requests this minute: a moment later it works
    "budget_used",  # the endpoint's own budget for the day, week, month or in total is spent
    "billing",  # the vendor account is out of credit
    "unavailable",  # the hub or the vendor could not be reached
    "bad_response",  # an answer that is not the vendor's documented shape
    "failed",  # the vendor took the job and reported that it failed
    "refused",  # the vendor would not make this (its safety or content rules)
    "timed_out",  # the job did not finish in the time allowed
]


#: The hub's own refusals, made before the vendor is asked anything: the next endpoint may still serve
#: the call. A PERMANENT one holds until someone changes the endpoint; a TRANSIENT one passes by itself.
_NOT_ALLOWED = frozenset({"path_not_allowed", "method_not_allowed"})
PERMANENT_HUB_REFUSALS = _NOT_ALLOWED | {
    "kind_not_served",
    "endpoint_disabled",
    "no_usable_root",
    "no_target",
    "no_credential",
}
_HUB_REFUSALS = PERMANENT_HUB_REFUSALS | {"budget_used", "rate_limited", "limits_unavailable"}


def hub_refusal_of(body: Any) -> str:
    """The hub's refusal code when ``body`` is its refusal (``{"error": <code>, "message", "endpoint"}``),
    else ``""``. A vendor's own error carries no ``endpoint``, so it is never read as one."""
    if not isinstance(body, dict) or "endpoint" not in body:
        return ""
    code = body.get("error")
    return code if isinstance(code, str) and code in _HUB_REFUSALS else ""


class EndpointCallError(Exception):
    def __init__(
        self,
        reason: EndpointCallFailure,
        message: str,
        *,
        status: int | None = None,
        job_id: str = "",
        hub_refusal: str = "",
    ) -> None:
        super().__init__(message)
        self.reason: EndpointCallFailure = reason
        self.message = message
        self.status = status
        #: The vendor job the call had started, when it got that far -- so it can be looked up.
        self.job_id = job_id
        #: The hub's own refusal code when the hub refused before asking the vendor (``hub_refusal_of``).
        self.hub_refusal = hub_refusal


def reason_for(status: int, body: Any = None) -> EndpointCallFailure:
    """The hub's own refusals for an ``invoke`` and a vendor's statuses, folded into one word."""
    if isinstance(body, dict) and body.get("error") == "kind_not_served":
        return "no_endpoint"
    if isinstance(body, dict) and body.get("error") == "budget_used":
        return "budget_used"
    if hub_refusal_of(body) in _NOT_ALLOWED:
        return "not_allowed"
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limited"
    if status == 402:
        return "billing"
    if status == 503:
        return "no_endpoint"
    if status in (400, 404, 422):
        return "invalid_request"
    return "unavailable"


def detail_of(body: Any) -> str:
    """The sentence an error body carries, whichever key the hub or the vendor put it under."""
    if isinstance(body, dict):
        said = body.get("message") or body.get("msg") or body.get("error") or body.get("detail")
        if isinstance(said, dict):
            return detail_of(said)
        return str(said) if said else str(body)[:300]
    return str(body)[:300] if body else ""


__all__ = [
    "PERMANENT_HUB_REFUSALS",
    "EndpointCallError",
    "EndpointCallFailure",
    "detail_of",
    "hub_refusal_of",
    "reason_for",
]
