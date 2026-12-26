"""``docs/snippets/asset-exchange.md``, run as written."""

from __future__ import annotations

from flow_sdk.schema.data_spec.asset_exchange_spec import ASSET_REQUEST_TYPE
from tests.unit.asset_exchange.conftest import OMER, write_skill
from tests.utils.snippets import doc, fence_under, run_fence

DOC = "asset-exchange.md"


async def test_the_page_runs_as_written(room):
    project = await room.folder("mine")
    skill = await room.index(project, "skill", write_skill(room.tmp / "mine", "release-notes"))
    page, ns = doc(DOC), {"conversation": room.conversation, "skill": skill}

    await run_fence(fence_under(page, "1."), ns, filename=f"{DOC} §1")
    line = ns["line"]
    assert (line.asset.name, line.needed, line.state, line.local) == ("release-notes", True, "available", str(skill.typeid))

    await room.says(OMER, ASSET_REQUEST_TYPE, line.asset)
    await run_fence(fence_under(page, "2."), ns, filename=f"{DOC} §2")
    assert (ns["line"].requesters, ns["line"].shared_with) == ([], [OMER.name])
