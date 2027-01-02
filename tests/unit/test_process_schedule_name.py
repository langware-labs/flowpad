"""``flow process schedule --name``: what the Automations list calls the callback."""

from __future__ import annotations

import uuid

import pytest
from typer.testing import CliRunner

from flow_sdk.cli.commands import process_cmd
from flow_sdk.cli.flow_cli import app

PROMPT = "Check whether the deploy finished.\nIf it failed, say which step broke and what its log says."


@pytest.mark.parametrize(
    ("options", "name"),
    [
        (["--name", " Deploy  check "], "Deploy check"),
        ([], "Check whether the deploy finished. If it failed, say which st"[:60]),
        (["--name", " "], "Check whether the deploy finished. If it failed, say which st"[:60]),
    ],
)
def test_a_callback_is_called_its_name_or_the_start_of_its_prompt(monkeypatch, options, name):
    posted = {}
    monkeypatch.setattr(process_cmd, "_discover_port", lambda: 8123)
    monkeypatch.setattr(process_cmd, "_get_graph_json", lambda *a, **k: [])
    monkeypatch.setattr(process_cmd, "_post_graph_json", lambda url, body, **k: posted.update(body) or {"id": "t-1"})

    result = CliRunner().invoke(
        app, ["process", "schedule", PROMPT, "--in", "2h", "-p", str(uuid.uuid4()), *options]
    )

    assert result.exit_code == 0, result.output
    assert posted["name"] == name
    assert posted["actions"][0]["prompt"] == PROMPT
