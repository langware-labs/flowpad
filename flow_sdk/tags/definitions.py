"""What the database says about tags: whose ontology each project is, what is defined, and which names are in use.

Reads only, and no entity class: every layer above (the carriers, the message tags, ``Tag`` itself) stands on it.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.tags.grammar import normalize_tag, split_namespace, to_tag
from flow_sdk.tags.ontology import OWN, TagOntology

#: Every project's ontology by its id; ``None`` is the person's own.
Ontologies = Mapping[Optional[str], TagOntology]

#: ``home_of`` for a row ``e`` of ``entities``.
HOME = ("CASE e.type WHEN 'flow_message' THEN NULL WHEN 'project' THEN e.id"
        " ELSE json_extract(e.data, '$.project_id') END")

_USES = f"""
SELECT home, name, count(*) FROM (
  SELECT e.id AS id, {HOME} AS home, j.value AS name FROM entities e, json_each(e.data, '$.tags') j
    WHERE json_array_length(e.data, '$.tags') > 0 AND e.type != 'tag'
  UNION
  SELECT e.id, {HOME}, json_extract(j.value, '$.tag') FROM entities e, json_each(e.data, '$.statement_doc.blocks') j
    WHERE e.type = 'markdown'
) GROUP BY home, name
"""


def tag_id(name: str) -> str:
    """The id of the definition of ``name`` (a full name): the name is the identity."""
    return mint_uuid(f"tag:{normalize_tag(name)}", namespace=uuid.NAMESPACE_DNS)


def home_of(item: Any) -> Optional[str]:
    """The project whose ontology a bare name on ``item`` is in; ``None`` is the person's own. A message is in no
    project, and the tags of a project itself are its own."""
    kind = item.get_type()
    if kind == "flow_message":
        return None
    return str(item.id) if kind == "project" else getattr(item, "project_id", None)


async def rows_of(query: str, **params: Any) -> list[tuple]:
    from sqlalchemy import text  # noqa: PLC0415

    from flow_sdk.db import session  # noqa: PLC0415

    async with session(write=False) as s:
        return list((await s.execute(text(query), params)).all())


async def ontologies() -> Ontologies:
    from flow_sdk.assets.project_manifest import ManifestError, read_manifest  # noqa: PLC0415

    found: dict[Optional[str], TagOntology] = {None: OWN}
    for project_id, mount in await rows_of(
        "SELECT id, json_extract(data, '$.fs_storage_mount_path') FROM entities WHERE type = 'project'"
        " AND NOT COALESCE(json_extract(data, '$.system'), 0)"
    ):
        try:
            manifest = read_manifest(Path(mount)) if mount else None
        except ManifestError:
            manifest = None
        found[project_id] = TagOntology(manifest.ns if manifest else "", project_id, mount or "")
    return found


class Definitions:
    """Every ``Tag`` row's data, by full name."""

    def __init__(self, rows: dict[str, dict[str, Any]]):
        self.rows = rows

    def _follow(self, full: str) -> Optional[dict[str, Any]]:
        """The row of ``full``, or of the name it was renamed to."""
        seen: set[str] = set()
        row = self.rows.get(full)
        while row and row.get("alias_of") and full not in seen:
            seen.add(full)
            full = row["alias_of"]
            row = self.rows.get(full)
        return row if row and not row.get("alias_of") else None

    def own(self, full: str) -> Optional[dict[str, Any]]:
        """The live definition of exactly ``full``."""
        row = self.rows.get(full)
        return row if row and not row.get("deprecated") else None

    def of(self, full: str) -> Optional[dict[str, Any]]:
        """What defines ``full``: its own definition, else the one with no namespace that projects shared before
        each had its own."""
        if full in self.rows:
            row = self._follow(full)
            return row if row and not row.get("deprecated") else None
        return self.rows.get(bare(full))

    def everywhere(self, world: Ontologies) -> dict[str, dict[str, Any]]:
        """The live definitions by the name a view of all projects at once shows: a project's own is there under its
        bare name, as its things carry it, unless that name has a definition with no namespace."""
        here = {at.ns for at in world.values()}
        live = {full: row for full, row in self.rows.items() if not row.get("deprecated")}
        folded = {bare(full): row for full, row in live.items() if split_namespace(full)[0] in here}
        return folded | {full: row for full, row in live.items() if split_namespace(full)[0] not in here - {""}}

    def canonical(self, name: str, at: TagOntology = OWN) -> str:
        """``name``, or what it was renamed to: a thing tagged with an old name gets the new one."""
        row = self._follow(at.full(name))
        return at.written(row["name"]) if row and row["name"] != at.full(name) else name


async def definitions() -> Definitions:
    rows = {}
    for row_id, raw in await rows_of("SELECT id, data FROM entities WHERE type = 'tag'"):
        data = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        if data.get("name"):
            rows[data["name"]] = {**data, "id": row_id}
    return Definitions(rows)


async def current_name(name: str, item: Any) -> str:
    """``name`` as it is called now, on ``item``: what it was renamed to, else itself."""
    known = await definitions()
    if not any(row.get("alias_of") for row in known.rows.values()):
        return name
    return known.canonical(name, (await ontologies()).get(home_of(item), OWN))


async def uses(world: Ontologies) -> dict[Optional[str], Counter]:
    """How many things carry each tag, by project: the name as written there."""
    found: dict[Optional[str], Counter] = {}
    for home, name, count in await rows_of(_USES):
        tag = to_tag(name)
        if tag and home in world:  # a system project's own things are Flowpad's
            found.setdefault(home, Counter())[tag] += count
    return found


def in_ontology(found: dict[Optional[str], Counter], at: TagOntology, world: Ontologies) -> Counter:
    """The tags that are ``at``'s, by full name, wherever they are written, with how many things carry each."""
    total: Counter = Counter()
    for project_id, names in found.items():
        for name, count in names.items():
            if at.owns(full := world[project_id].full(name)):
                total[full] += count
    return total


def bare(full: str) -> str:
    return split_namespace(full)[1]
