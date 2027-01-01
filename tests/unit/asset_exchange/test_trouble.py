"""What must not happen, and what is said when something goes wrong."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import uuid
import zipfile
from pathlib import Path

import pytest

from flow_sdk.app.actions.message_attachment_action import handle_attachment_install, handle_attachment_uninstall
from flow_sdk.asset_exchange import ExchangeRefused, hub
from flow_sdk.asset_exchange.possession import describe, needs_of
from flow_sdk.builtin.conversation import SendRefused
from flow_sdk.builtin.flow_message import BodyStatus, FlowMessage, carried_value
from flow_sdk.builtin.message_attachment import MessageAttachment
from flow_sdk.builtin.skill import Skill
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.icons import icons
from flow_sdk.request_context.detached import _DETACHED
from flow_sdk.schema.data_spec.asset_exchange_spec import ASSET_NEED_TYPE, ExchangedAsset
from flow_sdk.schema.data_spec.message_processing_spec import MessageProcessing
from flow_sdk.schema.data_spec.project_manifest_spec import PublishedAssetSpec
from flow_sdk.stream_inbox.trust import BLOCKED, release
from tests.unit.asset_exchange.conftest import DANA, OMER, erase, write_json, write_skill

pytestmark = pytest.mark.timeout(30)


async def _dana_shares_a_skill(room):
    return await room.danas("skill", lambda root: write_skill(root, "release-notes"))


async def _mine(room):
    mine = await room.folder("mine")
    room.conversation.project_id = str(mine.id)
    await room.conversation.save(notify=False)
    return mine, Path(mine.fs_storage_mount_path)


async def test_what_nobody_here_asked_for_waits_for_a_click(room):
    asset, share = await _dana_shares_a_skill(room)
    await _mine(room)
    await room.says(OMER, "asset_request", asset)  # Omer asked, this person did not
    await room.arrives(share, DANA)
    assert (await room.line(asset)).state == "install"
    assert await Skill.get_one({"id": asset.id}) is None


async def test_what_somebody_not_approved_shares_waits_for_the_approval(room):
    asset, share = await _dana_shares_a_skill(room)
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    share.message_processing = MessageProcessing(classification=BLOCKED)
    message = await room.arrives(share, DANA)
    line = await room.line(asset)
    assert (line.state, line.source_name) == ("install", DANA.name)
    await release(str(message.id))
    await asyncio.gather(*_DETACHED)
    assert (await room.line(asset)).state == "available"


def _sent_again(room, share):
    """The same files in another message."""
    old, new = str(share.id), str(uuid.uuid4())
    packed, bundle = zipfile.ZipFile(io.BytesIO(room.bundles[old])), io.BytesIO()
    with zipfile.ZipFile(bundle, "w") as copy:
        for name in packed.namelist():
            copy.writestr(name.replace(old, new), packed.read(name).replace(old.encode(), new.encode()))
    room.bundles[new] = bundle.getvalue()
    return FlowMessage.model_validate({**share.model_dump(mode="json", exclude={"expand"}), "id": new})


async def test_what_was_removed_does_not_come_back_by_itself(room):
    asset, share = await _dana_shares_a_skill(room)
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    await room.arrives(share, DANA)
    await room.conversation.assets.remove(asset.typeid)
    await room.arrives(_sent_again(room, share), OMER)
    assert (await room.line(asset)).state == "install"


async def test_files_two_messages_installed_go_with_the_last_of_them(room):
    asset, share = await _dana_shares_a_skill(room)
    mine, root = await _mine(room)
    rows = []
    for message in (share, _sent_again(room, share)):
        await room.arrives(message, DANA)
        [row] = await MessageAttachment.get_all({"flow_message_id": str(message.id)})
        rows.append(row)
        assert (await handle_attachment_install(str(row.id), "project", str(mine.id), start=False)).status == "SUCCESS"
    file = root / ".claude/skills/release-notes/SKILL.md"
    await handle_attachment_uninstall(str(rows[0].id))
    assert file.exists() and await Skill.get_one({"id": asset.id}), "the second message says it is installed"
    await handle_attachment_uninstall(str(rows[1].id))
    assert not file.exists() and await Skill.get_one({"id": asset.id}) is None


async def test_a_copy_that_was_here_before_is_not_ours_to_remove(room):
    asset, share = await _dana_shares_a_skill(room)
    mine, root = await _mine(room)
    folder = write_skill(root, asset.name)
    (folder / "SKILL.md").write_text(f"---\nid: {asset.id}\nname: {asset.name}\ndescription: mine\n---\n\nMine.\n")
    await room.index(mine, "skill", folder)
    await room.says(DANA, "asset_need", asset)
    await room.arrives(share, DANA)
    line = await room.line(asset)
    assert (line.state, line.removable, line.source_name) == ("available", False, "Dana Levi")
    with pytest.raises(ExchangeRefused, match="not installed from this conversation"):
        await room.conversation.assets.remove(asset.typeid)
    assert "Mine." in (folder / "SKILL.md").read_text()


async def test_another_asset_in_its_place_is_left_alone(room):
    asset, share = await _dana_shares_a_skill(room)
    mine, root = await _mine(room)
    folder = write_skill(root, asset.name, "My own.")
    await room.index(mine, "skill", folder)
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    await room.arrives(share, DANA)
    line = await room.line(asset)
    assert (line.state, line.reason) == ("failed", "you already have another “release-notes”")
    assert "My own." in (folder / "SKILL.md").read_text()


async def test_an_asset_published_in_a_shared_project_is_not_here_before_its_files_are(room, fresh_user_scope):
    """The hub tells every member about it. Written from that row alone it was an empty skill in the person's own
    skills, and it passed for the real one."""
    asset = ExchangedAsset(typeid=f"skill-{uuid.uuid4()}", name="release-notes")
    row = {"id": asset.id, "name": asset.name, "git_origin": {"kind": "hub_repo", "rel_path": ".claude/skills/release-notes"}}
    for _ in range(2):  # the hub says it twice: made, then changed
        await Skill.upsert_from_hub_child(dict(row), None)
    await (await Skill.get_one({"id": asset.id})).save()  # any later save of the row: a tag, a link
    await room.says(DANA, "asset_need", asset)
    assert (await room.line(asset)).state == "not_found"
    assert not list(fresh_user_scope.rglob("SKILL.md"))


async def test_a_download_that_stops_is_said_and_can_be_tried_again(room):
    asset, share = await _dana_shares_a_skill(room)
    bundle = room.bundles.pop(str(share.id))
    await room.says(DANA, "asset_need", asset)
    await room.arrives(share, DANA)
    with pytest.raises(ExchangeRefused):
        await room.conversation.assets.install(asset.typeid)
    line = await room.line(asset)
    assert (line.state, line.reason, line.source_name) == ("failed", "the download stopped", "Dana Levi")
    room.bundles[str(share.id)] = bundle
    await room.conversation.assets.install(asset.typeid)
    assert (await room.line(asset)).state == "available"


async def test_files_asked_for_that_stop_on_their_way_say_so_and_install_when_they_come(room):
    asset, share = await _dana_shares_a_skill(room)
    bundle = room.bundles.pop(str(share.id))
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    await room.arrives(share, DANA)
    line = await room.line(asset)
    assert (line.state, line.reason) == ("failed", "the download stopped")
    room.bundles[str(share.id)] = bundle
    await room.arrives(share, DANA)
    assert (await room.line(asset)).state == "available"


async def test_files_that_are_ready_before_this_machine_heard_so_are_installed(room):
    asset, share = await _dana_shares_a_skill(room)
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    await room.arrives(share, DANA, stored=BodyStatus.UPLOADING)
    assert (await room.line(asset)).state == "available"


async def test_another_app_under_the_name_of_the_one_asked_for_is_refused(room):
    """An app's id is its place, so a share may carry any id: its name must still be the one asked for."""
    dana = await room.folder("dana")
    root = Path(dana.fs_storage_mount_path)
    for name in ("board", "imposter"):
        write_json(root / f"agentic-assets/webapp/{name}/webapp.json", {"name": name, "title": "Board"})
        (root / f"agentic-assets/webapp/{name}/index.html").write_text(name)
    asked = await describe(await room.index(dana, "micro_app", root / "agentic-assets/webapp/board"))
    imposter = await room.index(dana, "micro_app", root / "agentic-assets/webapp/imposter")
    share = await room.packed(DANA, imposter)
    says = next(a for a in share.attachment if a.data.startswith("asset_share-"))
    says.data = f"asset_share-{asked.id}"
    says.prompt_preview = json.dumps({**json.loads(says.prompt_preview), "asset": asked.model_dump(mode="json")})
    erase(dana)
    await room.says(DANA, "asset_need", asked)
    await room.conversation.assets.request(asked.typeid)
    await room.arrives(share, DANA)
    line = await room.line(asked)
    assert (line.state, line.reason) == ("failed", "what was shared is “imposter”, not “Board”")


