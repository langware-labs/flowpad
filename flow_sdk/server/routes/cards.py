"""What a card block's editor needs: its kind's form and what is wrong with it (``flow_sdk/cards``).

``POST /api/v1/cards/form`` ``{source, root}`` -> ``{kind, form, problems}``. ``source`` is the
block's body as it stands in the doc, ``root`` the doc's project folder, where a bare kind name is
looked up among the project's ``data_schema`` folders. ``form`` is ``kind_form`` (null for an unknown
kind). The check is the one ``flow cards check`` runs, so the editor and the CLI cannot disagree.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import yaml
from fastapi import APIRouter, Body

from flow_sdk.responses.response import ApiResponse, ApiSuccessResponse

router = APIRouter()


def _form(source: str, root: str) -> dict:
    from flow_sdk.cards.blocks import check  # noqa: PLC0415
    from flow_sdk.schema.data_spec.kind_form import kind_form  # noqa: PLC0415

    folder = Path(root) if root and Path(root).is_dir() else None
    try:
        body = yaml.safe_load(source)
    except yaml.YAMLError as exc:
        return {"kind": "", "form": None, "problems": [f"invalid YAML: {str(exc).splitlines()[0]}"]}
    kind = body.get("kind") if isinstance(body, dict) and isinstance(body.get("kind"), str) else ""
    shape, problems = check(body, folder)
    full = getattr(shape, "__spec_tag__", None) or kind
    return {"kind": full, "form": kind_form(full) if shape else None, "problems": problems}


@router.post("/api/v1/cards/form", response_model=None)
async def card_form(body: dict = Body(...)) -> ApiResponse:
    # Reading schema folders touches the disk: off the event loop.
    data = await asyncio.to_thread(_form, str(body.get("source") or ""), str(body.get("root") or ""))
    return ApiSuccessResponse(data=data)
