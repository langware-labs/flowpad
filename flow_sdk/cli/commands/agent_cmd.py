"""``flow agent deploy <agent>`` — deploy the agent's project with the agent as its main agent, through the running app.

    flow agent deploy researcher                     # production, on an e2b machine
    flow agent deploy researcher --environment staging
    flow agent deploy researcher --provider gcp_vm   # on a provider the hub offers
    flow agent deploy tutor --mode private           # each person gets a machine of their own
    flow agent providers                             # the providers the hub offers
    flow agent schedule researcher "<prompt>" --name brief --cron "0 4 * * *" --deliver-to me@example.com
    flow agent schedules researcher                  # list them
    flow agent unschedule researcher <schedule id>   # cancel one
    flow agent steer researcher <ticket id> "<text>" # an admin message into the agent's process for one ticket

The readiness gate runs in the app before it answers: a deploy whose placement's store (the hub) lacks a value, or
whose owner has not authorized a connection it needs, is refused with each missing item and its fix — exit 1,
nothing deployed; the refusal names the deployment, so ``flow credentials use-mine <deployment>`` copies this
computer's values into it. Once taken on, the machine starts after the answer and is reported on the agent's
``deploy`` activity. An agent already running on another machine is not deployed (exit with ``already_placed``,
naming the machine) unless ``--move`` says to move that deployment here; in a terminal it asks. By default the command blocks, printing each report on the agent as it arrives, until the
deploy ends: exit 0 when it completed, 1 when it failed. ``--no-blocking`` prints where the activity reports and
exits; so does ``--provider local``, which has no machine to wait for. Names only are ever printed.
"""

from __future__ import annotations

import json
import sys
from typing import NoReturn, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    backend_frames,
    current_process_id,
    discover_port,
    fail,
    get_graph_json,
    graph_url,
    ok,
    post_graph_json,
    run_async,
)
from flow_sdk.cli.env_loader import caller_env
from flow_sdk.flowpad_types.runtime_environment import DeployMachineSize
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode
from flow_sdk.worldview.models import DeployMode

agent_app = typer.Typer(
    name="agent", help="Deploy an agent to a machine of its own.", add_completion=False, no_args_is_help=True
)


def _refused(status: int, body: dict) -> NoReturn:
    data = body.get("data") or {}
    code = str(data.get("code") or "REFUSED")
    fail(
        int(ExitCode.NOT_YET) if code == "not_ready" else int(ExitCode.REFUSED),
        code,
        str(body.get("message") or f"HTTP {status}"),
        data,
    )


class _RunsElsewhere(Exception):
    """The app refused a deploy because the agent runs on another machine, and there is a person to ask."""


def _deploy_refused(status: int, body: dict) -> NoReturn:
    if (body.get("data") or {}).get("code") == "already_placed" and sys.stdin.isatty():
        raise _RunsElsewhere(str(body["data"].get("machine") or "another machine"))
    _refused(status, body)


