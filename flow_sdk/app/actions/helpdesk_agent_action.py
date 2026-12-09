"""A help desk's optional agents, set up from the desk's own page (the domain is ``builtin/desk_agents``).

POST /api/v1/graph/helpdesk-agents  {desk_project_id}           — the desk's agents on this machine, by side
POST /api/v1/graph/helpdesk-agent   {HelpdeskAgent fields}       — set one up: the hub asked first, then its project,
                                                                   the agent and its source, the hub told which agent
                                                                   it is, and last where it runs. Asking again after a
                                                                   failure picks up where it stopped.
"""

from __future__ import annotations

from flow_sdk.actions.action_registry import action
from flow_sdk.builtin.desk_agents import NAMES, DeskAgentExists, DeskEmailNotSet, desk_agents, set_up_desk_agent
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgent


async def _body() -> dict:
    request_info = get_current_request_info()
    return (await request_info.get_post_data() or {}) if request_info else {}


@action.post(action_name="helpdesk-agents", types=None)
async def helpdesk_agents() -> ApiResponse:
    desk = str((await _body()).get("desk_project_id") or "").strip()
    if not desk:
        return ApiFailResponse(message="desk_project_id is required", status_code=400)
    return ApiSuccessResponse(data=[a.model_dump(mode="json") for a in await desk_agents(desk)])


@action.post(action_name="helpdesk-agent", types=None)
async def helpdesk_agent() -> ApiResponse:
    body = await _body()
    try:
        spec = HelpdeskAgent.model_validate({k: v for k, v in body.items() if k != "desk_name"})
    except ValueError as e:
        return ApiFailResponse(message=str(e), status_code=400)
    request_info = get_current_request_info()
    someone = request_info.someone_typeid if request_info else None
    try:
        made = await set_up_desk_agent(spec, str(body.get("desk_name") or ""), someone)
    except (DeskAgentExists, DeskEmailNotSet) as e:
        return ApiFailResponse(message=str(e), status_code=409)
    except (LookupError, ValueError) as e:
        return ApiFailResponse(message=str(e), status_code=400)
    except HubError as e:
        return e.fail_response(f"The {NAMES[spec.side]} could not be set up")
    except Exception as e:  # noqa: BLE001 — a refused deploy (not ready, already running, unpublishable)
        return ApiFailResponse(
            message=f"The {NAMES[spec.side]} was made, but it could not be started: {e}. Set it up again to retry.",
            status_code=409,
        )
    return ApiSuccessResponse(data=made.model_dump(mode="json"))
