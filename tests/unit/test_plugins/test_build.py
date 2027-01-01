"""What each agent gets from one project, and what never leaves it."""
import json

import pytest

from flow_sdk.plugins.build import build, keyless_targets, parts_in
from flow_sdk.plugins.parts import Part, PluginHome, candidates, parts_of
from flow_sdk.plugins.rules import cell
from flow_sdk.schema.data_spec.agent_plugin_spec import Carry, PartKind, PluginTarget
from tests.utils import support_kit


@pytest.fixture
def root(tmp_path):
    support_kit.write_project(tmp_path)
    support_kit.write_plugin(tmp_path)
    return tmp_path


def _tree(root, **kw):
    home = PluginHome.at(root / "plugin.json")
    return build(home, parts_of(home), version="1.4.0", **kw)


def _json(tree, path):
    return json.loads(tree[path].data)


def test_the_release_holds_exactly_these_files(root):
    skills = ["draft-reply", "triage-ticket"]
    shared = ["LICENSE", "README.md"]
    assert sorted(_tree(root)) == sorted([
        "plugin.json", *shared, *(f"skills/{s}/SKILL.md" for s in [*skills, "triage"]),
        *(f"claude/{p}" for p in [*shared, ".claude-plugin/plugin.json", ".mcp.json", "agents/reply-reviewer.md",
                                  "commands/triage.md", "hooks/hooks.json", "scripts/mask-secrets.py", *(f"skills/{s}/SKILL.md" for s in skills)]),
        *(f"codex/{p}" for p in [*shared, ".codex-plugin/plugin.json", ".mcp.json", *(f"skills/{s}/SKILL.md" for s in [*skills, "triage"])]),
        *(f"copilot/{p}" for p in [*shared, "plugin.json", ".mcp.json", "agents/reply-reviewer.agent.md", "commands/triage.md",
                                   "hooks/hooks.json", "scripts/mask-secrets.py", *(f"skills/{s}/SKILL.md" for s in skills)]),
    ])


def test_nothing_private_is_in_the_release(root):
    for name in (".env", ".env.local", "__pycache__/a.pyc", ".flow/x.json"):
        path = root / ".claude/skills/draft-reply" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("private-file")
    everything = b"\n".join(p.encode() + b"\n" + f.data for p, f in _tree(root).items())
    for private in (support_kit.ID, support_kit.skill_id("draft-reply"), support_kit.KEY, "private-file", "kit-maintainer", "ai.flowpad", "CLAUDE_PROJECT_DIR", str(root)):
        assert private.encode() not in everything, private
    assert _json(_tree(root), "plugin.json")["extensions"] == {"com.example": {"keep": 1}}


def test_each_agent_is_given_the_key_in_its_own_words(root):
    tree = _tree(root)
    claude = _json(tree, "claude/.mcp.json")["mcpServers"]["helpdesk"]
    assert claude["headers"] == {"Authorization": "Bearer ${user_config.HELPDESK_KEY}"}
    assert _json(tree, "claude/.claude-plugin/plugin.json")["userConfig"]["HELPDESK_KEY"]["sensitive"] is True
    assert _json(tree, "codex/.mcp.json")["mcpServers"]["helpdesk"] == {
        "type": "http", "url": support_kit.SERVER_URL, "bearer_token_env_var": "HELPDESK_KEY",
    }
    assert _json(tree, "copilot/.mcp.json")["mcpServers"]["helpdesk"]["headers"] == {"Authorization": "Bearer ${HELPDESK_KEY}"}


def test_a_hook_and_a_skill_name_the_servers_tool_as_each_agent_does(root):
    tree = _tree(root)
    names = {"claude": "mcp__plugin_support-kit_helpdesk__", "copilot": "helpdesk-"}
    for folder, prefix in names.items():
        (entry,) = _json(tree, f"{folder}/hooks/hooks.json")["hooks"]["PreToolUse"]
        assert entry["matcher"] == f"{prefix}send_reply"
        assert entry["hooks"][0]["command"] == 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mask-secrets.py"'
        assert f"{prefix}read_ticket" in tree[f"{folder}/skills/triage-ticket/SKILL.md"].data.decode()


def test_an_agent_the_plugin_is_not_made_for_gets_no_folder(root):
    support_kit.write_plugin(root, madeFor=["claude"])
    assert {p.split("/")[0] for p in _tree(root)} == {"LICENSE", "README.md", "claude", "plugin.json"}


@pytest.mark.parametrize(("body", "keyless"), [
    ({"url": "https://a.example"}, set()),
    ({"url": "https://a.example", "headers": {"X-Key": "${A}"}}, {"others"}),
    ({"url": "https://a.example", "headers": {"X-Key": "Token ${A}"}}, {"others", "codex"}),
    ({"command": "npx", "args": ["x"], "env": {"A": "${A}"}}, {"others"}),
    ({"command": "npx", "args": ["x"], "env": {"A": "${B}"}}, {"others", "codex"}),
])
def test_a_server_is_left_out_where_its_key_cannot_reach_it(body, keyless, tmp_path):
    part = Part(PartKind.MCP, "a", tmp_path / ".mcp.json", body)
    assert {t.value for t in keyless_targets(part)} == keyless
    assert (cell(PartKind.MCP, PluginTarget.OTHERS, keyless=keyless_targets(part)).carry is Carry.LEFT_OUT) == ("others" in keyless)


def test_a_change_shows_on_its_own_part_only(root):
    before = parts_in(_tree(root))
    support_kit.write_skill(root, "draft-reply", "Use to answer a customer.", "Answer in their language.")
    (root / ".claude/hooks/mask-secrets.py").write_text("print(1)\n")
    after = parts_in(_tree(root))
    assert {k for k in before if before[k] != after[k]} == {(PartKind.SKILL, "draft-reply"), (PartKind.HOOK, "mask-secrets")}


def test_a_plugin_made_elsewhere_is_read_from_the_standard_folders(tmp_path):
    support_kit.write_project(tmp_path)
    home = PluginHome.at(support_kit.write_plugin(tmp_path))
    released = tmp_path / "elsewhere"
    for path, file in build(home, parts_of(home), version="1.0.0").items():
        (released / path).parent.mkdir(parents=True, exist_ok=True)
        (released / path).write_bytes(file.data)
    other = PluginHome.at(released / "plugin.json")
    assert other.manifest.flowpad.parts is None
    assert [(p.kind.value, p.name) for p in parts_of(other)] == [("skill", "draft-reply"), ("skill", "triage"), ("skill", "triage-ticket")]


def test_the_dialog_offers_what_the_project_has(root):
    offered = [(c.kind, c.name, c.fits) for c in candidates(root)]
    assert offered == [
        ("skill", "draft-reply", True), ("skill", "triage-ticket", True), ("mcp", "helpdesk", True),
        ("subagent", "reply-reviewer", True), ("command", "triage", True), ("hook", "mask-secrets", True), ("agent", "kit-maintainer", False),
    ]
