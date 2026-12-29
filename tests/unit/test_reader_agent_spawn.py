"""`contact_match` only reads a sender's name and messages and answers a value, so its worker starts with
no shell or network tool, no stored credential and only the OS part of the backend's environment. The real
steps of a launch, with no worker process: the shipped agent makes its process row, the credential step
fills the spawn env, the Claude worker builds the command line and environment."""
import secrets
import uuid

import pytest

from flow_sdk.builtin.agent_registry import get_agent_local_deployment
from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext, apply_worker_secret_env
from flow_sdk.builtin.credential_service import save_credential
from tests.utils.harness_installed import declare_harness_bin

SHELL_AND_NETWORK = {"Bash", "WebFetch", "WebSearch"}


@pytest.fixture
async def spawn(monkeypatch, tmp_path, sod_env):
    """What the reader agent's worker would be started with: (argv, env, stored secret, backend-only value)."""
    stored, backend_only = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    var = f"PT_CANARY_{uuid.uuid4().hex[:8].upper()}"
    await save_credential(
        manifest={"name": f"pt_canary_{uuid.uuid4().hex[:6]}", "vars": {var: {"required": "OPTIONAL"}}, "setup": "x"},
        scope="user", values={var: stored},
    )
    declare_harness_bin(monkeypatch, tmp_path / "harness-bin")  # CI has no vendor CLI
    monkeypatch.setenv("PT_BACKEND_ONLY", backend_only)  # a value only the backend process was given

    deployment = await get_agent_local_deployment("contact_match")
    process = await deployment.create_process("who is this sender?", worker_type="claude", name="pt", workdir=str(tmp_path))
    config = process.cli_config or {}
    env: dict[str, str] = {}
    process.__dict__["_prepared_api_auth"] = None  # the model sign-in, resolved earlier in a real launch; not under test
    await apply_worker_secret_env(env, process)
    context = AgenticContext.from_cli_config(
        config, workdir=process.workdir, env_vars=env,
        disallowed_tools=config.get("disallowed_tools") or [], allowed_tools=config.get("allowed_tools") or [],
    )
    argv, spawn_env, _ = ClaudeCLIStreamWorker()._build_spawn(context, "who is this sender?")
    return [str(a) for a in argv], spawn_env, stored, backend_only


async def test_a_reader_agent_cannot_reach_a_shell_or_the_network(spawn):
    argv, _, _, _ = spawn
    bypass = "--dangerously-skip-permissions" in argv
    denied = set(argv[argv.index("--disallowedTools") + 1].split(",")) if "--disallowedTools" in argv else set()
    print(f"PT permission checks off={bypass} denied tools={sorted(denied)}")
    # A deny list, not the permission mode alone: the real CLI ran `echo` under dontAsk with only Read and Write allowed.
    assert not bypass and SHELL_AND_NETWORK <= denied, "a reader agent can reach a shell or the network"


async def test_a_reader_agent_is_given_no_stored_credential(spawn):
    _, env, stored, _ = spawn
    leaked = stored in env.values()  # a bool: a failing assert must never print the env
    print(f"PT stored credential in the worker env={leaked}")
    assert not leaked, "a stored user credential reached a reader agent that declares none"


async def test_a_reader_agent_does_not_inherit_the_backends_environment(spawn):
    _, env, _, backend_only = spawn
    inherited = backend_only in env.values()  # a bool: a failing assert must never print the env
    print(f"PT backend-only value in the worker env={inherited} env vars={len(env)}")
    assert not inherited, "a value given only to the backend reached a reader agent's worker"
