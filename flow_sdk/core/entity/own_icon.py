"""An icon of a row's own: the entity half of ``OwnIconSpec`` (docs/icons.md, "A thing with an icon of its own")."""

from __future__ import annotations

from typing import Optional

from flow_sdk.api.api_types.api_field import APIField


class OwnIcon:
    """Mixin (listed before ``Entity``). Both fields are written together, by ``flow_sdk.icons.own.set_icon``."""

    icon: Optional[str] = APIField(default=None, description="Its own icon: a name, a tag or an emoji. Unset = the type's.")
    icon_pack: Optional[str] = APIField(default=None, description="The icon pack `icon` comes from, when Flowpad has no such pack.")
