"""Only explicit headless requests should override the worker's native selection."""

import pytest

from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext


@pytest.mark.parametrize("env", [{}, {"ANTHROPIC_MODEL": "anthropic/claude-haiku-5.5"}])
def test_unspecified_model_leaves_the_choice_to_claude(env):
    context = AgenticContext.from_cli_config({}, env_vars=env)
    argv, emitted = ClaudeCLIStreamWorker._options_from_context(context).to_spawn_args()
    assert "--model" not in argv and "--effort" not in argv
    assert emitted.get("ANTHROPIC_MODEL") == env.get("ANTHROPIC_MODEL")


def test_explicit_model_and_effort_win_on_resume():
    context = AgenticContext.from_cli_config(
        {"model": "lg", "effort": "high"}, env_vars={"ANTHROPIC_MODEL": "x"}, resume_session_id="prior"
    )
    argv, _ = ClaudeCLIStreamWorker._options_from_context(context).to_spawn_args()
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--effort") + 1] == "high"
    assert argv[argv.index("--resume") + 1] == "prior"
