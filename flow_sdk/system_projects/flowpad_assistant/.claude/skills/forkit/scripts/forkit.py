"""forkit: write a list of issues as rows and make the one page that works them in forks.

Usage: "$FLOWPAD_PYTHON" -I forkit.py <issues.json>

issues.json: {"root": "<agentic_process id>", "title": "...", "slug"?: "...", "at_prompt"?: "...",
              "issues": [{"id": "60", "title": "...", "desc"?: "...", "prompt"?: "..."}]}

- Every fork starts from the root's answer to its LAST prompt ``at_prompt`` (default "List the issues to handle"):
  the transcript up to there is copied into a snapshot session, and the forks fork that (Claude roots).

- Rows are ``forkit.issue`` (a kind Flowpad ships), in the ``issues`` dataset of the forkit project at ``$FORKIT_HOME``
  (default ``<workspace root>/forkit``); key ``<slug>--<issue id>``.
- Re-running a slug keeps each issue's status and fork; issues no longer listed are removed.
- The page is ``<home>/forkit-<slug>.html`` (the skill's ``forkit.html`` with the run filled in); prints ``{ok, page}``.
Forks are NOT made here: the page makes one when the person approves the issue's first message.
"""

import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
DM_CTL = SKILL.parent / "data-management" / "scripts" / "dm_ctl.py"
KIND = "forkit.issue"
LIST_PROMPT = "List the issues to handle"


def out(**data) -> None:
    print(json.dumps({"ok": True, **data}))


def fail(message: str) -> None:
    print(json.dumps({"ok": False, "error": message}))
    sys.exit(1)


def flow(*args: str) -> dict:
    done = subprocess.run(["flow", *args], capture_output=True, text=True)
    text = done.stdout
    try:
        return json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
    except ValueError:
        return {"ok": False, "error": (done.stderr or done.stdout).strip()[-400:]}


def dm(*args: str) -> dict:
    done = subprocess.run([sys.executable, str(DM_CTL), *args], capture_output=True, text=True)
    try:
        return json.loads(done.stdout)
    except ValueError:
        return {"ok": False, "error": (done.stderr or done.stdout).strip()[-400:]}


def project_for(root: Path) -> str:
    from flow_sdk import local_client as lc  # noqa: PLC0415

    for project in lc.graph_get("project", {"match": {"fs_storage_mount_path": str(root)}}) or []:
        if Path(str(project.get("fs_storage_mount_path") or "")).resolve() == root:
            return str(project["id"])
    created = lc.graph_post("project", {"type": "project", "name": "forkit", "fs_storage_mount_path": str(root)})
    return str(created["id"])


def ensure_project(home: Path) -> None:
    """The forkit project and its ``issues`` dataset (rows of the shipped ``forkit.issue``), indexed."""
    home.mkdir(parents=True, exist_ok=True)
    project_for(home)
    ds = home / "agentic-assets" / "dataset" / "issues" / "dataset.json"
    if not ds.exists():
        ds.parent.mkdir(parents=True, exist_ok=True)
        ds.write_text(json.dumps({"metadata": {"title": "forkit issues", "description": "One row per issue of a forkit run.",
                                               "data_layout": "io_folder", "spec": {"rows": [{"input": KIND}]}},
                                  "data": {}}, indent=2) + "\n")
    indexed = flow("record", "index", str(ds.parent), "--types", "dataset")
    if not indexed.get("ok"):
        fail(f"indexing the issues dataset failed: {indexed.get('error') or indexed}")


def _prompt(line: str) -> str | None:
    """The text a person typed, when ``line`` is a real prompt -- the analyzer's own rule (no tool results, meta,
    sidechain, task notifications or interrupt markers)."""
    from flow_sdk.transcript_analyzer.entries import UserMessageEntry  # noqa: PLC0415
    from flow_sdk.transcript_analyzer.parsers.claude import ClaudeParser  # noqa: PLC0415

    try:
        raw = json.loads(line)
    except ValueError:
        return None
    entry = next((e for e in ClaudeParser().feed(raw, 0) if isinstance(e, UserMessageEntry)), None)
    return entry.text if entry is not None and not entry.is_meta and not entry.is_sidechain else None


