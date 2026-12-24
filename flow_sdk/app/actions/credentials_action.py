"""Credentials HTTP action — a thin wrapper over ``builtin/credential_service``.

Addressed as ``/api/v1/graph/compute_node/@local/credentials/...``:

  GET    /credentials/status?project_id=   → CredentialsStatusSpec (names only)
  POST   /credentials/save                 → body {scope, project_id?, typeid?, manifest, values?} → summary
  POST   /credentials/values               → body {typeid, values} → summary
  POST   /credentials/set                  → body {name, project_id?, values, choice?} → summary (declares from its template)
  POST   /credentials/delete               → body {typeid} → {deleted, kept}

A refusal carries ``data.error_code`` when the condition is fixable (a
committable ``.env.local``, a disabled vault). A value is never returned.
"""

from __future__ import annotations

import logging

from flow_sdk.core import action
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse

logger = logging.getLogger(__name__)


def _summary(spec) -> dict:
    """What a caller needs after a write: which credential, and where it lives."""
    return {
        "typeid": str(spec.typeid),
        "name": str(spec.name or ""),
        "title": spec.title or str(spec.name or ""),
        "scope": spec.scope,
        "project_id": spec.project_id,
    }


@action.all(action_name="credentials", methods=["get", "post"], types="all")
async def credentials_action() -> ApiResponse:
    from flow_sdk.builtin.credential_service import (  # noqa: PLC0415
        CredentialError,
        declare_credential,
        delete_credential,
        get_project,
        load_credential,
        refused_files,
        rewrite_file,
        save_credential,
        set_credential_by_name,
        set_credential_values,
    )

    request_info = get_current_request_info()
    if not request_info or not request_info.request:
        return ApiFailResponse(message="No request info available")

    method = request_info.request.method.upper()
    sub_path = (request_info.sub_path or "").strip("/")
    if sub_path.startswith("sealed/"):
        return await _sealed(method, sub_path[len("sealed/") :], request_info.request)
    try:
        if method == "GET" and sub_path == "status":
            from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

            params = request_info.request.query_params
            project_id = params.get("project_id")
            project = await get_project(project_id)
            if project_id and project is None:
                return ApiFailResponse(message="project not found")
            try:
                status = await credentials_status(project, params.get("deployment_id") or "")
            except ValueError as e:
                return ApiFailResponse(message=str(e))
            status = status.model_copy(update={"refused": await refused_files(project)})
            return ApiSuccessResponse(data=status.model_dump(mode="json"))
        if sub_path.startswith("managers/") or sub_path.startswith("cloud/") or sub_path == "cloud-link":
            from flow_sdk.builtin import credential_service as svc  # noqa: PLC0415

            params = request_info.request.query_params
            payload = (await request_info.get_post_data() or {}) if method == "POST" else {}
            parts = sub_path.split("/")
            if sub_path == "cloud-link":
                if method == "GET":
                    return ApiSuccessResponse(data=await svc.cloud_link(params.get("project_id") or ""))
                return ApiSuccessResponse(
                    data=await svc.set_cloud_link(
                        payload.get("project_id") or "", payload.get("link"), as_default=bool(payload.get("as_default"))
                    )
                )
            if parts[0] == "cloud" and len(parts) == 3 and parts[2] == "projects" and method == "GET":
                return ApiSuccessResponse(data=await svc.cloud_projects(parts[1]))
            if parts[0] == "managers" and len(parts) == 3:
                name, verb = parts[1], parts[2]
                if verb == "discover" and method == "GET":
                    return ApiSuccessResponse(data=await svc.discover_manager(name, params.get("project_id") or ""))
                if verb == "sign-in" and method == "POST":
                    return ApiSuccessResponse(data=await svc.sign_in_manager(name))
                if verb == "install" and method == "POST":
                    return ApiSuccessResponse(data=await svc.install_manager(name))
            return ApiFailResponse(message=f"Unknown {method} credentials/{sub_path}")
        if method == "GET" and sub_path in ("managers", "vaults", "active"):
            from flow_sdk.builtin import credential_service as svc  # noqa: PLC0415

            if sub_path == "managers":
                return ApiSuccessResponse(data={"managers": svc.list_managers()})
            if sub_path == "active":
                params = request_info.request.query_params
                return ApiSuccessResponse(
                    data=await svc.active_vault(params.get("project_id") or "", params.get("target") or "")
                )
            return ApiSuccessResponse(
                data=await svc.list_vaults(request_info.request.query_params.get("project_id") or "")
            )
        if method == "POST":
            payload = await request_info.get_post_data() or {}
            if sub_path == "save":
                manifest = dict(payload.get("manifest") or {})
                # An older client still says where values live in the manifest: that is the
                # deployment's now, so it becomes the store choice. Per-environment overrides
                # have no meaning here any more (the boot lift moved existing ones).
                legacy_store = manifest.pop("value_store", None)
                manifest.pop("environments", None)
                spec = await save_credential(
                    manifest=manifest,
                    scope=payload.get("scope"),
                    project_id=payload.get("project_id"),
                    typeid=payload.get("typeid"),
                    values=payload.get("values") or {},
                    deployment_id=payload.get("deployment_id"),
                    store=payload.get("store") or legacy_store,
                    auto_declare=payload.get("auto_declare") is True,
                )
                return ApiSuccessResponse(data=_summary(spec))
            if sub_path == "rewrite":
                done = await rewrite_file(payload.get("name") or "", payload.get("project_id"))
                return ApiSuccessResponse(data=done.model_dump(mode="json"))
            if sub_path == "load":  # names only: no value leaves this process
                return ApiSuccessResponse(
                    data=await load_credential(payload.get("name") or "", payload.get("project_id") or "")
                )
            if sub_path == "values":
                spec = await set_credential_values(
                    payload.get("typeid") or "", payload.get("values") or {}, payload.get("deployment_id")
                )
                return ApiSuccessResponse(data=_summary(spec))
            if sub_path == "set":
                spec = await set_credential_by_name(
                    payload.get("name") or "",
                    payload.get("values") or {},
                    project_id=payload.get("project_id"),
                    deployment_id=payload.get("deployment_id"),
                    choice=payload.get("choice") or "",
                    read_files=bool(payload.get("read_files")),
                )
                return ApiSuccessResponse(data=_summary(spec))
            if sub_path == "declare":
                spec = await declare_credential(
                    payload.get("manifest") or {}, project_id=payload.get("project_id") or ""
                )
                return ApiSuccessResponse(data=_summary(spec))
            # On a deployment's machine: the hub places the deployment's values (``credential_service``).
            if sub_path == "drop":
                from flow_sdk.builtin.credential_service import drop_folder  # noqa: PLC0415

                return ApiSuccessResponse(data={"dir": str(drop_folder())})
            if sub_path == "place":
                from flow_sdk.builtin.credential_service import place_values  # noqa: PLC0415

                return ApiSuccessResponse(
                    data=await place_values(
                        payload.get("deployment_id") or "",
                        payload.get("project_id") or "",
                        payload.get("file") or "",
                        payload.get("environment") or "",
                    )
                )
            if sub_path == "connections":
                from flow_sdk.builtin.credential_service import place_connections  # noqa: PLC0415

                return ApiSuccessResponse(data=await place_connections(payload.get("file") or ""))
            if sub_path == "unplace":
                from flow_sdk.builtin.credential_service import unplace_values  # noqa: PLC0415

                return ApiSuccessResponse(
                    data=await unplace_values(
                        payload.get("deployment_id") or "",
                        payload.get("project_id") or "",
                        list(payload.get("names") or []),
                        payload.get("environment") or "",
                    )
                )
            if sub_path == "teardown":
                # The deployment's machine is about to go: its sources undo what they set up at providers.
                from flow_sdk.builtin.data_source import teardown_sources  # noqa: PLC0415

                return ApiSuccessResponse(data={"sources": await teardown_sources()})
            if sub_path == "use-mine":
                from flow_sdk.builtin.readiness import use_mine  # noqa: PLC0415

                names = payload.get("names")
                return ApiSuccessResponse(
                    data=await use_mine(payload.get("deployment_id") or "", list(names) if names else None)
                )
            # The project's vaults (``credential_service``): values between people, names only.
            if sub_path == "test":
                from flow_sdk.builtin import credential_service as svc  # noqa: PLC0415

                return ApiSuccessResponse(
                    data=await svc.test_credential(payload.get("name") or "", payload.get("project_id") or "")
                )
            if sub_path in (
                "publish",
                "fetch",
                "vault-check",
                "vault-has",
                "vault-setup",
                "grant",
                "vault-set",
                "vault-remove",
                "vault-default",
                "vault-pick",
                "vault-link",
                "vault-access",
                "vault-global",
                "vault-read",
            ):
                from flow_sdk.builtin import credential_service as svc  # noqa: PLC0415

                pid, vault = payload.get("project_id") or "", payload.get("vault") or ""
                if sub_path == "publish":
                    return ApiSuccessResponse(data=await svc.publish(payload.get("name") or "", pid, vault))
                if sub_path == "fetch":
                    name, conv = payload.get("name") or "", payload.get("conversation_id") or ""
                    if conv:  # fetched from a share: the sender learns it landed and how its test went
                        from flow_sdk.secrets.sealed_transfer import fetch_shared  # noqa: PLC0415

                        return ApiSuccessResponse(data=await fetch_shared(conv, name, pid))
                    return ApiSuccessResponse(data=await svc.fetch(name, pid))
                if sub_path == "vault-check":
                    return ApiSuccessResponse(data=await svc.vault_check(pid, vault))
                if sub_path == "vault-has":
                    return ApiSuccessResponse(data=await svc.vault_has(pid, vault, payload.get("key") or ""))
                if sub_path == "vault-setup":
                    return ApiSuccessResponse(data=await svc.vault_setup(pid, vault))
                if sub_path == "grant":
                    return ApiSuccessResponse(data=await svc.grant(pid, vault, payload.get("email") or ""))
                if sub_path == "vault-default":
                    return ApiSuccessResponse(data=await svc.set_default_vault(pid, payload.get("name") or ""))
                if sub_path == "vault-pick":
                    return ApiSuccessResponse(data=await svc.set_vault_pick(pid, payload.get("name") or ""))
                if sub_path == "vault-global":
                    if payload.get("spec"):
                        await svc.prepare_vault(payload["spec"])
                    return ApiSuccessResponse(data=svc.set_global_vault(payload.get("spec")))
                # Answers VALUES, so only to a caller on this machine: `flow secrets run` asks the backend to read,
                # because the backend holds the manager's access (``credential_service.vault_read``). The rest: names.
                if sub_path == "vault-read":
                    from flow_sdk.server import page_state  # noqa: PLC0415

                    if not page_state.machine_only(request_info.request):
                        return ApiFailResponse(message="A page cannot read a secret's value.", status_code=403)
                    return ApiSuccessResponse(
                        data=await svc.vault_read(pid, list(payload.get("names") or []), payload.get("given"))
                    )
                if sub_path == "vault-link":
                    return ApiSuccessResponse(data=await svc.vault_link(pid, vault, payload.get("scope") or ""))
                if sub_path == "vault-access":
                    return ApiSuccessResponse(
                        data=await svc.vault_access(pid, vault, payload.get("scope") or "", payload.get("change") or "")
                    )
                spec = payload.get("spec") if sub_path == "vault-set" else None
                return ApiSuccessResponse(data=await svc.set_vault(pid, payload.get("name") or "", spec))
            if sub_path == "audit":
                from flow_sdk.builtin.credential_sweep import sweep_local  # noqa: PLC0415

                result = await sweep_local(
                    project_id=payload.get("project_id") or "",
                    names=payload.get("names") or [],
                    roots=payload.get("roots") or [],
                )
                return ApiSuccessResponse(data=result.model_dump(mode="json"))
            if sub_path == "delete":
                return ApiSuccessResponse(
                    data=(await delete_credential(payload.get("typeid") or "")).model_dump(mode="json")
                )
        return ApiFailResponse(message=f"Unknown {method} credentials/{sub_path}")
    except CredentialError as e:
        # A refusal is the caller's to fix — never a server error.
        return ApiFailResponse(
            message=str(e),
            data={"error_code": e.code} if e.code else None,
            status_code=409 if e.code == "exists" else 400,
        )
    except Exception as e:
        logger.error("credentials action error [%s %s]: %s", method, sub_path, e)
        return ApiFailResponse(message=str(e))


