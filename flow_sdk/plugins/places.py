"""Where a release goes, and the files on the default branch that let each agent install it from GitHub."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flow_sdk.plugins.build import FOLDERS
from flow_sdk.plugins.parts import PluginHome
from flow_sdk.schema.data_spec.agent_plugin_spec import PlaceId, PluginTarget
from flow_sdk.utils.git import _sync, git_repo_full_name

#: The file each agent's ``marketplace add <owner>/<repo>`` reads.
CLAUDE_FILE = ".claude-plugin/marketplace.json"
CODEX_FILE = ".agents/plugins/marketplace.json"
COPILOT_FILE = ".github/plugin/marketplace.json"
INSTALL_FILES = {PluginTarget.CLAUDE: CLAUDE_FILE, PluginTarget.CODEX: CODEX_FILE, PluginTarget.COPILOT: COPILOT_FILE}

#: Where a person sends a plugin to each directory, and sees what became of it.
SUBMIT_CLAUDE = "https://claude.com/docs/plugins/submit"
MANAGE_CLAUDE = "https://claude.ai/directory/manage"
SUBMIT_CODEX = "https://developers.openai.com/plugins/deploy/submission"


def repo_of(root: Path) -> str:
    return git_repo_full_name(str(root))


def _read(path: Path) -> dict[str, Any] | None:
    """The file's document; ``{}`` when there is none, None when it cannot be read as one."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("plugins", []), list) else None


def unreadable_install_files(root: Path) -> list[str]:
    return [rel for rel in INSTALL_FILES.values() if _read(root / rel) is None]


def _entry(home: PluginHome, target: PluginTarget, repo: str, version: str) -> dict[str, Any]:
    manifest, folder = home.manifest, FOLDERS[target].rstrip("/")
    about = {"description": manifest.description} if manifest.description else {}
    if target is PluginTarget.COPILOT:
        source = {"source": "github", "repo": repo, "ref": home.branch, "path": folder}
        return {"name": manifest.name, **about, "version": version, "source": source}
    source = {"source": "git-subdir", "url": f"https://github.com/{repo}.git", "path": folder, "ref": home.branch}
    if target is PluginTarget.CLAUDE:
        return {"name": manifest.name, **about, "source": source}
    return {
        "name": manifest.name, "source": {**source, "path": f"./{folder}"},
        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}, "category": "Productivity",
    }


def install_files(home: PluginHome, version: str) -> dict[str, str]:
    """The install files as they should be: this plugin's entry in each, everything else in them kept."""
    repo = repo_of(home.root)
    owner = repo.split("/")[0]
    out: dict[str, str] = {}
    for target, rel in INSTALL_FILES.items():
        held = _read(home.root / rel)
        if held is None:
            continue
        others = [p for p in held.get("plugins", []) if p.get("name") != home.manifest.name]
        made_for = target in home.manifest.flowpad.made_for
        if not made_for and len(others) == len(held.get("plugins", [])):
            continue
        fresh: dict[str, Any] = {"name": owner.lower()}
        fresh |= {"interface": {"displayName": owner}} if target is PluginTarget.CODEX else {"owner": {"name": owner}}
        entries = [*others, _entry(home, target, repo, version)] if made_for else others
        out[rel] = json.dumps({**fresh, **held, "plugins": entries}, indent=2, ensure_ascii=False) + "\n"
    return out


def install_commands(repo: str, marketplace: str, name: str, made_for: list[PluginTarget]) -> dict[PluginTarget, list[str]]:
    """What a person types in each agent."""
    verbs = {PluginTarget.CLAUDE: ("claude", "install"), PluginTarget.CODEX: ("codex", "add"), PluginTarget.COPILOT: ("copilot", "install")}
    return {
        target: [f"{cli} plugin marketplace add {repo}", f"{cli} plugin {verb} {name}@{marketplace}"]
        for target, (cli, verb) in verbs.items() if target in made_for
    }


def installable_from(home: PluginHome, ref: str) -> bool:
    """Whether the install files at ``ref`` already send every agent to this plugin's release branch."""
    for target, rel in INSTALL_FILES.items():
        if target not in home.manifest.flowpad.made_for:
            continue
        try:
            entries = json.loads(_sync(str(home.root), "show", f"{ref}:{rel}"))["plugins"]
        except (ValueError, KeyError, TypeError):
            return False
        if not any(e.get("name") == home.manifest.name and (e.get("source") or {}).get("ref") == home.branch for e in entries):
            return False
    return True


def wanted_places(home: PluginHome) -> list[PlaceId]:
    """GitHub always, since the others install from it."""
    wanted = home.manifest.flowpad.places
    chosen = {PlaceId.FLOWPAD: wanted.flowpad, PlaceId.CLAUDE: wanted.claude, PlaceId.CODEX: wanted.codex}
    return [PlaceId.GITHUB, *(place for place, on in chosen.items() if on)]
