"""The app a conversation is shown through: this computer's own choice, never somebody else's."""

import pytest

from flow_sdk.builtin.conversation import APP_ROLE, Conversation
from flow_sdk.builtin.conversation_channel import channel_spec
from flow_sdk.db.drivers.db_base_record import TypeId
from flow_sdk.schema.data_spec.nano_app_spec import read_nano_app

CONV_ID = "11111111-aaaa-4bbb-9ccc-000000000010"
APP, OTHER = (TypeId(f"micro_app-11111111-aaaa-4bbb-9ccc-0000000000{n}") for n in (20, 21))


@pytest.fixture
def stored(monkeypatch):
    row = Conversation(id=CONV_ID, title="c")

    async def get_one(cls, query):  # noqa: ARG001
        return row

    async def save(self, *_a, **_k):
        return self

    monkeypatch.setattr(Conversation, "get_one", classmethod(get_one))
    monkeypatch.setattr(Conversation, "save", save)
    return row


async def test_set_app_chooses_one_changes_it_and_takes_it_back(stored):
    conv = Conversation(id=CONV_ID, title="c")
    await conv.set_app(APP)
    assert (conv.app, stored.app) == (APP, APP)
    await conv.set_app(str(OTHER))
    assert stored.app == OTHER and APP not in stored.private_context_entities
    await conv.set_app(None)
    assert (conv.app, stored.app) == (None, None)
    with pytest.raises(ValueError, match="web app"):
        await conv.set_app("task-11111111-aaaa-4bbb-9ccc-000000000090")


def test_an_app_somebody_shared_draws_nothing():
    conv = Conversation(id=CONV_ID, title="c")
    conv.add_shared_context_entities(APP, data=APP_ROLE)
    assert conv.app is None
    conv.add_private_context_entities(APP)   # linked here too, still not chosen
    assert conv.app is None


async def test_the_choice_never_leaves_this_computer(stored):
    await stored.set_app(APP)
    assert "private_context_entities_" in Conversation.fields_not_sent_to_hub()
    assert "private_context_entity_data" in Conversation.fields_not_sent_to_hub()


def test_a_nano_app_may_declare_a_panel_and_a_plain_channel_has_no_app():
    page = '<script type="application/json" id="nano-app">{"name": "n"}</script><template data-slot="panel">p</template>'
    assert read_nano_app(page).slots == ["panel", "page"]
    assert channel_spec(None).app == ""