async def test_files_git_excludes_are_sent_only_after_they_were_seen(room):
    dana = await room.folder("dana")
    root = Path(dana.fs_storage_mount_path)
    folder = write_skill(root, "release-notes")
    (folder / "keys.env").write_text("SECRET=1")
    (root / ".gitignore").write_text("*.env\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    skill = await room.index(dana, "skill", folder)
    with pytest.raises(SendRefused) as refused:
        await room.conversation.assets.share(skill)
    assert refused.value.data["gitignored"] == [{"type_id": str(skill.typeid), "paths": ["keys.env"]}]
    assert await FlowMessage.sent_in(str(room.conversation.id)) == []
    await room.conversation.assets.share(skill, include_gitignored=True)
    assert len(await FlowMessage.sent_in(str(room.conversation.id))) == 1


async def _agent(room, project, name, *skills):
    folder = Path(project.fs_storage_mount_path) / "agentic-assets/agent" / name
    write_json(folder / "agent.json", {"type": "agent", "name": name, "worker_type": "claude", "skills": list(skills)})
    (folder / "system_prompt.md").write_text("Review.\n")
    return await room.index(project, "agent", folder)


async def test_a_skill_another_installed_agent_uses_stays(room):
    dana = await room.folder("dana")
    skill = await room.index(dana, "skill", write_skill(Path(dana.fs_storage_mount_path), "release-notes"))
    agents = [await _agent(room, dana, name, str(skill.typeid)) for name in ("reviewer", "auditor")]
    assets = [await describe(agent) for agent in agents]
    shares = [await room.packed(DANA, agent) for agent in agents]
    await skill.destroy()
    erase(dana)
    _, mine = await _mine(room)
    for share, asset in zip(shares, assets, strict=True):
        await room.arrives(share, DANA)
        await room.conversation.assets.install(asset.typeid)
    elsewhere = [await FlowMessage.get_one({"id": str(shares[1].id)})]  # the auditor came in another conversation
    elsewhere += await MessageAttachment.get_all({"flow_message_id": str(shares[1].id)})
    for row in elsewhere:
        row.conversation_id = OMER.id
        await row.save(notify=False)
    await room.conversation.assets.remove(assets[0].typeid)
    assert not (mine / "agentic-assets/agent/reviewer").exists()
    assert (mine / ".claude/skills/release-notes/SKILL.md").exists(), "the auditor lost its skill"


async def test_an_icon_that_did_not_come_along_is_needed_and_draws_once_it_is_here(room):
    dana = await room.folder("dana")
    root = Path(dana.fs_storage_mount_path)
    drawn = root / "agentic-assets/icon_pack/my-icons-d4c1aa"
    write_json(drawn / "icon_pack.json", {
        "kind": "my-icons-d4c1aa", "title": "Dana's icons", "icons": [{"kind": "scout", "asset": "assets/scout.svg"}],
    })
    (drawn / "assets").mkdir()
    (drawn / "assets/scout.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M4 4h9"/></svg>')
    pack = await room.index(dana, "icon_pack", drawn)
    said = {"type": "agent", "name": "scout", "avatar": "my-icons-d4c1aa.scout", "icon_pack": str(pack.typeid)}
    write_json(root / "agentic-assets/agent/scout/agent.json", said)
    agent = await room.index(dana, "agent", root / "agentic-assets/agent/scout")
    assert [str(e.typeid) for e in (await needs_of(agent))[0]] == [str(pack.typeid)], "Share brings the icon along"

    asset, icons_asset = await describe(agent), await describe(pack)
    the_icons = await room.packed(DANA, pack)
    only_the_agent = await room.packed(DANA, agent)  # Dana no longer has them when she shares it
    erase(dana)
    await room.arrives(only_the_agent, DANA)
    assets = room.conversation.assets
    assert [line.asset.typeid for line in await assets.list()] == [asset.typeid], "nothing is installed, so nothing is missing"
    await assets.install(asset.typeid)
    line = await room.line(icons_asset)
    assert (line.state, line.needed, line.asset.title) == ("not_found", True, "Dana Levi's icons")
    assert line.message_id == str(only_the_agent.id)

    await assets.request(icons_asset.typeid)
    await room.arrives(the_icons, DANA)
    assert (await room.line(icons_asset)).state == "available"
    assert icons.resolve("my-icons-d4c1aa.scout").tag == "my-icons-d4c1aa.scout"


async def test_an_agent_comes_with_its_skill_and_what_the_sender_lacks_is_needed_next(room):
    dana = await room.folder("dana")
    skill = await room.index(dana, "skill", write_skill(Path(dana.fs_storage_mount_path), "release-notes"))
    absent = "skill-11111111-1111-4111-8111-111111111111"
    agent = await _agent(room, dana, "reviewer", str(skill.typeid), absent)
    asset = await describe(agent)
    share = await room.packed(DANA, agent, skill)
    [after] = await FlowMessage.sent_in(str(room.conversation.id))
    assert carried_value(after.attachment, ASSET_NEED_TYPE)[1]["asset"]["typeid"] == absent
    erase(dana)

    _, mine = await _mine(room)
    await room.says(DANA, "asset_need", asset)
    await room.conversation.assets.request(asset.typeid)
    await room.arrives(share, DANA)
    assert (await room.line(asset)).state == "available"
    assert (mine / ".claude/skills/release-notes/SKILL.md").exists(), "the agent came without its skill"
    await room.conversation.assets.remove(asset.typeid)
    assert not (mine / ".claude/skills/release-notes").exists() and not (mine / "agentic-assets/agent/reviewer").exists()


@pytest.mark.parametrize("members, said", [
    ([{"name": "Noa Bar", "roles": ["reader"]}, {"name": "Dana Levi", "roles": ["owner"]}], "Dana Levi"),
    (None, "checkout"),
])
async def test_what_the_hub_has_is_named_by_the_person_who_published_it(monkeypatch, members, said):
    row = {
        "typeid": f"skill-{uuid.uuid4()}", "rel_path": "s", "name": "s", "published_at": "2026-12-26T00:00:00Z",
        "origin": {"kind": "git", "owner": "acme", "name": "checkout", "rel_path": "s"},
        "source_project_id": str(uuid.uuid4()), "source_project_name": "checkout",
    }

    async def answer(value):
        return value

    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.is_logged_in", lambda: True)
    monkeypatch.setattr("flow_sdk.builtin.project_manifest.resolve_published_row", lambda _typeid: answer(row))
    monkeypatch.setattr(HubProxy, "try_call", staticmethod(lambda *_a: answer(members)))
    assert (await hub._ask(row["typeid"])).published_by == said


async def test_the_hub_comes_first_and_the_conversation_is_the_way_when_it_fails(room, monkeypatch):
    asset, share = await _dana_shares_a_skill(room)
    published = write_skill(room.tmp / "published", "release-notes", "From the hub.")
    main = published / "SKILL.md"
    main.write_text(main.read_text().replace("name:", f"id: {asset.id}\nname:", 1))
    origin = {"kind": "local", "rel_path": ".claude/skills/release-notes"}
    entry = PublishedAssetSpec.model_validate({"typeid": asset.typeid, "rel_path": origin["rel_path"], "name": asset.name, "origin": origin})

    async def on_hub(typeid):
        return hub.HubCopy(entry, "", "Dana Levi") if typeid == asset.typeid else None

    async def source_root(*_a):
        return published

    monkeypatch.setattr(hub, "_ask", on_hub)
    monkeypatch.setattr("flow_sdk.builtin.project_manifest._source_root", source_root)
    await room.says(DANA, "asset_need", asset)
    await room.arrives(share, OMER)
    line = await room.line(asset)
    assert (line.state, line.source, line.source_name) == ("install", "hub", "Dana Levi")
    await room.conversation.assets.install(asset.typeid)
    line = await room.line(asset)
    assert (line.state, line.source, line.source_name, line.removable) == ("available", "hub", "Dana Levi", True)
    assert "From the hub." in Path((await Skill.get_one({"id": asset.id})).asset_ref).joinpath("SKILL.md").read_text()

    await room.conversation.assets.remove(asset.typeid)
    main.unlink()
    published.rmdir()
    await room.conversation.assets.install(asset.typeid)
    line = await room.line(asset)
    assert (line.state, line.source, line.source_name) == ("available", "conversation", "Omer Katz")


async def test_it_says_so_when_it_cannot(room):
    unknown = ExchangedAsset(typeid="skill-11111111-1111-4111-8111-1111111111aa", name="x")
    assets = room.conversation.assets
    for verb in (assets.need, assets.request, assets.share, assets.install, assets.remove):
        with pytest.raises(ExchangeRefused):
            await verb(unknown.typeid)
    await room.says(DANA, "asset_need", unknown)
    with pytest.raises(ExchangeRefused, match="not found"):
        await assets.install(unknown.typeid)
    with pytest.raises(ExchangeRefused, match="not on this machine"):
        await assets.share(unknown.typeid)
