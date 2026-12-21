"""The ``flow_conversation`` source's case in the data source matrix: one desk's team conversation holding a person's
message that tags the agent, so a sync lists one call; a send is the agent's free text into that conversation (the hub
is a double). And its ``Double``: the hub of a machine signed in as the desk's internal agent."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.sources.credentials import ResolvedSecrets

DESK = mint_uuid()
ME = "agent-identity-matrix"


class Double:
    """flow_conversation as a test double: the hub of a machine signed in as the desk's internal agent. The hub
    sends a team conversation's messages to this machine, where they are kept as rows the source lists; what the
    source says is a request to the hub. A teammate's message here tags the agent, so it calls it."""

    provider = "flow_conversation"

    #: The stranger who writes in: a teammate's hub id.
    sender = "user-matrix"

    def __init__(self) -> None:
        self.desk = mint_uuid()
        self.config: dict = {"desk_project_id": self.desk}
        self.fields: dict = {}
        self.posts: list[dict] = []
        #: The statuses the hub's next answers carry, one each.
        self.failures: list[int] = []
        #: What the hub has not sent to this machine yet: ``(conversation id, message id, text, sender)``.
        self._unsent: list[tuple[str, str, str, str]] = []
        #: teammate → the team conversation they write in; ``_known``: the ones this machine holds.
        self._open: dict[str, str] = {}
        self._known: set[str] = set()
        self._patched: list[tuple[object, str, object]] = []

    def __enter__(self) -> "Double":
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        source_module = asset_module("flow_conversation")
        for owner, name, value in (
            (source_module, "try_read_agent_login", lambda: ME),
            (HubProxy, "call", staticmethod(self._call)),
        ):
            self._patched.append((owner, name, vars(owner)[name]))
            setattr(owner, name, value)
        return self

    def __exit__(self, *exc) -> None:
        while self._patched:
            owner, name, value = self._patched.pop()
            setattr(owner, name, value)

    async def _call(self, method, entity_type, entity_id=None, action=None, sub_path=None, *, payload=None, **_kw):
        if method == "GET" and self.failures:
            raise HubError(self.failures.pop(0), "the service failed")
        if (method, entity_type, action) != ("POST", "conversation", "add_message") or entity_id not in self._known:
            raise HubError(404, f"no {entity_type}/{entity_id}/{action}")
        message_id = mint_uuid()
        self.posts.append({"to": entity_id, "text": payload["text"], "thread": entity_id, "external_id": message_id})
        return {"id": message_id, "conversation_id": entity_id}

    async def credentials(self, _row) -> ResolvedSecrets:
        """The login is the machine's: a row holds no credential. A source is opened to be read, and by then the
        hub has sent this machine what was written -- unless it is failing: then, once, nothing arrives."""
        if self.failures:
            self.failures.pop(0)
        else:
            await self._send_to_machine()
        return ResolvedSecrets()

    async def _send_to_machine(self) -> None:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

        unsent, self._unsent = self._unsent, []
        for conversation_id, message_id, text, sender in unsent:
            if conversation_id not in self._known:
                self._known.add(conversation_id)
                await Conversation(
                    id=conversation_id,
                    title=f"[ticket {mint_uuid()}] Matrix",
                    kind="helpdesk_team",
                    remote_project_id=self.desk,
                ).save(notify=False)
            fm = FlowMessage.model_validate(
                {"conversation_id": conversation_id, "text": text, "sender_id": sender, "mentions": [ME], "remote": True}
            )
            fm.id = message_id
            await fm.save(None, notify=False)

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """``sender`` writes into team conversation ``thread``, or into the one they work in, tagging the agent: the
        hub sends it to this machine before the next pass."""
        conversation_id = thread or self._open.setdefault(sender, mint_uuid())
        message_id = mint_uuid()
        self._unsent.append((conversation_id, message_id, text, sender))
        return {"external_id": f"{message_id}:tagged", "thread": conversation_id}

    def sent(self) -> list[dict]:
        """Everything the source said into a team conversation, oldest first."""
        return list(self.posts)

    def fail_next(self, status: int) -> None:
        """The hub fails once with ``status``: its next answer, and what it would have sent this machine by the
        next pass, which arrives a pass late."""
        self.failures.append(status)


@contextmanager
def case(monkeypatch, tmp_path):
    source_module = asset_module("flow_conversation")
    monkeypatch.setattr(source_module, "try_read_agent_login", lambda: ME)

    async def call(method, entity_type, entity_id, action, sub_path=None, *, payload=None, **_kw):
        return {"id": mint_uuid(), "conversation_id": entity_id}

    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    monkeypatch.setattr(HubProxy, "call", staticmethod(call))

    async def prepare(_source_id: str) -> dict:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

        conversation_id = mint_uuid()
        await Conversation(
            id=conversation_id, title=f"[ticket {mint_uuid()}] Matrix", kind="helpdesk_team", remote_project_id=DESK
        ).save(notify=False)
        fm = FlowMessage.model_validate(
            {
                "conversation_id": conversation_id,
                "text": "@agent are all 12 invoices in the cloud?",
                "sender_id": "user-matrix",
                "mentions": [ME],
                "remote": True,
            }
        )
        fm.id = mint_uuid()
        await fm.save(None, notify=False)
        return {"send": {"to": conversation_id, "thread_key": conversation_id, "text": "matrix send"}}

    yield {
        "config": {"desk_project_id": DESK},
        "min_items": 1,
        "prepare": prepare,
        "send": {"to": "set by prepare", "text": "matrix send"},
    }
