"""What a data source needs before it reads — its sign-in, as a ``SetupNeedSpec`` — split out of ``data_source.py``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from flow_sdk.schema.data_spec.setup_stage_spec import NEED_CONNECTION, NEED_SETUP, SetupNeedSpec

if TYPE_CHECKING:
    from flow_sdk.sources.errors import SignInRefused


def _sign_in_need(provider: str, title: str, state: str, detail: str = "", why: str = "") -> SetupNeedSpec:
    """The one shape of "this source needs <title> sign-in" — at create, from Verify and from a setup step alike."""
    return SetupNeedSpec(
        kind=NEED_CONNECTION,
        name=provider,
        title=title,
        state=state,
        detail=detail or f"Needs {title} sign-in",
        why=why,
    )


def refused_need(exc: "SignInRefused") -> SetupNeedSpec:
    """What fixes a refused sign-in: the connection to reconnect, its group and the scopes it lacks, or the Credential."""
    from flow_sdk.builtin.credential_service import shipped_provider_title  # noqa: PLC0415

    detail = str(exc) or "The sign-in was refused"
    ref = exc.connection
    if ref is None or not ref.provider:
        return SetupNeedSpec(kind=NEED_SETUP, name=exc.credential, state="refused", detail=detail)
    title = shipped_provider_title(ref.provider) or ref.provider.title()
    need = _sign_in_need(ref.provider, title, "refused", detail)
    return need.model_copy(update={"group": ref.group, "scopes": list(exc.missing_scopes)})


def _declared_sign_in(driver) -> Optional[SetupNeedSpec]:
    """The sign-in a driver reads through (its ``auth.connector``), as the need a new source starts with."""
    manifest = getattr(driver, "manifest", None)
    connector = manifest.auth.connector if manifest is not None and manifest.auth is not None else ""
    if not connector:
        return None
    from flow_sdk.builtin.credential_service import shipped_provider_title  # noqa: PLC0415

    return _sign_in_need(
        connector, shipped_provider_title(connector) or connector.title(), "unverified", why=_read_why(manifest)
    )


def _read_why(manifest) -> str:
    """What reading through a driver's sign-in lets a source do: its first read permission's own reason."""
    from flow_sdk import permissions  # noqa: PLC0415

    name = getattr(manifest, "name", "") or ""
    return next((need.why for need in permissions.needs_of_driver(name, writes=False) if need.why), "")


async def connection_need(
    provider: str, url: Optional[str] = None, why: str = "", group: str = "", account: str = ""
) -> Optional[SetupNeedSpec]:
    """None when ``provider``'s sign-in works for what runs here (``provider_probe.connection_answer``);
    otherwise the need it is — the answer a source's Verify and its setup step's sign-in node both give.
    ``group``: the provider's scope group the source reads through (Google's ``calendar``) — its sign-in is its
    own. ``account``: the account the source is tied to, of several signed in."""
    from flow_sdk.builtin.credential_service import _provider_title  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_probe import connection_answer  # noqa: PLC0415

    data = await connection_answer(provider, url or None, group=group, account=account)
    if data.get("ok") is not False:
        return None
    code = str(data.get("code") or "")
    state = "missing" if code == "missing_token" else (code or "refused")
    title = await _provider_title(provider)
    detail = "" if state == "missing" else str(data.get("detail") or f"{title} did not accept the sign-in")
    return _sign_in_need(provider, title, state, detail, why)
