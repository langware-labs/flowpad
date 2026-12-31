"""One-time sweeps over the data sources of this instance, run at boot (``server/app.py``): split a retired list
config, and remove rows that have no file. Split out of ``data_source.py``."""
from __future__ import annotations

import logging

from flow_sdk.builtin.data_source import DataSource
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.schema.types import EntityType

logger = logging.getLogger(__name__)


async def migrate_list_configs() -> int:
    """Split every source whose config still lists N containers into one source per entry. One time:
    a source reads one stream now. The original goes, with what it ingested; each new source re-reads
    its window. A driver names its retired list key (``Config.retired_list``); a config that cannot
    split stays, and its missing single field parks it with ``config.<field> is required``.
    Returns how many sources were split."""
    from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

    # Walking DRIVERS loads every shipped driver: an instance without sources skips it. ``rows_read``
    # counts a row that could not be read, so one such row does not hide the others.
    one_row = QueryFilter(limit=1)
    await DataSource.get_all(one_row)
    if not one_row.rows_read:
        return 0
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415
    from flow_sdk.schema.data_spec.data_source_spec import DataSourceSpec  # noqa: PLC0415

    split = 0
    retiring = [
        driver for _, driver in DRIVERS.items() if driver.config_cls is not None and driver.config_cls.retired_list
    ]
    rows = [(driver, row) for driver in retiring for row in await DataSource.get_all({"provider": driver.provider})]
    for driver, row in rows:
        parts = driver.config_cls.split(row.config or {})
        if not parts:
            continue
        if len(parts) == 1:  # one entry: the same source, under the single key
            row.config = parts[0][1]
            await row.save()
            split += 1
            continue
        authored = {
            name: getattr(row, name)
            for name in DataSourceSpec.model_fields
            if name not in ("name", "provider", "config") and getattr(row, name, None) is not None
        }
        try:
            for label, config in parts:
                await driver.create_source(
                    config,
                    name=f"{row.name} {label}".strip(),
                    project_id=row.project_id,
                    scope=row.scope,
                    account_key=row.account_key,
                    **authored,
                ).save()
        except Exception:  # noqa: BLE001 — the fallback is the park, never a failed boot
            logger.warning("could not split data source %s", row.id, exc_info=True)
            continue
        await row.delete()
        split += 1
    return split


async def prune_fileless_data_sources() -> int:
    """Remove every configured source that has no ``data_source.json``, with what it ingested.

    A data source is an asset: the file is the truth and the row is its index. Rows written before
    sources were files have no file to be re-indexed from, so they go — through the cascade, so no
    record, cursor or projected message is left pointing at a source that is gone. Also takes rows a
    development build wrote under ``data_driver``, the type string the definition now owns.
    Idempotent: after the first run every row has a file and this reads a handful of rows.
    """
    from flow_sdk.db import get_db_driver  # noqa: PLC0415
    from flow_sdk.fs_store.orphan_removal import remove_orphan_row  # noqa: PLC0415

    no_file = ExpressionNode(op=QueryOp.IS_NULL, operands=["asset_ref"])
    removed = 0
    for type_name in (EntityType.DATA_SOURCE.value, "data_driver"):
        for record in await get_db_driver().get_all(QueryFilter(type=type_name, match=no_file)):
            if type_name != EntityType.DATA_SOURCE.value:  # a data_source row's cascade is its type's orphan hook
                await DataSource.delete_children_of(str(record.id))
            removed += bool(await remove_orphan_row(str(record.id), type_name))
    return removed
