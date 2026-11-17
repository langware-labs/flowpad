from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from flow_sdk.fs_store.type_id import TypeId


class AuthResult(BaseModel):
    """What the request middleware resolved: the target entity (and its auth scopes, when any)."""

    target: Any | None = None
    target_auth_scopes: list[list[TypeId]] = []
