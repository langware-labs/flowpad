"""The `tag` entity's statement actions and `flow tag put|drop` are the same write.

Each case runs on two identical projects, one through the command line and one through the action: the
doc ends up the same byte for byte, and the same problems and removed exceptions are reported."""

import json
from pathlib import Path
from typing import NamedTuple, Optional

import pytest
from typer.testing import CliRunner

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag
from flow_sdk.cli.commands.tag_cmd import tag_app

HELD = {"text": "A test machine may have two ids.", "why": "It is thrown away."}

DOC = f"""---
id: {mint_uuid()}
title: Machines
tags:
- parity.base
- parity.user
- --parity--.rules
---
# Machines

Prose nobody touches.

```statements
tag: parity.base
statements:
  - text: A machine has one id.
    exceptions:
      - text: {HELD["text"]}
        why: {HELD["why"]}
```

```statements
tag: parity.user
depends_on:
  - parity.base
statements:
  - text: Remote control starts the worker.
```

```statements
tag: --parity--.rules
statements:
  - text: A test names its rules.
```
"""


class Outcome(NamedTuple):
    ok: bool
    problems: list[str]
    removed: list[str]
    doc: bytes


class Case(NamedTuple):
    name: str
    tag: str
    #: None drops the block.
    block: Optional[dict]
    ok: bool
    kind: str = "statements"


CASES = [
    Case("replace", "parity.base", {"statements": [{"text": "One id.", "basis": "stated", "exceptions": [HELD]}]}, True),
    Case("replace and lose an exception", "parity.base", {"statements": [{"text": "One id."}]}, True),
    Case("replace with requirements", "parity.user", {"depends_on": ["parity.base"], "statements": [{"text": "x"}],
                                                      "requirements": [{"text": "y"}]}, True),
    Case("another namespace", "--parity--.rules", {"depends_on": ["parity.base"], "statements": [{"text": "New."}]}, True),
    Case("unknown field", "parity.base", {"statements": [{"text": "x"}], "extra": 1}, False),
    Case("several problems", "parity.base", {"statements": [{"id": "S1", "text": "x"}, {"text": " "}]}, False),
    Case("no statements", "parity.base", {"statements": []}, False),
    Case("unknown dependency", "parity.base", {"depends_on": ["nobody.has.this"], "statements": [{"text": "x"}]}, False),
    Case("dependency cycle", "parity.base", {"depends_on": ["parity.user"], "statements": [{"text": "x"}]}, False),
    Case("another kind", "parity.base", {"statements": [{"text": "x"}]}, False, kind="test_debug"),
    Case("drop", "parity.user", None, True),
    Case("drop in another namespace", "--parity--.rules", None, True),
    Case("drop what is depended on", "parity.base", None, False),
]


def _project_folder(root: Path) -> Path:
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "machines.md").write_text(DOC, encoding="utf-8", newline="\n")
    return root


def _through_the_command(root: Path, case: Case) -> Outcome:
    doc = root / "docs" / "machines.md"
    args = ["drop" if case.block is None else "put", "--doc", str(doc), "--tag", case.tag, "--root", str(root / "docs")]
    if case.block is not None:
        args += ["--kind", case.kind, "--json", json.dumps(case.block)]
    result = CliRunner().invoke(tag_app, args)
    lines = result.output.splitlines()
    verdict = next(i for i, line in enumerate(lines) if line.startswith(("OK: ", "REFUSED: ")))
    problems = [line.replace(str(doc.resolve()), "<doc>") for line in lines[:verdict]]
    removed = [line.removeprefix("REMOVED an exception of ") for line in lines[verdict + 1:]]
    return Outcome(result.exit_code == 0, problems, removed, doc.read_bytes())


async def _through_the_action(root: Path, case: Case) -> Outcome:
    doc = root / "docs" / "machines.md"
    project = await Project(id=mint_uuid(), name=f"parity-{mint_uuid()}", fs_storage_mount_path=str(root)).save()
    try:
        tag = Tag(name=case.tag)
        revision = (await tag.statements_action(project_id=project.id)).data.revision
        if case.block is None:
            answer = await tag.drop_statements_action(project_id=project.id, expected_revision=revision)
        else:
            answer = await tag.put_statements_action(
                project_id=project.id, block=case.block, kind=case.kind, expected_revision=revision
            )
    finally:
        await project.delete()
    ok = answer.status == "SUCCESS"
    problems = [] if ok else [
        f"{p.path}:{p.line}: {p.message}".replace(str(doc.resolve()), "<doc>") for p in answer.data["problems"]
    ]
    removed = [
        f'"{r.statement}": {json.dumps(r.exception.model_dump(exclude_defaults=True), ensure_ascii=False)}'
        for r in (answer.data.removed_exceptions if ok else [])
    ]
    return Outcome(ok, problems, removed, doc.read_bytes())


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
async def test_the_action_writes_and_refuses_as_the_command_does(tmp_path, case):
    command = _through_the_command(_project_folder(tmp_path / "command"), case)
    action = await _through_the_action(_project_folder(tmp_path / "action"), case)

    assert command.ok == case.ok, command.problems
    assert action == command
    assert (command.doc == DOC.encode()) == (not case.ok)
