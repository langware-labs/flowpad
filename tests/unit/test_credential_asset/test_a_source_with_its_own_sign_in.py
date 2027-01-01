"""A choice of its driver's (``DriverOfferSpec.dependencies``) gives a source a sign-in of its own: connecting one
agent as a bot and another as the person, in one project, changes neither each other nor the project's own source."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.credential_service import set_credential_by_name
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.project_setup import source_sign_in
from flow_sdk.builtin.source_requirements import credential_sign_in, requirements_of_source
from flow_sdk.ingest import credentials
from flow_sdk.schema.data_spec.data_driver_spec import DataDriverSpec
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.errors import AccessDenied

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


async def test_each_source_reads_with_the_way_it_was_connected_by(project, catalogue, monkeypatch):
    catalogue("slack_channel", "slack_bot", "slack_me")
    driver = await DataDriver.find("slack")
    ways = {offer.key: offer.dependencies for offer in driver.manifest.offers}

    async def source(name: str, needs: dict) -> DataSource:
        row = DataSource(name=name, provider="slack", project_id=str(project.id), config={}, dependencies=needs)
        await row.save()
        return await DataSource.get_by_id(str(row.id))

    async def granted(provider, group="", account="", first=""):
        return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr("xoxp-signed-in"))

    async def nothing_missing(*_, **__):
        return []

    async def nobody(*_):
        return ""

    monkeypatch.setattr(credentials, "_connector", granted)
    monkeypatch.setattr("flow_sdk.core.oauth.provider_registry.missing_granted", nothing_missing)
    monkeypatch.setattr(credentials, "_identity", nobody)
    plain, bot, me = await source("plain", {}), await source("bot", ways["bot"]), await source("me", ways["me"])
    pid = str(project.id)
    await set_credential_by_name("slack_channel", {"SLACK_USER_TOKEN": "xoxp-own-app"}, project_id=pid)
    await set_credential_by_name("slack_bot", {"SLACK_AGENT_BOT_TOKEN": "xoxb-agent"}, project_id=pid)

    async def acts_as(row) -> str:
        return (await driver.open(row))._token()

    assert [await acts_as(row) for row in (plain, bot, me)] == ["xoxp-own-app", "xoxb-agent", "xoxp-signed-in"]
    # Setup asks each for its own one thing: the bot's token, or the person's sign-in.
    needs = [
        [r.name for r in await requirements_of_source(row, project) if r.kind == "credential"] for row in (bot, me)
    ]
    assert needs == [["slack_bot"], ["slack_me"]]
    assert await credential_sign_in(bot) is None and (await credential_sign_in(me))[0] == "slack"
    assert (bot._auth().credential, plain._auth().credential) == ("slack_bot", "slack_channel")


async def test_the_add_form_asks_for_the_sign_in_first_and_again_when_it_is_refused(project, catalogue, monkeypatch):
    catalogue("slack_channel", "slack_bot", "slack_me")
    agent = Agent(name="counter", project_id=str(project.id))
    await agent.save()
    owner, driver = str(agent.typeid), await DataDriver.find("slack")

    async def whoami(source):
        if source._token() != "xoxb-good":
            raise AccessDenied("Slack refused the credential: invalid_auth")
        return ()

    monkeypatch.setattr(driver.cls, "whoami", whoami)

    async def ask(offer: str, answer: str = ""):
        return await source_sign_in("slack", offer, owner, answer)

    bot, me = await ask("bot"), await ask("me")
    assert [(w.value, w.secret, w.provider) for w in bot.ways] == [("SLACK_AGENT_BOT_TOKEN", True, "")]
    assert "Bot User OAuth Token" in bot.guide and not bot.refused
    assert [(w.value, w.provider, me.guide) for w in me.ways] == [("SLACK_ME_SIGNIN", "slack", "")]

    refused = await ask("bot", "SLACK_AGENT_BOT_TOKEN=xoxb-typo")
    assert refused.ways == bot.ways and "invalid_auth" in refused.refused
    assert (await ask("bot", "SLACK_AGENT_BOT_TOKEN=xoxb-good")).ways == []

    # What was given is the agent's project's: the form's lists are read with it.
    assert (await driver.open(DataSource._draft_of(driver, "bot", owner)))._token() == "xoxb-good"
    assert (await ask("")).ways, "the driver's own sign-in is not the bot's"


async def test_the_edit_form_lists_with_the_sign_in_of_the_source_it_edits(project, catalogue, monkeypatch):
    catalogue("slack_channel", "slack_bot", "slack_me")
    driver, pid = await DataDriver.find("slack"), str(project.id)
    needs = next(offer.dependencies for offer in driver.manifest.offers if offer.key == "bot")
    bot = DataSource(name="bot", provider="slack", project_id=pid, config={}, dependencies=needs)
    await bot.save()
    await set_credential_by_name("slack_bot", {"SLACK_AGENT_BOT_TOKEN": "xoxb-agent"}, project_id=pid)

    async def choices(source, field):
        return [{"id": f"{source._token()} {source.config['channel']}", "name": "general"}]

    async def indexed(_filter):
        return DataDriver(name="slack", config=driver.manifest.config)

    monkeypatch.setattr(driver.cls, "choices", choices)
    monkeypatch.setattr(DataDriver, "get_one", indexed)
    picks = await DataSource.choices_for("slack", "channel", {"channel": "C0123456789"}, source=str(bot.id))

    assert [c.id for c in picks.items] == ["xoxb-agent C0123456789"], picks.detail
    assert (await DataSource.get_by_id(str(bot.id))).config == {}, "listing for a draft saves nothing"


async def test_a_choice_replaces_only_a_need_its_driver_has():
    offer = {"key": "bot", "title": "Bot", "dependencies": {"typo": {"credential": "slack_bot"}}}
    with pytest.raises(ValidationError, match="typo"):
        DataDriverSpec.model_validate({"schema": 1, "name": "chat", "offers": [offer]})
