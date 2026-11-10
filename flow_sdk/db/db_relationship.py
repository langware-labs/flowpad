from typing import ClassVar, List, TypeVar

from pydantic import ConfigDict

from flow_sdk.db.drivers.db_base_record import DBBaseRelationship
from flow_sdk.db.drivers.db_driver import DBDriver, LazyDBDriver
from flow_sdk.db.drivers.query import QueryFilter

DBRelationshipType = TypeVar("DBRelationshipType", bound="DBRelationship")


class DBRelationship(DBBaseRelationship):
    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True)
    _db: ClassVar[DBDriver] = LazyDBDriver()

    @classmethod
    async def get_by_id(cls, eid: str):
        return await cls._db.get_by_id(eid, cls.get_type())

    @classmethod
    async def get_all_relationships(
        cls: type[DBRelationshipType], relationships_filter: QueryFilter | None = None
    ) -> List[DBRelationshipType]:
        if not relationships_filter:
            relationships_filter = QueryFilter(type=cls.get_type())
        return await cls._db.get_all_relationships(relationships_filter)

    async def save(self: DBRelationshipType) -> DBRelationshipType:
        return await self._db.save_relationship(self)

    async def update(self: DBRelationshipType) -> DBRelationshipType:
        return await self._db.update_relationship(self)