def _agent_row(port: int, agent: str) -> dict:
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

    match = {"id": agent.removeprefix("agent-")} if is_valid_uuid(agent.removeprefix("agent-")) else {"name": agent}
    rows = get_graph_json(graph_url(port, "agent"), params={"filter": json.dumps(match)}, on_error=_refused)
    matches = [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []
    if len(matches) != 1:
        fail(int(ExitCode.NOT_FOUND), "NOT_FOUND", f"{len(matches)} agents named {agent!r}; pass its id")
    if not matches[0].get("project_id"):
        fail(int(ExitCode.REFUSED), "NO_PROJECT", f"agent {agent!r} is in no project; a deployment places a project")
    return matches[0]


def _values_from_env(specs: list[str]) -> dict[str, dict[str, str]]:
    values: dict[str, dict[str, str]] = {}
    given = caller_env()
    for spec in specs:
        credential, _, variable = spec.partition(".")
        if not credential or not variable:
            fail(int(ExitCode.REFUSED), "BAD_VALUE", f"--value {spec!r} is not CREDENTIAL.VARIABLE")
        if variable not in given:
            fail(int(ExitCode.REFUSED), "VALUE_NOT_IN_ENV", f"environment variable {variable} is not set")
        values.setdefault(credential, {})[variable] = given[variable]
    return values


@agent_app.command("deploy")
def deploy(
    agent: Annotated[str, typer.Argument(help="The agent's name or id.")],
    environment: Annotated[
        Optional[str],
        typer.Option(
            "--environment",
            help="The placement's environment (default: the deploy dialog's — staging on a staging hub, else production).",
        ),
    ] = None,
    provider: Annotated[
        str, typer.Option("--provider", help="The compute provider to deploy on; `flow agent providers` lists them.")
    ] = "e2b",
    blocking: Annotated[
        bool,
        typer.Option("--blocking/--no-blocking", help="Wait for the deploy to end, printing each step as it reports."),
    ] = True,
    identity: Annotated[
        str, typer.Option("--identity", help="Who the machine signs in as: deployment (default), agent, user or none.")
    ] = "deployment",
    move: Annotated[
        bool,
        typer.Option("--move", help="The agent runs on another machine: move that deployment, cleaning the old one."),
    ] = False,
    deployment: Annotated[
        Optional[str],
        typer.Option("--deployment", help="The deployment to update, by id, when the agent has several there."),
    ] = None,
    machine_size: Annotated[
        Optional[DeployMachineSize], typer.Option("--machine-size", help="The cloud machine's size for this deploy.")
    ] = None,
    mode: Annotated[
        Optional[DeployMode],
        typer.Option(
            "--mode",
            help="Who uses it: shared (one machine answers everyone) or private (each person gets their own). "
            "Left out: a new deployment is shared, one that exists keeps its mode.",
        ),
    ] = None,
    value: Annotated[
        Optional[list[str]],
        typer.Option(
            "--value",
            help="CREDENTIAL.VARIABLE: store the value of the environment variable VARIABLE on the deployment "
            "(repeatable). The value is never typed on the command line; use `flow secrets run`.",
        ),
    ] = None,
) -> None:
    """Deploy AGENT's project with AGENT as its main agent; refused (exit 1) until the placement has what it needs.
    Blocks until it ends unless --no-blocking."""
    port = discover_port(required=True)
    row = _agent_row(port, agent)
    agent_id, project_id = str(row["id"]), str(row["project_id"])
    url = graph_url(port, f"project/{project_id}/deploy")
    body = {"environment": environment, "provider": provider, "main_agent_id": f"agent-{agent_id}"}
    if identity:
        body["identity"] = identity
    if move:
        body["confirm_move"] = True
    if deployment:
        body["deployment_id"] = deployment
    if machine_size:
        body["machine_size"] = machine_size.value
    if mode:
        body["agent_mode"] = mode.value
    if value:
        body["values"] = _values_from_env(value)

    def send() -> None:
        if blocking and provider != "local":
            run_async(_deploy_and_follow(port, agent_id, project_id, url, body))
            return
        data = post_graph_json(url, body, on_error=_deploy_refused) or {}
        deployment = data.get("deployment") or {}
        ok(
            {
                "agent_id": agent_id,
                "project_id": project_id,
                "activity": data.get("activity"),
                "deployment_id": data.get("deployment_id") or deployment.get("id"),
            }
        )

    try:
        send()
    except _RunsElsewhere as elsewhere:
        typer.confirm(f"{row.get('name') or agent} already runs on {elsewhere}. Move it here?", abort=True, err=True)
        body["confirm_move"] = True
        send()


async def _deploy_and_follow(port: int, agent_id: str, project_id: str, url: str, body: dict) -> None:
    """Deploy, and print every report of the project's ``deploy`` activity until it ends. The socket watches the
    project BEFORE the deploy is sent: a step reported before the watch is a report this command never gets."""
    from uuid import uuid4  # noqa: PLC0415

    from flow_sdk.schema.data_spec.activity_spec import TERMINAL  # noqa: PLC0415

    connection_id = f"flow-cli-{uuid4().hex[:8]}"
    subject = f"project-{project_id}"

    async def start() -> None:
        post_graph_json(
            graph_url(port, f"project/{project_id}/watch"), {"connection_id": connection_id}, on_error=_refused
        )
        # The deploy publishes and plans before it answers, which can take minutes; its activity on this socket says
        # how it ends, so a slow answer is followed, not reported as an unreachable server.
        post_graph_json(url, body, on_error=_deploy_refused, answer_may_lag=True)

    async for frame in backend_frames(port, {"flow_data_msg"}, on_connected=start, connection_id=connection_id):
        data = frame.get("flow_data") or {}
        report = data.get("attributes") or {}
        if (
            frame.get("to_entity") != subject
            or data.get("element_type") != "progress_report"
            or report.get("path") != "deploy"
        ):
            continue
        state = report.get("state")
        ok(
            {
                "agent_id": agent_id,
                "state": state,
                "message": report.get("message"),
                "steps": {step["name"]: step["state"] for step in report.get("children") or []},
            }
        )
        if state in {s.value for s in TERMINAL}:
            if state != "completed":
                fail(int(ExitCode.NOT_YET), "DEPLOY_FAILED", report.get("message") or f"the deploy {state}")
            return
    fail(int(ExitCode.NOT_YET), "DEPLOY_NOT_FINISHED", "the connection to the app closed before the deploy ended")


@agent_app.command("steer")
def steer(
    agent: Annotated[str, typer.Argument(help="The agent's name or id (the one working the ticket).")],
    ticket_id: Annotated[str, typer.Argument(help="The help-desk ticket (or its team conversation) id.")],
    message: Annotated[str, typer.Argument(help="The admin message for the agent.")],
) -> None:
    """Steer AGENT's process for TICKET_ID with MESSAGE, through the hub: it checks you hold admin on the agent, writes
    the steer into the ticket's team conversation and delivers it. Answers the steer message's id and ``sending``;
    how delivery went (ran / busy / failed / capped) lands on that message, never the agent's words. Its reply to the
    customer follows the agent's reply mode."""
    if not message.strip():
        fail(int(ExitCode.REFUSED), "INVALID_ARG", "message is required")
    port = discover_port(required=True)
    row = _agent_row(port, agent)
    data = post_graph_json(
        graph_url(port, f"conversation/{ticket_id.removeprefix('conversation-')}/steer"),
        {"agent_id": str(row["id"]), "text": message},
        on_error=_refused,
        hub=True,
    )
    ok({"agent_id": str(row["id"]), "ticket_id": ticket_id, **(data or {})})


@agent_app.command("schedule")
def schedule(
    agent: Annotated[str, typer.Argument(help="The agent's name or id.")],
    prompt: Annotated[str, typer.Argument(help="What the agent is asked on every run.")],
    cron: Annotated[str, typer.Option("--cron", help='Cron expression, e.g. "0 4 * * *" for every day at 04:00.')],
    name: Annotated[str, typer.Option("--name", help="The schedule's name.")],
    deliver_to: Annotated[
        str,
        typer.Option(
            "--deliver-to",
            help="Who each run's result goes to, in a conversation of their own: their email. Left out by a deployed "
            "agent asked in a Flowpad conversation, the results go to that conversation.",
        ),
    ] = "",
    timezone: Annotated[str, typer.Option("--timezone", help="IANA timezone of the cron expression.")] = "",
) -> None:
    """Add a schedule to AGENT -- the same one "+ Schedule" on the agent's page adds. Answers the schedule and
    the `link` that opens it."""
    port = discover_port(required=True)
    row = _agent_row(port, agent)
    body = {"name": name, "every": "cron", "expr": cron, "prompt": prompt}
    if deliver_to:
        body["deliver_to"] = deliver_to
    if timezone:
        body["timezone"] = timezone
    if process_id := current_process_id():
        body["process_id"] = process_id
    data = post_graph_json(graph_url(port, f"agent/{row['id']}/add_schedule"), body, on_error=_refused)
    ok({"agent_id": str(row["id"]), "schedule": data, "link": f"/dock/automations?trigger={data['id']}"})


@agent_app.command("schedules")
def schedules(agent: Annotated[str, typer.Argument(help="The agent's name or id.")]) -> None:
    """List AGENT's schedules. On a deployed agent: the ones on its own placement."""
    port = discover_port(required=True)
    row = _agent_row(port, agent)
    data = get_graph_json(graph_url(port, f"agent/{row['id']}/schedules"), on_error=_refused)
    ok({"agent_id": str(row["id"]), "schedules": data})


@agent_app.command("unschedule")
def unschedule(
    agent: Annotated[str, typer.Argument(help="The agent's name or id.")],
    schedule_id: Annotated[str, typer.Argument(help="The schedule's id; `flow agent schedules` lists them.")],
) -> None:
    """Cancel one of AGENT's schedules: it is deleted and does not run again. A deployed agent may cancel only the
    schedules it made."""
    port = discover_port(required=True)
    row = _agent_row(port, agent)
    url = graph_url(port, f"agent/{row['id']}/remove_schedule")
    post_graph_json(url, {"trigger_id": schedule_id}, on_error=_refused)
    ok({"agent_id": str(row["id"]), "removed": schedule_id})


@agent_app.command("deployments")
def deployments(agent: Annotated[str, typer.Argument(help="The agent's name or id.")]) -> None:
    """List the deployments of AGENT's project and where each stands. Reads only; deploys nothing."""
    port = discover_port(required=True)
    project_id = str(_agent_row(port, agent)["project_id"])
    # By parent: a hub placement's ``project_id`` can name the project's clone on its machine.
    match = {"parent_type_id": f"project-{project_id}"}
    rows = get_graph_json(graph_url(port, "deployment"), params={"filter": json.dumps(match)}, on_error=_refused)
    ok(
        {
            "deployments": [
                {
                    "id": r.get("id"),
                    "name": r.get("name"),
                    "environment": r.get("environment"),
                    "status": r.get("status"),
                    "main_agent_id": r.get("main_agent_id"),
                    "mode": r.get("agent_mode"),
                }
                for r in (rows if isinstance(rows, list) else [])
                if isinstance(r, dict)
            ]
        }
    )


@agent_app.command("providers")
def providers() -> None:
    """List the compute providers the signed-in hub offers for deployments."""
    port = discover_port(required=True)
    names = get_graph_json(graph_url(port, "deployment/providers"), on_error=_refused)
    ok({"providers": names if isinstance(names, list) else []})
