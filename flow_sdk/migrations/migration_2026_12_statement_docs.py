"""Boot lift: a doc indexed before ``statement_doc`` existed learns which ``statements`` blocks it holds.

The field is derived from a doc's text when it is indexed, and an unchanged file is never indexed again, so a
doc that already holds statements would stay shown as a plain document until someone edits it. The text is read
from the search index (no file is opened, none is written). Every doc looked at gets the field, empty or not,
so a later boot finds nothing to do.
Approved by the user (2026-12-23).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

#: ``statements`` is matched as a word first (the index), then as text: only docs that may hold a block are parsed.
_CANDIDATES = """
SELECT e.id, json_extract(e.data, '$.asset_ref'), f.content
FROM entities_fts f JOIN entities e ON e.id = f.entity_id
WHERE entities_fts MATCH 'content : statements' AND e.type = 'markdown'
  AND json_extract(e.data, '$.statement_doc') IS NULL AND instr(f.content, 'statements') > 0
"""


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"statement docs: {'would mark' if self.dry_run else 'marked'} {len(self.moved)} doc(s)"]
        if self.failed:
            out.append("statement docs: NOT marked: " + ", ".join(self.failed))
        return out


async def lift(*, dry_run: bool = True, db_path: str | None = None) -> Report:
    from flow_sdk.assets.types.markdown import statement_doc_of  # noqa: PLC0415
    from flow_sdk.db.drivers.sqlite.connection import open_sqlite  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    report = Report(dry_run=dry_run)
    conn = open_sqlite(db_path or str(get_instance_settings().db_path))
    try:
        found = [(rid, statement_doc_of(text or "", Path(ref or ""))) for rid, ref, text in conn.execute(_CANDIDATES)]
        report.moved = [rid[:8] for rid, value in found if value["blocks"]]
        if found and not dry_run:
            conn.executemany(
                "UPDATE entities SET data = json_set(data, '$.statement_doc', json(?)) WHERE id = ?",
                [(json.dumps(value), rid) for rid, value in found],
            )
            conn.commit()
    except Exception as e:  # noqa: BLE001 — boot goes on; the docs stay shown as documents until they change
        report.failed.append(str(e))
    finally:
        conn.close()
    return report
