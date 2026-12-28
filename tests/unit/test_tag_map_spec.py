"""A tag map: the tags that cover a subject, as ``langit map`` proposes them."""
import pytest
from pydantic import ValidationError

from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.schema.data_spec._kinds import register_builtin_kinds
from flow_sdk.schema.data_spec.tag_map_spec import TagMapSpec


def test_the_kind_is_registered():
    register_builtin_kinds()
    assert SchemaRegistry.kind_for(TagMapSpec) == "tags.map"


@pytest.mark.parametrize(("tags", "says"), [
    ([{"name": "Debt Tests"}], "tag"),
    ([{"name": "--acme--.debt"}], "as its own project writes it"),
    ([{"name": "debt"}, {"name": "debt"}], "in the map twice"),
    ([{"name": "debt", "items": ["markdown-1", "markdown-1"]}], "the same thing twice"),
    ([{"name": "debt", "color": "red"}], "should match pattern"),
    ([{"name": "debt", "status": "stated"}], "status"),
])
def test_what_a_map_cannot_hold(tags, says):
    """The last one is the rule that matters: a map never says what a tag's status is, a person does."""
    with pytest.raises(ValidationError, match=says):
        TagMapSpec(subject="What is left", tags=tags)