# ── secured transfer (``flow_sdk/secrets/sealed_transfer.py``) ──────────────
#
#   GET  /credentials/sealed/state?conversation_id=       → {incoming, sent} — the conversation's card, one hub read
#   GET  /credentials/sealed/{receivers|incoming|sent}?conversation_id=
#   GET  /credentials/sealed/device                       → this device's key id (expert view)
#   POST /credentials/sealed/seal     {typeid, conversation_id, recipients?}  (Flowpad's own UI only)
#   POST /credentials/sealed/send     {conversation_id, name, value, recipients?}  — a typed key (Flowpad's own UI only)
#   POST /credentials/sealed/fill     {conversation_id, message_id, project_id?, place?, replace?}  (Flowpad's own UI only)
#   POST /credentials/sealed/decline  {conversation_id, message_id}
#   POST /credentials/sealed/get      {conversation_id, transfer_id}  — "Get the secret" (Flowpad's own UI only)
#   POST /credentials/sealed/publish  {rotate?}           → publish / rotate / withdraw this device's key
#   POST /credentials/sealed/track    {typeid, conversation_id}  — the sender's record of a vault share (per-receiver status)

_SEALED_GET = {"state": "state", "receivers": "receivers", "incoming": "incoming", "sent": "sent_status"}
#: Sharing or filling in values is a person's click — never a worker, the CLI or a served app.
_FROM_THE_UI_ONLY = {"seal", "send", "fill", "get"}


