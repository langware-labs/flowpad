"""Recursive filesystem walks outside the sanctioned walkers are listed here or fail.

The shared skip policy (``flow_sdk/fs_store/gitignore.py``) only protects trees
walked through ``gitignore_walk`` or ``AssetFolder``. A new ``rglob``/``os.walk``
over a user directory silently reintroduces the node_modules scan this fence
exists for. Sites that walk something other than a user project tree (a
sessions dir under ~/.codex, a temp extraction dir, a mount already pruned by
the caller) are allowed with the reason recorded beside them.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PACKAGE = REPO / "flow_sdk"
PATTERN = re.compile(r"os\.walk\(|\.rglob\(|\.walk\(\)")

#: file → why a raw recursive walk is acceptable there.
ALLOWED: dict[str, str] = {
    "flow_sdk/cards/tree.py": (
        "lists the .md files under one docs folder to report the ones the root index does not reach; "
        "reads nothing, skips dot-folders"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/docit/scripts/fetch_item.py": (
        "a skill script: hashes and copies the one original it is fetching into notes/; not product code"
    ),
    "flow_sdk/sources/email.py": "`Message.walk()` walks one email's MIME parts, not the filesystem",
    "flow_sdk/assets/projection.py": "checks ONE pushed asset folder for symlinks that leave the checkout; reads no file",
    "flow_sdk/plugins/session.py": "ONE plugin's copy that Flowpad wrote for a session, to drop what the plugin no longer has",
    "flow_sdk/plugins/listing.py": "reads ONE release's files that Flowpad wrote into its own instance folder",
    "flow_sdk/core/webapp/stamps.py": (
        "walks ONE app's folder for its newest mtime, pruning generated dirs, dot dirs and the app's "
        "own build output on every level, and gives up past WALK_LIMIT files"
    ),
    "flow_sdk/core/compute/project_versions.py": "lists ONE project's .git folder to keep it in a version; its files come from git",
    "flow_sdk/datasets/stores.py": "walks ONE dataset's rows/ folder (its store folder or working copy), never a project tree",
    "flow_sdk/assets/hub_repo_sync.py": (
        "pull-back mirrors ONE asset folder from its hub checkout: every file of the checkout in, and the "
        "target's own files out, skipping what ignored_under keeps (the person's git-ignored files)"
    ),
    "flow_sdk/schema/data_spec/layout.py": "row_version walks ONE example folder (a dataset row's own files)",
    "flow_sdk/core/compute_op/python.py": "hashes ONE Python compute op's own folder (its .py files) to key its module",
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/mockify/scripts/mock_project.py": (
        "lists only the one mock folder it just copied into the repo, to report what Save wrote"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/data-management/scripts/dm_ctl.py": (
        "walks only the schema / dataset folders it just copied into a $TMPDIR probe (no .flow), "
        "to read their namespaces and re-namespace their JSON"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/chartit/templates/c4/check_c4.py": (
        "walks only the project's agentic-assets/data_schema folder, whose kinds nest, to list them"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/flowmap/scripts/map_check.py": (
        "hashes only the one skill folder it maps, pruning node_modules, .git and hidden dirs on every level"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/flowmap/scripts/trace.py": (
        "walks a transcript's spawn tree in memory (entry.walk()), never the filesystem"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/attack-surface-map/scripts/inventory.py": (
        "lists the repo's own *.py through git ls-files; rglob is only the fallback for a folder with no git"
    ),
    "flow_sdk/system_projects/flowpad_assistant/.claude/skills/cred-scan/scripts/cred_scan.py": (
        "prunes dependency/build/cache dirs and nested repos on every level; must read the "
        "gitignored .env files (keys only), so gitignore_walk cannot serve it"
    ),
    "flow_sdk/server/fsop_filters.py": "prunes with the denylist, bounded discovery",
    "flow_sdk/assets/scanning.py": "declared-mount walks; nodes arrive pre-pruned from gitignore_walk",
    "flow_sdk/assets/transfer.py": "walks one extracted asset bundle",
    "flow_sdk/assets/types/dataset.py": "walks one asset's examples dir",
    "flow_sdk/assets/types/deck_template.py": "walks one asset's inner dir",
    "flow_sdk/builtin/flow_message_bundle.py": "walks a temp bundle extraction",
    "flow_sdk/app/actions/message_attachment_action.py": "walks one attachment entry dir",
    "flow_sdk/builtin/message_attachment.py": "walks one attachment's staged dir",
    "flow_sdk/actions/fs/fs_actions.py": "copies one asset root",
    "flow_sdk/server/routes/artifacts.py": "lists one artifact dir",
    "flow_sdk/server/routes/bootstrap.py": "bundled docs under the package",
    "flow_sdk/graph_workflow_manager/manager.py": "one workflow run's output dir",
    "flow_sdk/fs_store/operations/record_retention.py": "one record's execution/output dir, for its newest mtime",
    "flow_sdk/llm_index/indexer.py": "sidecars under the index's own baseline dir",
    "flow_sdk/transcript_analyzer/synthesizers/agent_trace.py": "one trace output dir",
    "flow_sdk/transcript_analyzer/transcript.py": "entry-tree walk, not a filesystem",
    "flow_sdk/schema/data_spec/activity_spec.py": "spec node walk, not a filesystem",
    "flow_sdk/activity/activity.py": "spec node walk, not a filesystem",
    "flow_sdk/sources/_paths.py": "one source root, symlinks never followed; a watched folder prunes hidden and dependency dirs as it walks",
    "flow_sdk/builtin/faas/compute_node.py": "TODO: walks a node root; review pruning",
    "flow_sdk/fs_store/indexer/functions/claude_hook.py": "hooks.json under a claude cache dir",
    "flow_sdk/fs_store/indexer/functions/claude_projects.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/fs_store/indexer/functions/codex_projects.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/fs_store/indexer/functions/codex_sessions.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/fs_store/operations/project_cleanup.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/builtin/worker_history.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/builtin/faas/project_list.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/builtin/agentic_process/cli_drivers/codex/driver.py": "rollout jsonl under ~/.codex/sessions",
    "flow_sdk/builtin/agentic_process/cli_drivers/codex/session_history.py": "rollout jsonl under ~/.codex/sessions",
}


def _sites() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        # Test code under the package (an asset folder's own tests/) walks tmp_path fixtures, never a user tree.
        if "/migrations/" in rel or "/tests/" in rel:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if PATTERN.search(line) and "gitignore_walk" not in line and not line.lstrip().startswith("#"):
                found.setdefault(rel, []).append(number)
    return found


def test_recursive_walks_are_sanctioned_or_listed() -> None:
    sites = _sites()
    unlisted = {rel: lines for rel, lines in sites.items() if rel not in ALLOWED}
    assert not unlisted, (
        "Raw recursive filesystem walk outside the sanctioned walkers. Use gitignore_walk "
        "or AssetFolder, or add the file to ALLOWED with the reason it is safe:\n"
        + "\n".join(f"  {rel}:{','.join(map(str, lines))}" for rel, lines in sorted(unlisted.items()))
    )
    stale = sorted(set(ALLOWED) - set(sites))
    assert not stale, f"ALLOWED entries no longer walk anything, remove them: {stale}"
