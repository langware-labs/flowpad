"""A hub git repo attached to a message carries what the receiver needs to use it.

No desktop holds a row for a hub-hosted repository, so the receiver cannot look anything up from
the bare ``git_repo-<id>``: the chip showed the raw id. The sender puts the repo's name and its
clone address on the attachment itself (the header's ``prompt_preview``, the field the hub keeps).
"""

import json

import pytest

from flow_sdk.app.actions import notification_action
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.cloud_client.hub_proxy import HubProxy

REPO = "11111111-aaaa-4bbb-9ccc-000000000099"


@pytest.mark.asyncio
async def test_an_attached_hub_git_repo_carries_its_name_and_clone_address(monkeypatch):
    async def hub_row(method, entity_type, entity_id=None, *args, **kwargs):
        return {"id": REPO, "name": "ai-course"} if (method, entity_type, entity_id) == ("GET", "git_repo", REPO) else None

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(hub_row))
    monkeypatch.setattr(
        "flow_sdk.cloud_client.transport.hub_http.hub_base_url", lambda: "https://hub.test"
    )
    message = FlowMessage(text="its repo")

    await notification_action._attach_asset_references(message, [f"git_repo-{REPO}", "skill-22222222-aaaa-4bbb-9ccc-000000000001"])

    repo, skill = message.attachment
    assert json.loads(repo.prompt_preview) == {
        "name": "ai-course",
        "clone_url": f"https://hub.test/api/v1/graph/git_repo/{REPO}/git",
    }
    assert skill.prompt_preview is None
