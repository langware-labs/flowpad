"""The sample project of the plugin tests: a support team's skills, server, subagent, command and hook, and the
agent, docs and tests that never leave it. The same project the approved screens draw."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

#: A made-up key in a real key's shape, put together here so no scanner finds one in this file.
KEY = "sk-" + "ant-" + "a1b2c3d4" * 4
SERVER_URL = "https://mcp.northwind.example/mcp"
ID = "6f1f7a52-3c0e-4b57-9d3a-2a4f7f1d9c11"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill_id(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def write_skill(root: Path, name: str, about: str, body: str = "Do it.") -> None:
    _write(root / f".claude/skills/{name}/SKILL.md", f"---\nid: {skill_id(name)}\nname: {name}\ndescription: {about}\n---\n\n{body}\n")


def write_server(root: Path, authorization: str) -> None:
    server = {"type": "http", "url": SERVER_URL, "headers": {"Authorization": authorization}}
    _write(root / ".mcp.json", json.dumps({"mcpServers": {"helpdesk": server}}, indent=2) + "\n")


def write_project(root: Path, *, key: str = "${HELPDESK_KEY}") -> Path:
    """The project without its plugin."""
    write_skill(root, "triage-ticket", "Use when a ticket comes in.", "Call mcp__helpdesk__read_ticket.")
    write_skill(root, "draft-reply", "Use to answer a customer.")
    write_server(root, f"Bearer {key}")
    _write(root / ".claude/agents/reply-reviewer.md", "---\nname: reply-reviewer\ndescription: Reviews a reply.\n---\n\nReview it.\n")
    _write(root / ".claude/commands/triage.md", "---\ndescription: Triage a ticket\n---\n\nTriage $ARGUMENTS\n")
    _write(root / ".claude/hooks/mask-secrets.py", "print()\n")
    hook = {"type": "command", "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/mask-secrets.py'}
    entry = {"matcher": "mcp__helpdesk__send_reply", "hooks": [hook]}
    _write(root / ".claude/settings.json", json.dumps({"hooks": {"PreToolUse": [entry]}}, indent=2) + "\n")
    _write(root / "agentic-assets/agent/kit-maintainer/agent.json", json.dumps({"type": "agent", "name": "kit-maintainer"}) + "\n")
    _write(root / "docs/notes.md", "# Notes\n")
    _write(root / "tests/test_kit.py", "")
    _write(root / ".env.local", f"HELPDESK_KEY={KEY}\n")
    _write(root / ".gitignore", ".env*\n")
    _write(root / "README.md", "# support-kit\n\nThe skills our support team works with.\n")
    _write(root / "LICENSE", "MIT\n")
    return root


def part_refs() -> list[dict]:
    return [
        {"kind": "skill", "path": ".claude/skills/triage-ticket"},
        {"kind": "skill", "path": ".claude/skills/draft-reply"},
        {"kind": "mcp", "path": ".mcp.json", "name": "helpdesk"},
        {"kind": "subagent", "path": ".claude/agents/reply-reviewer.md"},
        {"kind": "command", "path": ".claude/commands/triage.md"},
        {"kind": "hook", "path": ".claude/settings.json", "name": "mask-secrets"},
    ]


def write_plugin(root: Path, **block) -> Path:
    """``plugin.json`` with the project's parts; ``block`` adds to Flowpad's own part of it."""
    path = root / "plugin.json"
    manifest = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": "support-kit",
        "description": "Triage tickets, draft replies and report the week, from any coding agent.",
        "license": "MIT",
        "extensions": {"com.example": {"keep": 1}, "ai.flowpad": {"id": ID, "parts": part_refs(), **block}},
    }
    _write(path, json.dumps(manifest, indent=2) + "\n")
    return path
