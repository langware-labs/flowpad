"""The tag interface over HTTP: the same contract as Python and the TS SDK, through the real router."""

import pytest

from tests.utils.tag_ops_contract import SCENARIOS, run_scenario

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["name"] for s in SCENARIOS])
async def test_contract(client, scenario):
    async def http(name, said, items):
        if name == "replace":
            item = items[said["item"]]
            reply = await client.post(f"/api/v1/graph/{item.get_type()}/{item.id}/tags/{said['new']}",
                                      json={"replaces": said["old"]})
        elif name in ("tree", "usage"):
            reply = await client.get(f"/api/v1/graph/tag/{name}", params=said)
        else:
            reply = await client.post(f"/api/v1/graph/tag/{name}", json=said)
        body = reply.json()
        if reply.status_code == 400:
            raise ValueError(body["message"])
        assert reply.status_code == 200, reply.text
        return body["data"]["tags"] if name == "replace" else body["data"]

    await run_scenario(scenario, http)
