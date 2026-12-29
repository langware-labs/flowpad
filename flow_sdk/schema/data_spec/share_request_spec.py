"""``ShareRequestSpec`` — the typed body of ``POST /graph/<type>/<id>/share``.

``recipients`` arrive as a bare ``idOrEmail`` string or ``{idOrEmail, roles?}``
and resolve to a ``ShareInvitee``; ``teams`` are ``team-<uuid>`` typeids.
The handler lives in ``flow_sdk/app/actions/share_action.py``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Optional, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from flow_sdk.flowpad_types.enums.auth_enums import normalize_roles
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.utils.git_folder import OnConflict

NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
InviteRoles = Annotated[
    list[str], Field(min_length=1), AfterValidator(lambda roles: normalize_roles(roles, membership=True))
]


class ShareInvitee(BaseModel):
    """One resolved recipient of a ``share`` invite: the internal
    email/user_id split ``Project.share`` / ``Conversation.share`` take.
    Build it from wire input via ``WireInvitee`` / ``ShareInvitee.from_wire``.
    """

    model_config = ConfigDict(extra="forbid")

    email: Optional[str] = None
    user_id: Optional[str] = None
    roles: Optional[InviteRoles] = None

    @model_validator(mode="after")
    def _exactly_one_identifier(self) -> "ShareInvitee":
        if bool(self.email) == bool(self.user_id):
            raise ValueError("each invitee needs exactly one of 'email' or 'user_id'")
        return self

    @classmethod
    def from_wire(cls, item: object) -> "ShareInvitee":
        return _wire_adapter.validate_python(item)


class _InviteeWireObject(BaseModel):
    """The ``{idOrEmail, roles?}`` wire shape, used when a role is needed."""

    model_config = ConfigDict(extra="forbid")

    id_or_email: NonEmptyStr = Field(alias="idOrEmail")
    roles: Optional[InviteRoles] = None


def _resolve(item: Union[str, _InviteeWireObject]) -> ShareInvitee:
    """Resolve ``idOrEmail`` as a hub id FIRST, falling back to email.
    ``recipient_user_id`` only matches a real UUID; ``normalize_email`` has
    no ``@`` check, so testing email first would misfile every bare UUID.
    """
    from flow_sdk.builtin.user import normalize_email, recipient_user_id  # noqa: PLC0415

    if isinstance(item, str):
        id_or_email, roles = item, None
    else:
        id_or_email, roles = item.id_or_email, item.roles

    if user_id := recipient_user_id(id_or_email):
        return ShareInvitee(user_id=user_id, roles=roles)
    return ShareInvitee(email=normalize_email(id_or_email), roles=roles)


# A ``recipients`` entry on the wire: either a bare "email-or-id" string (the
# original flat shape, kept so existing callers don't break) or
# ``{idOrEmail, roles?}``. Validates straight to a resolved ``ShareInvitee``.
WireInvitee = Annotated[
    Union[NonEmptyStr, _InviteeWireObject],
    Field(union_mode="left_to_right"),
    AfterValidator(_resolve),
]

_wire_adapter = TypeAdapter(WireInvitee)


def _team_typeid(value: str) -> str:
    """A picked team travels as its ``team-<uuid>`` typeid."""
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

    value = value.strip()
    if not (value.startswith("team-") and is_valid_uuid(value.removeprefix("team-"))):
        raise ValueError(f"not a team typeid: {value!r}")
    return value


TeamTypeId = Annotated[str, AfterValidator(_team_typeid)]


class ShareVia(StrEnum):
    """How a shared Project's files reach its recipients."""

    #: The project's own git remote (GitHub) — the default; recipients clone it with their own access.
    GIT = "git"
    #: A copy pushed to the project's hub-hosted repository — recipients clone it with their hub
    #: login, so a private GitHub repo needs no GitHub access on the other side. Opt-in.
    HUB_REPO = "hub_repo"


class ShareRequestSpec(DataSpec):
    """The body of ``POST /graph/<type>/<id>/share``.

    * ``recipients`` — people to invite, each a bare ``idOrEmail`` string or
      ``{idOrEmail, roles?}``, resolved to a ``ShareInvitee``.
    * ``teams`` — ``team-<uuid>`` typeids, each granted on the hub as ONE group
      principal by ``Project.share`` (no expansion into people).
    * ``note`` — the sharer's personal message, carried in each invite message.
    * ``via`` — how a Project's files travel (``ShareVia``); ``hub_repo`` re-publishes
      (sends the folder's files as git sees them) even when the project is already linked.
    * ``keep`` — whose version stays where someone else published a change to the same lines
      of an asset (``mine`` / ``theirs``); without it that refuses the share.

    ``teams`` and ``note`` apply to a Project share only; the handler enforces
    that, since it depends on the target in the URL, not on the body.
    """

    model_config = ConfigDict(frozen=True)

    recipients: tuple[WireInvitee, ...] = ()
    teams: tuple[TeamTypeId, ...] = ()
    note: Optional[str] = None
    via: ShareVia = ShareVia.GIT
    keep: OnConflict = OnConflict.UNDO

    @classmethod
    def from_body(cls, body: dict) -> "ShareRequestSpec":
        """Project the share keys out of a raw request body, field by field.

        The TS SDK posts the entity's own JSON alongside ``recipients``, so the
        body is a foreign dict: anything but the share keys is dropped
        here rather than rejected by the spec's ``extra="forbid"``.
        """
        return cls.model_validate({key: body[key] for key in _SHARE_KEYS if body.get(key) is not None})


_SHARE_KEYS = ("recipients", "teams", "note", "via", "keep")
