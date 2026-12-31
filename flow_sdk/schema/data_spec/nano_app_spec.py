"""The shapes of a nano-app, one ``.html`` file that is a whole app: what its manifest says (``NanoAppSpec``) and what it
is handed when it opens (``NanoAppData``). What is done with one is in ``flow_sdk/core/webapp/nano.py``.
"""

from __future__ import annotations

from typing import Any, ClassVar, Optional

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.webapp_spec import WEBAPP_KIND
from flow_sdk.worldview.ontology import KindStr


class NanoAppSpec(DataSpec):
    """What a nano-app says about itself."""

    spec_kind: ClassVar[str] = "nano_app"

    name: str
    #: The ``WebApp`` it is, wherever a copy of the file lies. A name and never a proof: anybody can write one.
    id: str = ""
    title: str = ""
    #: What it is for, as a folder app's ``webapp.json`` says it (``builtin/faas/webapp_spec``).
    kind: KindStr = WEBAPP_KIND
    #: A lucide icon name or an emoji, as the icon picker stores it.
    icon: str = ""
    #: The icon pack ``icon`` comes from, as ``OwnIconSpec.icon_pack``.
    icon_pack: str = ""
    description: str = ""
    #: The kind of the value the app opens on; None when it opens on nothing.
    input: Optional[str] = None


class NanoAppData(DataSpec):
    """What a nano-app is handed through its state key: the value it opens on and what it kept."""

    #: The value of the kind the manifest names, as ``{spec_kind, ...}``; None when its carrier holds none.
    input: Optional[dict[str, Any]] = None
    #: Plain JSON the app saved on an earlier visit (``app.save``); the app owns its shape.
    saved: Any = None


__all__ = ["NanoAppData", "NanoAppSpec"]