async def _sealed(method: str, verb: str, request) -> ApiResponse:
    from flow_sdk.secrets import sealed_transfer as st  # noqa: PLC0415
    from flow_sdk.secrets.sealed import SealedError  # noqa: PLC0415
    from flow_sdk.server.middleware.cookie_gate_middleware import from_flowpad_ui  # noqa: PLC0415

    try:
        if method == "GET":
            if verb == "device":
                return ApiSuccessResponse(data=st.key_info())
            if verb in _SEALED_GET:
                fn = getattr(st, _SEALED_GET[verb])
                return ApiSuccessResponse(data=await fn(request.query_params.get("conversation_id") or ""))
            return ApiFailResponse(message=f"Unknown GET credentials/sealed/{verb}")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        body = body if isinstance(body, dict) else {}
        if verb in _FROM_THE_UI_ONLY and not from_flowpad_ui(request):
            return ApiFailResponse(message="sharing or filling in values takes a click in Flowpad",
                                   data={"error_code": "human_only"}, status_code=403)  # fmt: skip
        conv, msg = body.get("conversation_id") or "", body.get("message_id") or ""
        post = {
            "seal": lambda: st.seal_credential(
                body.get("typeid") or "", conv, [str(r) for r in body.get("recipients") or []]
            ),
            "send": lambda: st.seal_values(
                conv,
                str(body.get("name") or ""),
                str(body.get("value") or ""),
                [str(r) for r in body.get("recipients") or []],
            ),
            "fill": lambda: st.fill(
                conv,
                msg,
                project_id=body.get("project_id"),
                place=str(body.get("place") or ""),
                replace=bool(body.get("replace")),
            ),
            "decline": lambda: st.decline(conv, msg),
            "get": lambda: st.get_secret(conv, body.get("transfer_id") or ""),
            "track": lambda: st.track_vault_share(body.get("typeid") or "", conv),
        }
        if verb in post:
            return ApiSuccessResponse(data=await post[verb]())
        if verb == "publish":
            advert = await st.publish_device_key(rotate=bool(body.get("rotate")))
            return ApiSuccessResponse(data={**st.key_info(), **({"key_id": advert.key_id} if advert else {})})
        return ApiFailResponse(message=f"Unknown POST credentials/sealed/{verb}")
    except SealedError as e:
        return ApiFailResponse(message=str(e), data={"error_code": e.code}, status_code=400)
    except Exception as e:  # noqa: BLE001
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        if isinstance(e, HubError):
            return ApiFailResponse(message=str(e), data={"error_code": "hub"}, status_code=502)
        logger.error("credentials sealed error [%s %s]: %s", method, verb, type(e).__name__)
        return ApiFailResponse(message="secured transfer failed")
