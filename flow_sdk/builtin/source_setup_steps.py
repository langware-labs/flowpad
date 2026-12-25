"""A message channel's setup steps — verify, the first turn, the public webhook and its hub claim — split out of
``data_source.py`` as they were. ``DataSource`` inherits them."""

from __future__ import annotations

import logging
from datetime import timezone
from typing import Any, Optional

from flow_sdk.builtin.message_channel_routes import _claims_for, _parent_rank
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.webhook_spec import WebhookDelivery
from flow_sdk.utils.serialization import iso_to_utc

logger = logging.getLogger(__name__)


async def _post_unless_unconfigured(
    entity_type: str, action: str, payload: dict, *, entity_id: Optional[str] = None
) -> Any:
    """POST to the hub (a class action, or ``entity_id``'s own); None when this box has no hub configured
    (Local mode) — the caller's "sign in to Flowpad cloud first" path. Every other hub failure raises."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    try:
        return await HubProxy.call("POST", entity_type, entity_id, action, payload=payload)
    except HubError as e:
        if e.kind is not HubFailureKind.NOT_CONFIGURED:
            raise
        return None


class SourceSetupSteps:
    """A message channel's setup steps."""

    async def step(self, name: str, *, check: bool = False, probe: bool = False, values: Optional[dict] = None):
        """Run the setup step ``name`` this source's driver declares (``flow_sdk/sources/setup_steps.py``),
        or the generic ``public-webhook``. ``check`` only asks whether it already holds. ``probe`` judges
        ``values`` without keeping anything (a question's Verify button): only a driver step declared
        ``probes=True`` can; the generic steps cannot. What the step learned (a ``SourceUpdateSpec``) is
        stored here — config, allowed senders, credential values — and the answer goes back without the
        secrets. Never raises for an outcome."""
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415
        from flow_sdk.sources import setup_steps as steps  # noqa: PLC0415
        from flow_sdk.sources.setup_steps import SourceUpdateSpec, setup_steps, step_probes  # noqa: PLC0415

        driver = await DataDriver.find(self.provider or "")
        if driver is None:
            return ReturnedValue.not_found(f"no data driver {self.provider!r}")
        typed = {k: str(v) for k, v in (values or {}).items()}
        try:
            if probe:
                method = setup_steps(driver.cls).get(name)
                if method is None or not step_probes(driver.cls, method):
                    return ReturnedValue.not_applicable(f"{name} judges no typed value")
                live = await self._open_for_setup(driver)
                answer = await getattr(live, method)(check=True, values=typed, probe=True)
            elif name == steps.PUBLIC_WEBHOOK:
                answer = await self._public_webhook(
                    driver, check=check, delivery=(values or {}).get("delivery", self.webhook_delivery)
                )
            elif name == steps.VERIFY:
                answer = await self._verify_step(check=check)
            elif name == steps.ANSWERED:
                answer = await self._answered_step(check=check)
            elif name == steps.FIRST_TURN:
                answer = await self._first_turn_step(
                    check=check,
                    wait=float((values or {}).get("wait") or 0),
                    external_id=str((values or {}).get("external_id") or ""),
                    since=str((values or {}).get("since") or ""),
                )
            elif name == steps.HEARD:
                answer = await self._heard_step(
                    check=check,
                    wait=float((values or {}).get("wait") or 0),
                    since=str((values or {}).get("since") or ""),
                )
            else:
                method = setup_steps(driver.cls).get(name)
                if method is None:
                    return ReturnedValue.not_found(f"{self.provider} has no setup step {name!r}")
                live = await self._open_for_setup(driver)
                answer = await getattr(live, method)(check=check, values=typed)
        except Exception as exc:  # noqa: BLE001 — a step that raises is a sentence for the person, not a 500
            logger.warning("setup step %s of %s failed: %s", name, self.id, exc, exc_info=True)
            return ReturnedValue.not_yet(f"{name}: {exc}")
        update = answer.value
        if isinstance(update, dict) and set(update) <= set(SourceUpdateSpec.model_fields):
            update = SourceUpdateSpec.model_validate(update)
        if isinstance(update, SourceUpdateSpec):
            if answer.ok and not (check or probe):  # a probe keeps nothing, whatever the step answered
                await self._keep(driver, update)
                if self.status == SourceStatus.SETUP.value:
                    await self.verify()  # what it kept may finish setup: live without a Verify press
            answer = answer.model_copy(update={"value": update.model_copy(update={"secrets": {}}).model_dump()})
        return answer

    async def _verify_step(self, *, check: bool):
        """The driver's own verify, as a step: ``check`` reads the status, the call re-runs it (and makes
        the source active when it passes)."""
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415

        if check:
            owed = self.setup_owed()
            return ReturnedValue.not_yet(owed) if owed else ReturnedValue.satisfied(self.status)
        verdict = await self.verify() or {}
        detail = str(verdict.get("detail") or "")
        return ReturnedValue.satisfied(detail or "verified") if verdict.get("ready") else ReturnedValue.not_yet(detail)

    async def _answered_step(self, *, check: bool):
        """Someone answers what arrives: the owning agent has a local deployment serving on this computer
        (``Agent.run_locally``, which a call here starts when none is)."""
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415
        from flow_sdk.stream_inbox.projection import owning_agent  # noqa: PLC0415

        agent = await owning_agent(self)
        if agent is None:
            return ReturnedValue.not_applicable("this source belongs to a person, not an agent")
        serving = [d for d in await agent.deployments() if d.target.provider == "local" and d.serving]
        if serving:
            return ReturnedValue.satisfied(f"{agent.name} answers here", ran=False)
        if check:
            return ReturnedValue.not_yet(f"{agent.name} is not running on this computer")
        await agent.run_locally()
        return ReturnedValue.satisfied(f"{agent.name} now answers here")

    async def _first_turn_step(self, *, check: bool, wait: float, external_id: str = "", since: str = ""):
        """Prove inbound plus our recorded reply in its conversation, optionally pinned to an external id.
        A recorded outbound proves provider acceptance, not a recipient's delivery/read receipt.
        Without ``check``, the existing human-typing wait applies."""
        import asyncio  # noqa: PLC0415
        import time  # noqa: PLC0415

        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415
        from flow_sdk.sources.setup_steps import FirstTurnProofSpec  # noqa: PLC0415

        allowed = {"".join(ch for ch in s if ch.isalnum()) for s in (self.allowed_senders or [])}

        after = iso_to_utc(since) if since else None
        if since and after is None:
            return ReturnedValue.not_yet("since must be an ISO-8601 timestamp")

        async def talked():
            rows = await SourceItem.get_all({"data_source_id": str(self.id)}) or []
            incoming = []
            for row in rows:
                if row.sent_by_us or (external_id and row.external_id != external_id):
                    continue
                occurred = iso_to_utc(row.occurred_at or "")
                if after is not None and (occurred is None or occurred < after):
                    continue
                author = "".join(ch for ch in str(row.author_external_id or "") if ch.isalnum())
                if self.open_to_all or not allowed or author in allowed:
                    incoming.append(row)
            for reply in rows:
                if not reply.sent_by_us:
                    continue
                for first in incoming:
                    same_thread = bool(first.thread_key) and first.thread_key == reply.thread_key
                    correlated = (
                        reply.reply_to_external_id == first.external_id if reply.reply_to_external_id else same_thread
                    )
                    if correlated and (reply.occurred_at or "") >= (first.occurred_at or ""):
                        return FirstTurnProofSpec(
                            incoming_external_id=first.external_id, reply_external_id=reply.external_id
                        ), True
            return None, bool(incoming)

        deadline = time.monotonic() + (0 if check else max(0.0, wait))
        while True:
            proof, received = await talked()
            if proof:
                return ReturnedValue.satisfied("a message came in and the answer went back", ran=not check, value=proof)
            if time.monotonic() >= deadline:
                return ReturnedValue.not_yet(
                    "Message received; waiting for the agent reply."
                    if received
                    else "Send a message from your phone to try the agent.",
                )
            # A wait on a person, polled at a human pace: the person is typing on their phone.
            await asyncio.sleep(2.0)

    async def _heard_step(self, *, check: bool, wait: float, since: str = ""):
        """Something arrived: a message of this source — anyone's, the person's own included — written after
        ``since`` (ISO-8601; else after the source was verified). The proof a connected source hears its
        channel; a reply is not required (``first-turn`` is that). Without ``check`` it waits up to ``wait``
        seconds, at a human pace."""
        import asyncio  # noqa: PLC0415
        import time  # noqa: PLC0415

        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415

        after = iso_to_utc(since) if since else self.verified_at
        if since and after is None:
            return ReturnedValue.not_yet("since must be an ISO-8601 timestamp")
        if after is not None and after.tzinfo is None:
            after = after.replace(tzinfo=timezone.utc)

        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        by_source = ExpressionNode(op=QueryOp.EQ, operands=["data_source_id", str(self.id)])
        match = (
            by_source
            if after is None
            else ExpressionNode(
                op=QueryOp.AND,
                operands=[
                    by_source,
                    ExpressionNode(op=QueryOp.GE, operands=["occurred_at", after.isoformat()]),
                ],
            )
        )

        async def heard() -> Optional[SourceItem]:
            rows = await SourceItem.get_all(QueryFilter(match=match, order_by=[{"occurred_at": "desc"}], limit=1)) or []
            return next((row for row in rows if iso_to_utc(row.occurred_at or "") is not None), None)

        deadline = time.monotonic() + (0 if check else max(0.0, wait))
        while True:
            row = await heard()
            if row is not None:
                return ReturnedValue.satisfied(
                    f"heard: {(row.name or row.body or row.external_id or '')[:60]}", ran=not check
                )
            if time.monotonic() >= deadline:
                return ReturnedValue.not_yet(
                    "Nothing has arrived yet — send a message where this source listens." + await self._delivery_hint()
                )
            await asyncio.sleep(2.0)

    async def _delivery_hint(self) -> str:
        """Where the provider must post for a pushed source: this source's own hub URL. Named when nothing arrives,
        because the one silent failure of a pushed source is a provider pointed at another (older) URL."""
        if self.webhook_delivery is not WebhookDelivery.HUB:
            return ""
        try:
            own = await self._own_account_claims()
        except Exception:  # noqa: BLE001 — no hub: no hint
            return ""
        url = next((str(c.get("url") or "") for c in own if c.get("url")), "")
        return (
            f" Live delivery needs the provider to post to exactly {url} (an app made from an older link posts elsewhere)."
            if url
            else ""
        )

    async def _own_account_claims(self) -> list[dict]:
        """The hub's account claims that deliver to THIS source — never the URL in the credential: sources of
        one driver share that credential, so a held URL may be a sibling's (proven with the sibling's app)."""
        from flow_sdk.builtin.data_source import _hub_claims  # noqa: PLC0415

        return [
            c for c in _claims_for(await _hub_claims(), str(self.id)) if (c.get("claim") or {}).get("kind") == "account"
        ]

    async def _open_for_setup(self, driver):
        """This source, opened as far as its setup allows: with its credential when it resolves, else
        without one — the step that stores the credential runs before there is one to read."""
        from flow_sdk.sources.credentials import ResolvedSecrets  # noqa: PLC0415

        try:
            return await driver.open(self)
        except Exception:  # noqa: BLE001 — no credential yet is the normal first step
            return await driver.open(self, credentials=ResolvedSecrets())

    async def _keep(self, driver, update) -> None:
        """Store what a setup step learned: config on the file, senders on the row, secrets in the credential."""
        if (
            update.config
            or update.allowed_senders is not None
            or update.open_to_all is not None
            or update.owner
            or update.webhook_delivery is not None
        ):
            if update.webhook_delivery is not None:
                self.webhook_delivery = update.webhook_delivery
            if update.config:
                self.config = {**(self.config or {}), **update.config}
            if update.allowed_senders is not None:
                self.allowed_senders = list(update.allowed_senders)
            if update.open_to_all is not None:
                self.open_to_all = update.open_to_all
            if update.owner:
                self.owner = TypeId._pydantic_validate(update.owner)
            await self.save()
            if update.config:  # a step that links an account keeps it there
                from flow_sdk.contacts.own import learn_account  # noqa: PLC0415

                await learn_account(self)
        if update.secrets:
            from flow_sdk.builtin.credential_service import set_credential_by_name  # noqa: PLC0415

            auth = driver.auth
            if auth is None or not auth.credential:
                raise ValueError(f"{self.provider} names no credential to keep {sorted(update.secrets)} in")
            unknown = set(update.secrets) - set(auth.vars)
            if unknown:
                raise ValueError(f"{self.provider}'s credential has no {sorted(unknown)}")
            project = await self._own_project()
            await set_credential_by_name(
                auth.credential,
                {auth.vars[key]: value for key, value in update.secrets.items()},
                project_id=str(project.id) if project is not None else None,
            )

    async def _own_project(self):
        """Where what this source's setup learns is kept: the SAME project its credentials are read from
        (``owner_project`` — the owning agent's; None, the user scope, for a user-owned row). It used
        ``_resolve_scope_project``, which answers PLACEMENT and is None for a saved row outside a
        project-scoped request: a step's secrets were written to the user scope while the source read its
        owner's project, so a step that ran still failed its own check."""
        from flow_sdk.ingest.credentials import owner_project  # noqa: PLC0415

        return await owner_project(self)

    async def _public_webhook(self, driver, *, check: bool, delivery: str = "hub"):
        """The generic step for a driver that takes pushes (its ``webhook`` block): a stable public URL for
        THIS desktop, held by the hub (``webhook/create_for_desktop``) and delivered over its socket, stored
        as the driver's URL variable. A config ``verify_token`` (made here when the driver declares one and it
        is empty) lets the hub answer the provider's handshake itself."""
        import secrets  # noqa: PLC0415

        from flow_sdk.builtin.data_source import _hub_claims  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415
        from flow_sdk.schema.data_spec.webhook_spec import WEBHOOK_ROUTE  # noqa: PLC0415
        from flow_sdk.sources.setup_steps import SourceUpdateSpec  # noqa: PLC0415

        hook = driver.webhook
        if hook is None:
            return ReturnedValue.not_applicable(f"{self.provider} takes no pushes")
        try:
            held = (await driver.credentials_for(self)).values.get(hook.url_var)
        except Exception:  # noqa: BLE001 — no credential declared yet: nothing held
            held = None
        from flow_sdk.sources.setup_steps import SetupShown  # noqa: PLC0415

        delivery = WebhookDelivery(delivery)
        if delivery is WebhookDelivery.DIRECT:
            from flow_sdk.server.webhook_listener import callback_base_url  # noqa: PLC0415

            if driver.cls.webhook_authentic is None:
                return ReturnedValue.not_applicable("direct delivery requires a driver signature verifier")
            base = await callback_base_url(start=not check)
            if base is None:
                return ReturnedValue.not_yet("direct webhook listener is not running")
            callback = base + WEBHOOK_ROUTE.format(name=self.provider) + f"?source_id={self.id}"
            current = held.get_secret_value() if held is not None else ""
            if check and current != callback:
                return ReturnedValue.not_yet("direct webhook callback is not configured")
            config = {}
            if not (self.config or {}).get("verify_token") and "verify_token" in (driver.config or {}):
                config["verify_token"] = secrets.token_urlsafe(24)
            return ReturnedValue.satisfied(
                "direct webhook is ready",
                ran=not check,
                value=SourceUpdateSpec(
                    config=config,
                    webhook_delivery=delivery,
                    secrets={hook.url_var: callback},
                    shown=SetupShown(link=callback, connected=True),
                ),
            )
        if check:
            if self.webhook_delivery != delivery:
                return ReturnedValue.not_yet("this source uses a different webhook delivery")
            declared = await self._declared_claim(driver, dict(self.config or {}))
            kind = str((declared or {}).get("kind") or "account")
            if kind != "account":
                # A part of an account (a group) has no URL of its own: done once the hub routes THAT part here.
                wanted = {"kind": kind, "key": declared["key"]}
                routed = any(c.get("claim") == wanted for c in _claims_for(await _hub_claims(), str(self.id)))
                return (
                    ReturnedValue.satisfied(f"the hub routes this {kind} here")
                    if routed
                    else ReturnedValue.not_yet(f"the hub does not route this {kind} here yet")
                )
            if declared is not None:
                own = await self._own_account_claims()
                if not own:
                    return ReturnedValue.not_yet("no public URL of this source's own yet")
                if declared.get("key"):
                    # The URL was handed out before the account was known (a pending claim): done only once the
                    # hub holds the proof — until then the URL answers the vendor's handshake and routes nothing.
                    proven = any(str(c.get("status") or "active") == "active" for c in own)
                    return (
                        ReturnedValue.satisfied("a public URL is set and proven")
                        if proven
                        else ReturnedValue.not_yet("the hub does not hold your app's proof yet")
                    )
                return ReturnedValue.satisfied("a public URL is set")
            if not held:
                return ReturnedValue.not_yet("no public URL yet")
            return ReturnedValue.satisfied("a public URL is set")
        config: dict = {}
        token = str((self.config or {}).get("verify_token") or "")
        if not token and "verify_token" in (driver.config or {}):
            token = config["verify_token"] = secrets.token_urlsafe(24)
        claim = await self._hub_claim(driver, {**(self.config or {}), **config})
        if claim is not None and claim["parent"] is None:
            return ReturnedValue.not_yet(
                f"claim the {claim['claim']['kind']}'s account on the hub first — set up its own source"
            )
        if claim is not None and claim["claim"]["kind"] != "account":
            # A part of an account (a group) rides the account's URL: the hub routes it here by its claim, so
            # there is no URL of its own to keep — the account's stays where it is.
            data = await _post_unless_unconfigured("webhook", "chain", claim)
            if not data or not data.get("id"):
                return ReturnedValue.not_yet("the hub did not take this claim — sign in to Flowpad cloud first")
            kind, key = claim["claim"]["kind"], claim["claim"]["key"]
            return ReturnedValue.satisfied(
                f"the hub routes this {kind} ({key}) here",
                value=SourceUpdateSpec(config=config, webhook_delivery=delivery),
            )
        if claim is not None:
            # The account on the hub's chain for this vendor (``webhook/@<provider>``): the hub checks the
            # vendor's signature with the claim's own secret and hands each event to THIS channel on THIS
            # instance -- never to every desktop of the person.
            #
            # A driver that needs the URL BEFORE the account exists (an app created from a manifest naming
            # its Request URL) declares the claim with no key first: the hub holds it PENDING under the same
            # URL, and the second time through — key and proof known — that claim is proven, not replaced.
            pending = next(
                (c for c in await self._own_account_claims() if str(c.get("status") or "") == "pending"), None
            )
            if pending is not None and claim["claim"]["key"] and (claim.get("proof") or {}).get("credential"):
                data = await _post_unless_unconfigured(
                    "webhook",
                    "prove",
                    {"key": claim["claim"]["key"], "proof": claim["proof"]},
                    entity_id=str(pending["id"]),
                )
                if not data or str(data.get("status") or "") != "active":
                    return ReturnedValue.not_yet(
                        "the hub did not take your app's proof — sign in to Flowpad cloud first"
                    )
                url = str(data.get("url") or pending.get("url") or "")
                update = SourceUpdateSpec(
                    config=config,
                    webhook_delivery=delivery,
                    secrets={hook.url_var: url},
                    shown=SetupShown(link=url, connected=True),
                )
                return ReturnedValue.satisfied(
                    "the hub now checks your app's signature and delivers here", value=update
                )
            if pending is not None and not claim["claim"]["key"]:
                url = str(pending.get("url") or "")
                update = SourceUpdateSpec(
                    config=config, webhook_delivery=delivery, secrets={hook.url_var: url}, shown=SetupShown(link=url)
                )
                return ReturnedValue.satisfied(f"public URL {url}", ran=False, value=update)
            data = await _post_unless_unconfigured("webhook", "chain", claim)
            if not data or not data.get("url"):
                return ReturnedValue.not_yet("the hub did not take this account — sign in to Flowpad cloud first")
            url = str(data["url"])
            connected = str(data.get("status") or "active") == "active"
            update = SourceUpdateSpec(
                config=config,
                webhook_delivery=delivery,
                secrets={hook.url_var: url},
                shown=SetupShown(link=url, connected=connected),
            )
            return ReturnedValue.satisfied(f"public URL {url}", value=update)
        body = {
            "name": f"{self.provider}-{self.id}",
            "default_path": WEBHOOK_ROUTE.format(name=self.provider),
            "filters": {"methods": list(hook.methods), "required_headers": list(hook.required_headers)},
            **({"verify_token": token} if token else {}),
        }
        data = await _post_unless_unconfigured("webhook", "create_for_desktop", body)
        if not data or not data.get("url"):
            return ReturnedValue.not_yet("sign in to Flowpad cloud first — the public URL is held by the hub")
        update = SourceUpdateSpec(config=config, webhook_delivery=delivery, secrets={hook.url_var: str(data["url"])})
        return ReturnedValue.satisfied(f"public URL {data['url']}", value=update)

    async def _declared_claim(self, driver, config: dict) -> Optional[dict]:
        """What the driver declares as its hub claim (``hub_claim``) given this source's secrets, or None."""
        declare = driver.cls.hub_claim
        if declare is None:
            return None
        try:
            values = (await driver.credentials_for(self)).values
        except Exception:  # noqa: BLE001 — no credential yet: nothing to claim with
            return None
        secrets = {k: v.get_secret_value() for k, v in values.items() if v is not None and v.get_secret_value()}
        return declare(config, secrets) or None

    async def _hub_claim(self, driver, config: dict) -> Optional[dict]:
        """The chain request for a driver that declares its account as a hub claim (``hub_claim``), or None.

        A declared claim with ``kind`` and ``under`` (``{kind, key}``) is a claim chained under one of the
        person's own claims — a group under its number's account: its ``parent`` is that claim's id (the one
        delivering to this instance when there are several places), or ``None`` while it is not claimed yet."""
        from flow_sdk.builtin.data_source import _hub_claims  # noqa: PLC0415

        claim = await self._declared_claim(driver, config)
        if not claim:
            return None
        from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

        instance = instance_uid()
        parent: Optional[str] = f"@{claim['provider']}"
        under = claim.get("under")
        if isinstance(under, dict):
            held = sorted(
                (
                    c
                    for c in await _hub_claims()
                    if c.get("provider") == claim["provider"]
                    and c.get("status", "active") == "active"
                    and (c.get("claim") or {}).get("kind") == under.get("kind")
                    and (c.get("claim") or {}).get("key") == under.get("key")
                ),
                # The claim the vendor's deliveries reach first: one routed HERE, then one routed anywhere at all
                # (a claim left with no target delivers nothing, so a part chained under it would never be reached).
                key=lambda c: _parent_rank(c, instance),
            )
            parent = str(held[0]["id"]) if held and held[0].get("id") else None
        return {
            "parent": parent,
            "claim": {"kind": str(claim.get("kind") or "account"), "key": claim["key"]},
            "proof": claim.get("proof") or {},
            "target": {"kind": "desktop", "instance_id": instance, "data_source_id": str(self.id)},
        }
