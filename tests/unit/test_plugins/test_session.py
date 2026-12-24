"""A plugin in a session: each agent gets its own copy, in the form it can load for one session."""
from __future__ import annotations

import json

import pytest

from flow_sdk.plugins import session
from flow_sdk.plugins.build import build
from flow_sdk.plugins.parts import PluginHome, parts_of
from flow_sdk.schema.data_spec.agent_plugin_spec import PluginTarget
from tests.utils import support_kit


@pytest.fixture
def tree(tmp_path):
    home = PluginHome.at(support_kit.write_plugin(support_kit.write_project(tmp_path / "kit")))
    return build(home, parts_of(home), version="1.3.0")


@pytest.mark.parametrize("target", [PluginTarget.CLAUDE, PluginTarget.COPILOT])
def test_an_agent_that_loads_a_plugin_is_given_its_folder_and_asks_for_no_key(tree, tmp_path, target):
    loaded = session.place("support-kit", tree, target, tmp_path)
    assert loaded.plugin_dirs == (str(tmp_path / "support-kit"),) and not loaded.told
    server = json.loads((loaded.root / ".mcp.json").read_text())["mcpServers"]["helpdesk"]
    assert server["headers"] == {"Authorization": "Bearer ${HELPDESK_KEY}"}
    assert (loaded.root / "hooks/hooks.json").is_file()
    assert not [p for p in loaded.root.rglob("plugin.json") if "userConfig" in p.read_text()]


def test_codex_is_told_the_skills_and_given_the_server(tree, tmp_path):
    loaded = session.place("support-kit", tree, PluginTarget.CODEX, tmp_path)
    assert dict(loaded.config_overrides) == {
        "mcp_servers.helpdesk.url": support_kit.SERVER_URL,
        "mcp_servers.helpdesk.bearer_token_env_var": "HELPDESK_KEY",
    }
    said = session.layer((loaded,))
    assert "Use when a ticket comes in." in said and str(loaded.root / "skills/triage-ticket/SKILL.md") in said


def test_a_server_of_the_plugins_own_starts_in_the_plugins_folder_in_codex(tmp_path):
    """Codex fills in no variable: ``${PLUGIN_ROOT}/servers/…`` reached the server's command line as it is."""
    root = support_kit.write_project(tmp_path / "kit")
    (root / "tools").mkdir()
    (root / "tools/desk.py").write_text("print()")
    desk = {"command": "python3", "args": ["tools/desk.py"], "env": {"DESK_KEY": "${DESK_KEY}"}}
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"desk": desk}}))
    home = PluginHome.at(support_kit.write_plugin(root, parts=[{"kind": "mcp", "path": ".mcp.json", "name": "desk"}]))
    tree = build(home, parts_of(home), version="1.0.0")
    assert json.loads(tree["codex/.mcp.json"].data)["mcpServers"]["desk"] == {
        "command": "python3", "args": ["servers/desk/desk.py"], "cwd": ".", "env_vars": ["DESK_KEY"],
    }
    loaded = session.place("kit", tree, PluginTarget.CODEX, tmp_path)
    assert dict(loaded.config_overrides)["mcp_servers.desk.cwd"] == str(loaded.root)
    assert (loaded.root / "servers/desk/desk.py").is_file()


def test_opencode_is_given_a_folder_of_skills(tree, tmp_path):
    loaded = session.place("support-kit", tree, PluginTarget.OPENCODE, tmp_path)
    assert loaded.skill_roots == (str(loaded.root),) and not loaded.plugin_dirs
    assert {p.name for p in (loaded.root / "skills").iterdir()} == {"triage-ticket", "draft-reply", "triage"}


def test_the_next_launch_has_the_files_as_they_are_then(tree, tmp_path):
    loaded = session.place("support-kit", tree, PluginTarget.CLAUDE, tmp_path)
    kept, gone = loaded.root / ".mcp.json", loaded.root / "skills/draft-reply/SKILL.md"
    before = kept.stat().st_mtime_ns
    session.place("support-kit", {p: f for p, f in tree.items() if "draft-reply" not in p}, PluginTarget.CLAUDE, tmp_path)
    assert not gone.exists() and kept.stat().st_mtime_ns == before
