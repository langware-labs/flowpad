from datetime import datetime

import pytest
from fastapi import HTTPException
from pydantic import BaseModel

from flow_sdk.builtin.user import User
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.core.entity.entity_model import Entity
from tests.pytest_plugin import async_context
from tests.unit.entity.test_models import TEntity, TRelationship

# TODO fix execution context


def test_typeid():
    typeid0 = TypeId(type="tentity", id="ns-1")
    typeid1 = TypeId(f"tentity{TypeId.TYPEID_DELIMITER}ns-1")
    assert typeid0 == typeid1

    class TestTypeId(BaseModel):
        test_entity_typeid: TypeId

    entity = TestTypeId(test_entity_typeid=typeid0)
    assert entity.test_entity_typeid == typeid0

    entity = TestTypeId.model_validate({"test_entity_typeid": f"tentity{TypeId.TYPEID_DELIMITER}ns-1"})
    assert entity.test_entity_typeid == typeid0


def test_entity_datetime_conversion():
    entity = Entity.model_validate({"created_date": "2021-01-01T00:00:00Z"})
    assert isinstance(entity.created_date, datetime)
    setattr(entity, "created_date", "2021-01-01T00:00:00Z")
    assert isinstance(entity.created_date, datetime)


async def test_duplicated_id():
    # First, create an entity to fetch later
    existing_data = {
        "test_data": "42",
    }
    existing_entity = TEntity.model_validate(existing_data)
    await existing_entity.create()
    with pytest.raises(HTTPException):
        await existing_entity.create()


async def test_get_all_relationships():
    user = User(name="relationship-query-owner")
    await user.save(notify=False)

    # First, create an entity to fetch later
    existing_data_1 = {
        "test_data": "42",
    }
    existing_entity_1 = TEntity.model_validate(existing_data_1)
    await existing_entity_1.save(owner=user)

    existing_data_2 = {
        "test_data": "42",
    }
    existing_entity_2 = TEntity.model_validate(existing_data_2)
    await existing_entity_2.save(owner=user)

    # Create a relationship between the two entities
    relationship_data = {
        "test_data": "42",
    }
    relationship = TRelationship.model_validate(relationship_data)
    await existing_entity_1.save_relationship(existing_entity_2, relationship)

    # Fetch all relationships
    relationships = await TRelationship.get_all_relationships()
    assert 1 == len(relationships)


@async_context
async def test_update():
    # First, create an entity to fetch later
    existing_data = {
        "test_data": "42",
    }
    existing_entity = TEntity.model_validate(existing_data)
    await existing_entity.save()
    fetched = await TEntity.get_by_id(existing_entity.id)
    assert fetched
    assert fetched.test_data == "42"
    fetched.test_data = "43"
    await fetched.update()
    updated = await TEntity.get_by_id(existing_entity.id)
    assert updated
    assert updated.test_data == "43"


async def test_save_relationship():
    entity1 = await TEntity(test_data="42").save()
    entity2 = await TEntity(test_data="43").save()
    relationship = TRelationship(test_data="42", from_typeid=entity1.typeid, to_typeid=entity2.typeid)
    await relationship.save()
    assert await entity1.get_outgoing_relationships()
    assert await entity2.get_incoming_relationships()


if __name__ == "__main__":
    pytest.main()
