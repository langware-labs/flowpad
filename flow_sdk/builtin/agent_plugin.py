"""AgentPlugin: a plugin this project makes, the indexed row of its ``plugin.json``.

The row is a name and a place. What the plugin holds, what stops a release and what was released are read from
the project and git when asked (``flow_sdk/plugins``), so nothing here can be out of date.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.core import Entity
from flow_sdk.core import action as core_action
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    PartKind,
    PlaceId,
    PlaceState,
    PluginPlacesSpec,
    PluginReleaseSpec,
    PluginSummarySpec,
    PluginTarget,
    PluginTestSpec,
    PluginTestsSpec,
    PublishedPluginSpec,
    ReleasePlaceSpec,
)
from flow_sdk.schema.types import EntityType

if TYPE_CHECKING:
    from flow_sdk.builtin.project import Project
    from flow_sdk.plugins.checks import KeyInFile
    from flow_sdk.plugins.ledger import Ledger
    from flow_sdk.plugins.view import Look


def _refused(message: str, code: str = "", status: int = 409) -> ApiFailResponse:
    return ApiFailResponse(message=message, status_code=status, data={"code": code})


def _keys(parts: list[dict[str, str]]) -> list[tuple[PartKind, str]]:
    return [(PartKind(p["kind"]), str(p["name"])) for p in parts]


class AgentPlugin(Entity):
    """The ROW; its shape on disk is ``PluginManifestSpec``."""

    type: str = APIField(default=EntityType.AGENT_PLUGIN.value)

    # PRIVATE: the path is this machine's.
    asset_ref: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    description: str = APIField(default="")
    version: str = APIField(default="")

    _api_visible: ClassVar[bool] = True

    # ── reading ──

    @classmethod
    async def index_file(cls, path: Path, project_id: str) -> "AgentPlugin":
        """The row of the ``plugin.json`` at ``path``, after it was written."""
        from flow_sdk.fs_store.resolve import index_one, resolve_asset  # noqa: PLC0415

        resolved = await resolve_asset(path, write=True, type_name=EntityType.AGENT_PLUGIN.value)
        await index_one(resolved, notify=True, scope="project", project_id=project_id)
        return await cls.get_one({"id": resolved.id})

    @classmethod
    async def of_project(cls, project_id: str) -> list["AgentPlugin"]:
        rows = await cls.get_all({"project_id": project_id})
        there = [r for r in rows if r.asset_ref and Path(r.asset_ref).is_file()]
        # The project's own first, then ``plugins/<name>/`` by name.
        return sorted(there, key=lambda r: (Path(r.asset_ref).parent.parent.name == "plugins", r.name or ""))

    async def look(self) -> "Look":
        from flow_sdk.plugins.view import Look  # noqa: PLC0415

        return await asyncio.to_thread(Look, str(self.id), Path(self.asset_ref or ""))

    async def releases(self, look: "Look") -> list[PluginReleaseSpec]:
        from flow_sdk.plugins.release import releases_of  # noqa: PLC0415

        rows = await asyncio.to_thread(releases_of, look.home, look.ledger)
        return [self._settled(r, look.ledger) for r in rows]

    def _settled(self, release: PluginReleaseSpec, ledger: "Ledger") -> PluginReleaseSpec:
        """A release whose run is gone (Flowpad was restarted) is stopped, not running."""
        from flow_sdk.core.compute_op import durable  # noqa: PLC0415
        from flow_sdk.schema.data_spec.compute_call_spec import CallState  # noqa: PLC0415

        if not release.running:
            return release
        call = durable.read(ledger.calls, release.call_id) if release.call_id else None
        if call is not None and call.state is CallState.RUNNING:
            return release
        places = [p.model_copy(update={"state": PlaceState.WAITING}) if p.state is PlaceState.RUNNING else p for p in release.places]
        said = call.error if call is not None and call.state is CallState.FAILED else ""
        return ledger.save(release.model_copy(update={"running": False, "error_code": "stopped", "error": said or "", "places": places}))

    async def summary(self) -> PluginSummarySpec:
        view = await self.page()
        return PluginSummarySpec(**{k: getattr(view, k) for k in PluginSummarySpec.model_fields})

    async def page(self):
        look = await self.look()
        releases = await self.releases(look)
        return await asyncio.to_thread(look.view, releases, self.created_date)

    async def _project(self) -> "Project | None":
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        return await Project.get_one({"id": self.project_id}) if self.project_id else None

    async def _written(self) -> ApiSuccessResponse:
        """After a change to the plugin's file: the row follows it, and every open page hears of it."""
        row = await type(self).index_file(Path(self.asset_ref or ""), str(self.project_id or ""))
        return ApiSuccessResponse(data=(await row.page()).model_dump(mode="json"))

    @core_action.get(action_name="view")
    async def view_action(self):
        """`GET /agent_plugin/<id>/view`: its parts, where each works, what changed since the last release."""
        return ApiSuccessResponse(data=(await self.page()).model_dump(mode="json"))

    @core_action.get(action_name="checks")
    async def checks_action(self):
        """`GET /agent_plugin/<id>/checks`: what stops a release, and the fixes that can be undone."""
        look = await self.look()
        return ApiSuccessResponse(data=(await asyncio.to_thread(look.checks_page)).model_dump(mode="json"))

    @core_action.get(action_name="releases")
    async def releases_action(self):
        """`GET /agent_plugin/<id>/releases`: every version, newest first."""
        rows = await self.releases(await self.look())
        return ApiSuccessResponse(data={"releases": [r.model_dump(mode="json") for r in rows]})

    @core_action.get(action_name="release-plan")
    async def release_plan_action(self):
        """`GET /agent_plugin/<id>/release-plan`: what the release dialog opens with."""
        from flow_sdk.plugins.release import plan  # noqa: PLC0415

        look = await self.look()
        out = await asyncio.to_thread(plan, look.home, look.parts, look.ledger)
        return ApiSuccessResponse(data=out.model_dump(mode="json"))

    @core_action.get(action_name="use")
    async def use_action(self):
        """`GET /agent_plugin/<id>/use`: how many people have it in a project, as Flowpad counts them. None when
        nobody can say (signed out, not published)."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        try:
            said = await HubProxy.call("GET", "project", str(self.project_id), "plugin_people", params={"typeid": str(self.typeid)}, quiet=True)
        except HubError:
            said = {}
        return ApiSuccessResponse(data={"people": (said or {}).get("people")})

    # ── what goes in, and what it says ──

    @core_action.post(action_name="parts")
    async def parts_action(self, parts: list[dict[str, str]]):
        """`POST /agent_plugin/<id>/parts {parts: [{kind, name}]}`: what goes in."""
        from flow_sdk.plugins.edit import set_parts  # noqa: PLC0415

        await asyncio.to_thread(set_parts, (await self.look()).home, _keys(parts))
        return await self._written()

    @core_action.post(action_name="settings")
    async def settings_action(self, settings: dict[str, Any]):
        """`POST /agent_plugin/<id>/settings {settings: {name?, description?, made_for?, places?}}`."""
        from flow_sdk.plugins.checks import name_ok  # noqa: PLC0415
        from flow_sdk.plugins.edit import set_settings  # noqa: PLC0415

        name, places, made_for = settings.get("name"), settings.get("places"), settings.get("made_for")
        if name is not None and not name_ok(name):
            return _refused("Use lowercase letters, digits, dots and dashes.", "name_invalid", 422)
        await asyncio.to_thread(
            set_settings, (await self.look()).home, name=name, description=settings.get("description"),
            made_for=[PluginTarget(t) for t in made_for] if made_for is not None else None,
            places=PluginPlacesSpec.model_validate(places) if places is not None else None,
        )
        return await self._written()

    @core_action.post(action_name="keep")
    async def keep_action(self, kind: str, name: str):
        """`POST /agent_plugin/<id>/keep {kind, name}`: bring back a part the last release has."""
        from flow_sdk.plugins.edit import keep  # noqa: PLC0415

        try:
            await asyncio.to_thread(keep, (await self.look()).home, (PartKind(kind), name))
        except LookupError as exc:
            return _refused(str(exc), "not_there", 404)
        return await self._written()

    # ── fixes ──

    async def _save_key(self, found: "KeyInFile") -> None:
        from flow_sdk.builtin.credential_service import save_credential  # noqa: PLC0415
        from flow_sdk.plugins.build import key_title  # noqa: PLC0415

        await save_credential(
            manifest={"vars": {found.name: {"label": key_title(found.name)}}, "needed_for": f"The {found.server} server."},
            scope="project", project_id=str(self.project_id), values={found.name: found.value}, auto_declare=True,
        )
        if await self._read_key(found.name) != found.value:
            raise RuntimeError(f"{found.name} was not kept, so it stays in the file")

    async def _read_key(self, name: str) -> str:
        from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: PLC0415

        held = (await resolve_project_secrets(await self._project(), only=[name])).get(name)
        return held.get_secret_value() if held is not None else ""

    @core_action.post(action_name="fix")
    async def fix_action(self):
        """`POST /agent_plugin/<id>/fix`: everything Flowpad can put right by itself."""
        from flow_sdk.builtin.credential_service import CredentialError  # noqa: PLC0415
        from flow_sdk.plugins.fixes import README, take_keys_out, write_readme  # noqa: PLC0415

        look = await self.look()
        to_fix = {c.code for c in look.checks(ask_directory=False) if c.fixable}
        kept = [f for f in look.ledger.fixes() if f.code not in to_fix]
        try:
            fixed = await take_keys_out(look.home, look.parts, self._save_key)
        except (CredentialError, RuntimeError) as exc:
            return _refused(str(exc), "key_not_kept")
        if README in to_fix:
            fixed.append(await asyncio.to_thread(write_readme, look.home, (await self.look()).parts))
        look.ledger.save_fixes([*kept, *fixed])
        await self.notify_updated()
        return await self.checks_action()

    @core_action.post(action_name="undo")
    async def undo_action(self, code: str, path: str):
        """`POST /agent_plugin/<id>/undo {code, path}`: take one fix back."""
        from flow_sdk.plugins.fixes import FixRefused, undo  # noqa: PLC0415

        look = await self.look()
        fixes = look.ledger.fixes()
        fix = next((f for f in fixes if (f.code, f.path) == (code, path)), None)
        if fix is None:
            return _refused("There is nothing to undo.", "not_there", 404)
        try:
            look.ledger.save_fixes(await undo(look.home, fix, fixes, self._read_key))
        except FixRefused as refused:
            return _refused(str(refused), refused.code)
        await self.notify_updated()
        return await self.checks_action()

    # ── tests ──

    async def _tests(self, look: "Look") -> PluginTestsSpec:
        """The last results, one row for each agent this machine has; a run that is gone (Flowpad was restarted) is stopped."""
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.core.compute_op import durable  # noqa: PLC0415
        from flow_sdk.plugins import cases  # noqa: PLC0415
        from flow_sdk.schema.data_spec.compute_call_spec import CallState  # noqa: PLC0415

        held = look.ledger.tests()
        call = durable.read(look.ledger.calls, held.call_id) if held.call_id else None
        if held.running and (call is None or call.state is not CallState.RUNNING):
            said = call.error if call is not None and call.state is CallState.FAILED else ""
            held = look.ledger.save_tests(held.model_copy(update={"running": False, "error": said or "stopped"}))
        known = {r.target: r for r in held.results}
        ours = [t for t in look.home.manifest.flowpad.made_for if t in cases.WORKERS]
        here = await asyncio.gather(*(AgenticProcess.is_installed(cases.WORKERS[t]) for t in ours))
        rows = [known.get(t) or PluginTestSpec(target=t) for t, there in zip(ours, here, strict=True) if there or t in known]
        return held.model_copy(update={"cases": len(await asyncio.to_thread(cases.read, look.home)), "results": rows})

    @core_action.get(action_name="tests")
    async def tests_action(self):
        """`GET /agent_plugin/<id>/tests`: what each agent made of the test cases, last time."""
        return ApiSuccessResponse(data=(await self._tests(await self.look())).model_dump(mode="json"))

    @core_action.post(action_name="run-tests")
    async def run_tests_action(self):
        """`POST /agent_plugin/<id>/run-tests`: run the cases, with the plugin and without it, in every agent that can
        run here. It uses the person's own plan, so only they start it. Answers at once; the page follows it."""
        from flow_sdk.core.compute_op import durable  # noqa: PLC0415
        from flow_sdk.plugins import cases  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415

        look = await self.look()
        if (await self._tests(look)).running:
            return _refused("The tests are running already.", "running")

        async def keep(result: PluginTestSpec) -> None:
            held = look.ledger.tests()
            look.ledger.save_tests(held.model_copy(update={"results": [*(r for r in held.results if r.target != result.target), result]}))
            await self.notify_updated()

        async def execute(_identity: str, _attach) -> ReturnedValue:
            await ready.wait()
            error = ""
            try:
                await cases.run(str(self.id), look.home, look.parts, keep)
            except (RuntimeError, OSError, ValueError) as exc:
                error = str(exc) or type(exc).__name__
            look.ledger.save_tests(look.ledger.tests().model_copy(update={"running": False, "error": error}))
            await self.notify_updated()
            return ReturnedValue.refused(error) if error else ReturnedValue.satisfied(value=True)

        ready = asyncio.Event()
        call = durable.start(
            look.ledger.calls, block=str(self.typeid), project_id=self.project_id,
            input={"tests": True}, input_present=True, execute=execute,
        )
        look.ledger.save_tests(look.ledger.tests().model_copy(update={"call_id": call.call_id, "running": True, "error": ""}))
        ready.set()
        await self.notify_updated()
        return await self.tests_action()

    # ── releasing ──

    async def _publish(self, spec: PublishedPluginSpec) -> None:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.plugins.release import PlaceRefused  # noqa: PLC0415
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

        try:
            await HubProxy.call("POST", "project", str(self.project_id), "publish_plugin", payload={"plugin": spec.model_dump(mode="json")}, strict=True)
        except HubError as exc:
            if exc.kind in (HubFailureKind.SIGNED_OUT, HubFailureKind.NOT_CONFIGURED):
                raise PlaceRefused("sign_in", state=PlaceState.NEEDS_YOU) from exc
            if exc.status_code in (403, 404):
                raise PlaceRefused("share_project", state=PlaceState.NEEDS_YOU) from exc
            raise PlaceRefused("no_answer", exc.reason) from exc

    async def _start(self, release: PluginReleaseSpec, look: "Look", only: PlaceId | None = None) -> ApiSuccessResponse:
        """Run it on its own: it outlives this request, and a restart leaves it stopped, never run twice."""
        from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415
        from flow_sdk.core.compute_op import durable  # noqa: PLC0415
        from flow_sdk.plugins.release import Run  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415

        run = Run(look.home, str(self.typeid), look.ledger, await GitRepo.local(str(look.home.root)), self._publish, self.notify_updated)
        ready = asyncio.Event()
        started = release.model_copy(update={"running": True, "error": "", "error_code": ""})

        async def execute(identity: str, _attach) -> ReturnedValue:
            await ready.wait()
            out = await run.go(started.model_copy(update={"call_id": identity}), only)
            await type(self).index_file(Path(self.asset_ref or ""), str(self.project_id or ""))
            if out.error or out.error_code:
                return ReturnedValue.refused(out.error or out.error_code)
            return ReturnedValue.satisfied(value=out.model_dump(mode="json"))

        call = durable.start(
            look.ledger.calls, block=str(self.typeid), project_id=self.project_id,
            input={"version": release.version, "only": only.value if only else ""}, input_present=True, execute=execute,
        )
        # The page's next read says "going out", whichever comes first: it or the run's first step.
        started = look.ledger.save(started.model_copy(update={"call_id": call.call_id}))
        ready.set()
        await self.notify_updated()
        return ApiSuccessResponse(data=started.model_dump(mode="json"))

    async def _known(self, version: str) -> tuple["Look", PluginReleaseSpec | None, bool]:
        """The plugin, its release ``version``, and whether one is going out now."""
        look = await self.look()
        rows = await self.releases(look)
        return look, next((r for r in rows if r.version == version), None), any(r.running for r in rows)

    @core_action.post(action_name="release")
    async def release_action(self, version: str, notes: str = "", places: Optional[list[str]] = None):
        """`POST /agent_plugin/<id>/release {version, notes, places?}`: send it out, to every place its settings name
        or only to these of them (GitHub always: the others install from it). Answers at once; the page follows it."""
        from flow_sdk.plugins.places import wanted_places  # noqa: PLC0415
        from flow_sdk.plugins.release import plan  # noqa: PLC0415

        look, there, busy = await self._known(version)
        if busy:
            return _refused("A release is going out already.", "busy")
        offered = (await asyncio.to_thread(plan, look.home, look.parts, look.ledger)).versions
        if version not in offered.values() or (there is not None and there.released_at):
            return _refused(f"{version} is not the next version.", "version_taken")
        to = [p for p in wanted_places(look.home) if places is None or p is PlaceId.GITHUB or p.value in places]
        rows = [ReleasePlaceSpec(id=p) for p in to]
        return await self._start(PluginReleaseSpec(version=version, notes=notes.strip(), places=rows), look)

    @core_action.post(action_name="retry")
    async def retry_action(self, version: str, place: str = ""):
        """`POST /agent_plugin/<id>/retry {version, place?}`: go on where it stopped, or ask one place again."""
        look, there, busy = await self._known(version)
        if there is None or busy:
            return _refused("A release is going out already." if busy else f"There is no release {version}.", "busy" if busy else "not_there")
        return await self._start(there, look, PlaceId(place) if place else None)

    @core_action.post(action_name="withdraw")
    async def withdraw_action(self, version: str, why: str):
        """`POST /agent_plugin/<id>/withdraw {version, why}`: people get the version before it again, as the next one."""
        from flow_sdk.plugins.places import wanted_places  # noqa: PLC0415
        from flow_sdk.plugins.release import ReleaseStopped, withdrawal  # noqa: PLC0415

        look, there, busy = await self._known(version)
        rows = await self.releases(look)
        if busy or there is None or not rows or rows[0].version != version:
            return _refused("Only the newest version can be withdrawn, and not while one is going out.", "busy" if busy else "not_newest")
        try:
            back = withdrawal(rows, version, " ".join(why.split()))
        except ReleaseStopped as stopped:
            return _refused(str(stopped), stopped.code)
        places = [ReleasePlaceSpec(id=p) for p in wanted_places(look.home)]
        return await self._start(back.model_copy(update={"places": places}), look)

    @core_action.post(action_name="mark")
    async def mark_action(self, version: str, place: str, live: bool, reason: str = ""):
        """`POST /agent_plugin/<id>/mark {version, place, live, reason?}`: what a directory said. No directory can
        be asked, so the person who sees its page says it here."""
        look, there, _busy = await self._known(version)
        if there is None:
            return _refused(f"There is no release {version}.", "not_there", 404)
        update = {"state": PlaceState.LIVE if live else PlaceState.NOT_ACCEPTED, "code": "said_live" if live else "said_no", "detail": reason}
        places = [p.model_copy(update=update) if p.id.value == place else p for p in there.places]
        saved = look.ledger.save(there.model_copy(update={"places": places}))
        await self.notify_updated()
        return ApiSuccessResponse(data=saved.model_dump(mode="json"))

    @core_action.post(action_name="package")
    async def package_action(self, version: str):
        """`POST /agent_plugin/<id>/package {version}`: the file to upload to the Codex directory, and where it is.
        From then on its row waits for what the directory says."""
        from flow_sdk.plugins.release import ReleaseStopped, archive  # noqa: PLC0415

        look, there, _busy = await self._known(version)
        try:
            path = await asyncio.to_thread(archive, look.home.root, f"{look.home.tag(version)}:codex", look.ledger.zip(look.home.manifest.name, version))
        except ReleaseStopped as stopped:
            return _refused(str(stopped), stopped.code, 404)
        if there is not None:
            sent = {"state": PlaceState.SCANNING, "code": "in_review"}
            places = [p.model_copy(update=sent) if p.id is PlaceId.CODEX and p.code == "upload" else p for p in there.places]
            look.ledger.save(there.model_copy(update={"places": places}))
            await self.notify_updated()
        return ApiSuccessResponse(data={"path": str(path), "name": path.name})