def snapshot(transcript: Path, at_prompt: str) -> str:
    """Copy ``transcript`` up to the end of its answer to the LAST ``at_prompt`` into a new session; its id.
    One streaming pass: only user rows are parsed, and the copy is the file's first ``end`` bytes."""
    want, asked, end, offset = at_prompt.strip().lower(), None, None, 0
    with transcript.open("rb") as f:
        for raw in f:
            if b'"user"' in raw:  # a cheap gate before json: only a user row can be a prompt
                text = _prompt(raw.decode("utf-8", "replace"))
                if text is not None:
                    if want in text.lower():
                        asked, end = offset, None
                    elif asked is not None and end is None:
                        end = offset
            offset += len(raw)
    if asked is None:
        fail(f'the root has not answered "{at_prompt}" yet: ask it that first, then run forkit')
    session = str(uuid.uuid4())
    left = offset if end is None else end
    with transcript.open("rb") as src, (transcript.parent / f"{session}.jsonl").open("wb") as dst:
        while left > 0 and (chunk := src.read(min(left, 1 << 20))):
            dst.write(chunk)
            left -= len(chunk)
    return session


def main() -> None:
    if len(sys.argv) != 2:
        fail("usage: forkit.py <issues.json>")
    spec = json.loads(Path(sys.argv[1]).read_text())
    root, issues = spec.get("root"), spec.get("issues") or []
    if not root or not issues:
        fail("issues.json needs `root` (an agentic_process id) and a non-empty `issues` list")
    ids = [str(i.get("id") or "") for i in issues]
    if "" in ids or len(set(ids)) != len(ids) or any(not i.get("title") for i in issues):
        fail("every issue needs a unique `id` and a `title`")
    title = spec.get("title") or "forkit"
    slug = spec.get("slug") or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "forkit"

    from flow_sdk import local_client as lc  # noqa: PLC0415
    proc = lc.graph_get(f"agentic_process/{root}")
    if not proc or not proc.get("session_id"):
        fail(f"root {root} is not an agentic process with a session to fork")
    if proc.get("hub_route"):
        fail(f"root {root} runs on another machine (hub_route); open forkit on the machine that runs it")

    if str(proc.get("worker_type") or "").startswith("claude"):
        from flow_sdk.fs_store.indexer.functions.claude_sessions import find_claude_session_path  # noqa: PLC0415
        transcript = find_claude_session_path(proc["session_id"], proc.get("workdir"))
        if transcript is None:
            fail(f"no transcript found for root {root}")
        # The snapshot as a session of its own (hidden, closed): the forks fork IT through the ordinary fork action.
        made = lc.graph_post("agentic_process", {
            "type": "agentic_process", "name": f"forkit snapshot · {title}",
            "session_id": snapshot(transcript, spec.get("at_prompt") or LIST_PROMPT),
            "workdir": proc.get("workdir"), "worker_type": proc.get("worker_type"), "project_id": proc.get("project_id"),
            "cli_config": proc.get("cli_config"), "pty_mode": proc.get("pty_mode", True), "visible": False,
            "status": "closed"})
        root = (made or {}).get("id") or fail("could not register the snapshot session")

    # NOT under ~/.flow: that is Flowpad's own state, never a project, so a restart would drop the forkit kind.
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    home = Path(os.environ.get("FORKIT_HOME") or get_instance_settings().workspace_root / "forkit").resolve()
    ensure_project(home)
    dataset = home / "agentic-assets" / "dataset" / "issues"

    have = {r["key"]: r for r in (dm("ds-rows", str(dataset), "--match", json.dumps({"input.run": slug})).get("rows") or [])}
    rows, expected = [], {}
    for n, issue in enumerate(issues):
        key = f"{slug}--{re.sub(r'[^a-z0-9_-]+', '-', str(issue['id']).lower())}"
        old = (have.get(key) or {}).get("input") or {}
        rows.append({"key": key, "input": {
            "run": slug, "id": str(issue["id"]), "title": issue["title"], "desc": issue.get("desc") or None,
            "prompt": (issue.get("prompt") or "").strip() or None, "root": root, "order": n,
            "status": old.get("status") or "open", "process_id": old.get("process_id") or None}})
        if key in have:
            expected[key] = have[key]["version"]
    put = dm("ds-put-many", str(dataset), json.dumps(rows), *(["--expected", json.dumps(expected)] if expected else []))
    if not put.get("ok"):
        fail(f"writing the issues failed: {put.get('error') or put}")
    gone = [k for k in have if k not in {r["key"] for r in rows}]
    if gone:
        dm("ds-delete", str(dataset), *gone)

    found = dm("ds-find", "--", KIND).get("datasets") or []
    mine = next((d for d in found if Path(str(d.get("asset_ref") or "")).resolve() == dataset), None)
    config = {"run": slug, "title": title, "root": root, "kind": KIND, "dataset": (mine or (found or [{}])[0]).get("id")}
    page = home / (f"{slug}.html" if slug.startswith("forkit") else f"forkit-{slug}.html")
    page.write_text((SKILL / "forkit.html").read_text().replace("/*FORKIT_CONFIG*/{}", json.dumps(config)))
    out(slug=slug, issues=len(issues), page=str(page), root=root)


if __name__ == "__main__":
    main()
