"""Tests for RecordQuery extensions — field_predicates, scope."""

from __future__ import annotations

from unittest.mock import MagicMock

from flow_sdk.fs_store.record_query import RecordQuery
from flow_sdk.fs_store.scope import Scope


def _make_record(uid="r1", scope=None, data=None, status=None):
    rec = MagicMock()
    rec.id = uid
    rec.type = "test"
    rec.scope = scope
    rec.status = status
    rec.created_at = None
    rec.modified_at = None
    rec.parent_ref = None
    # Set any data fields directly as attributes on the mock
    if data:
        for k, v in data.items():
            setattr(rec, k, v)
    else:
        # Ensure getattr returns None for unknown field predicates
        rec.priority = None
    return rec


class TestFieldPredicates:
    def test_field_predicates_match(self):
        rec = _make_record(data={"priority": "high"})
        q = RecordQuery(field_predicates={"priority": "high"})
        assert q.matches(rec)

    def test_field_predicates_no_match(self):
        rec = _make_record(data={"priority": "low"})
        q = RecordQuery(field_predicates={"priority": "high"})
        assert not q.matches(rec)

    def test_field_predicates_data_none(self):
        rec = _make_record(data=None)
        q = RecordQuery(field_predicates={"priority": "high"})
        assert not q.matches(rec)


class TestScopeFilter:
    def test_scope_filter_enum(self):
        rec = _make_record(scope=Scope.PROJECT)
        q = RecordQuery(scope=Scope.PROJECT)
        assert q.matches(rec)

    def test_scope_filter_string_coercion(self):
        rec = _make_record(scope="project")
        q = RecordQuery(scope=Scope.PROJECT)
        assert q.matches(rec)

    def test_scope_filter_no_match(self):
        rec = _make_record(scope=Scope.USER)
        q = RecordQuery(scope=Scope.PROJECT)
        assert not q.matches(rec)

