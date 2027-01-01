"""What stops a release, what one place refuses, and what is only worth knowing."""
import json

import pytest

from flow_sdk.plugins.build import build
from flow_sdk.plugins.checks import look
from flow_sdk.plugins.parts import PluginHome, parts_of
from tests.utils import support_kit


@pytest.fixture
def root(tmp_path):
    support_kit.write_project(tmp_path)
    support_kit.write_plugin(tmp_path, places={"flowpad": True, "claude": True, "codex": True})
    return tmp_path


def _bad(root, monkeypatch=None):
    home = PluginHome.at(root / "plugin.json")
    parts = parts_of(home)
    found = look(home, parts, build(home, parts, version="1.0.0"))
    return {c.code: (c.level.value, c.facts) for c in found if c.level != "passed"}


def test_the_sample_projects_checks(root):
    support_kit.write_server(root, f"Bearer {support_kit.KEY}")
    assert _bad(root) == {
        "key_in_file": ("blocks", {"server": "helpdesk", "name": "HELPDESK_KEY", "file": ".mcp.json"}),
        "not_on_github": ("blocks", {}),
        "readme_short": ("place_refuses", {"words": "9", "asked": "40"}),
        "hook_not_everywhere": ("note", {"hook": "mask-secrets", "agents": "codex,opencode,others", "event": "PreToolUse", "tool": "send_reply"}),
    }


def test_only_a_place_that_is_on_can_refuse(root):
    support_kit.write_plugin(root)
    assert "readme_short" not in _bad(root)


@pytest.mark.parametrize(("server", "name"), [
    ({"url": "https://a.example", "headers": {"X-Api-Key": "longenough"}}, "HELP_DESK_KEY"),
    ({"command": "npx", "env": {"DESK_TOKEN": "longenough"}}, "DESK_TOKEN"),
    ({"command": "npx", "args": ["--key=" + support_kit.KEY]}, "HELP_DESK_KEY"),
    ({"url": "https://a.example", "headers": {"X-Api-Key": "${A}", "X-Team": "northwind"}}, None),
    ({"command": "npx", "env": {"REGION": "eu-west-1-long", "DESK_TOKEN": "${DESK_TOKEN}"}}, None),
])
def test_a_key_is_told_from_a_setting(root, server, name):
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"help-desk": server}}))
    support_kit.write_plugin(root, parts=[{"kind": "mcp", "path": ".mcp.json", "name": "help-desk"}])
    found = _bad(root).get("key_in_file")
    assert (found[1]["name"] if found else None) == name


def test_a_key_in_a_skill_and_a_path_of_the_makers_machine_stop_the_release(root):
    support_kit.write_skill(root, "draft-reply", "", f"Send {support_kit.KEY}.")
    settings = root / ".claude/settings.json"
    settings.write_text(settings.read_text().replace("mask-secrets.py", "gone/mask-secrets.py"))
    bad = _bad(root)
    assert bad["key_in_text"][1]["file"] == "skills/draft-reply/SKILL.md"
    assert bad["path_leaves"][1]["part"] == "mask-secrets"
    assert bad["skill_header"][1] == {"skill": "draft-reply", "missing": "description"}
    assert support_kit.KEY not in str(bad)
