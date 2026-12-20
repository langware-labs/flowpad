"""A trigger is an asset: one spec, indexed off disk, armed on arrival.

The document declares; the ROW counts. Keeping those apart is the whole design,
and the test that matters most here is the last one — re-indexing a spent
`fire_once` trigger must not re-arm it. The seed path got that guarantee from
`_UPSERT_SKIP_KEYS`; the index path has no equivalent, so it is proved here.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flow_sdk.assets.types.trigger import extract_trigger, read_trigger, row_fields, trigger_document_problem
from flow_sdk.schema.data_spec.trigger_spec import TriggerActionSpec, TriggerSpec
from flow_sdk.schema.data_spec.trigger_types import TriggerType

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def _write(tmp_path: Path, doc: dict, name: str = "on-app-ready") -> Path:
    folder = tmp_path / "agentic-assets" / "trigger" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "trigger.json").write_text(json.dumps(doc), encoding="utf-8")
    return folder


TAG_DOC = {
    "name": "On app ready",
    "fire_once": True,
    "tag": {"on": "app.ready"},
    "actions": [{"run_wizard": ""}],
}


@pytest.mark.asyncio
async def test_seed_trigger_does_not_create_an_incomplete_asset(tmp_path):
    from flow_sdk.assets.folder import AssetFolder
    from flow_sdk.builtin.trigger import Trigger

    trigger = Trigger(name="Service trigger", trigger_type=TriggerType.SCHEDULE, expr="* * * * *")
    await trigger._prepare_for_storage(scope_root=tmp_path)
    assert trigger.asset_ref == ""
    assert AssetFolder(path=tmp_path).assets() == []
    assert list(tmp_path.iterdir()) == []


def test_document_trigger_is_file_backed(tmp_path):
    from flow_sdk.builtin.trigger import Trigger

    trigger = Trigger(name="Document trigger", asset_ref=str(_write(tmp_path, TAG_DOC)))
    assert trigger.is_file_backed()


# ── the spec ────────────────────────────────────────────────────────────────

def test_exactly_one_kind_and_exactly_one_verb():
    """Four disjoint variants as a type tag plus thirty optionals is what the
    entity does; a spec says which block is present."""
    ok = TriggerSpec.model_validate(TAG_DOC)
    assert ok.kind == "tag"
    assert ok.actions[0].verb == "run_wizard"

    for bad in ({"name": "x"}, {"name": "x", "tag": {"on": "a"}, "hook": {"events": []}}):
        with pytest.raises(ValueError, match="exactly one of"):
            TriggerSpec.model_validate(bad)
    for bad_action in ({}, {"run_wizard": "w", "callback": "c"}):
        with pytest.raises(ValueError, match="exactly one of"):
            TriggerActionSpec.model_validate(bad_action)


def test_a_document_can_never_carry_runtime_state():
    """A counter committed to a document lands on a fresh machine already spent,
    and `fire_once` suppresses the very first run — silently, and only on other
    people's machines. `extra="forbid"` is what makes that unwriteable."""
    for runtime in ("counter", "last_run", "last_triggered", "next_run"):
        with pytest.raises(ValueError):
            TriggerSpec.model_validate({**TAG_DOC, runtime: 1})


def test_an_empty_run_wizard_means_my_parent(tmp_path):
    """The case an author can actually write: a trigger nested in a wizard, by
    someone who does not have the wizard's uuid yet."""
    spec = read_trigger(_write(tmp_path, TAG_DOC))
    implied = row_fields(spec, parent_type_id="wizard-abc")["actions"][0]
    assert implied["target_type_id"] == "wizard-abc"

    named = row_fields(TriggerSpec.model_validate(
        {**TAG_DOC, "actions": [{"run_wizard": "wizard-xyz"}]}
    ), parent_type_id="wizard-abc")["actions"][0]
    # An explicit target wins: a standalone trigger launches something elsewhere.
    assert named["target_type_id"] == "wizard-xyz"


# ── the flattening ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("doc,expected_type,check", [
    ({"tag": {"on": "app.ready"}}, TriggerType.TAG, ("tag_pattern", "app.ready")),
    ({"schedule": {"every": "cron", "expr": "0 9 * * *"}}, TriggerType.SCHEDULE, ("expr", "0 9 * * *")),
    ({"watch": {"path": "/tmp/x"}}, TriggerType.FSOP, ("watch_path", "/tmp/x")),
    ({"hook": {"events": ["PostToolUse"]}}, TriggerType.HOOK, ("hook_events", ["PostToolUse"])),
])
def test_each_kind_flattens_onto_the_row(doc, expected_type, check):
    """The document is nested because that is honest; the row is flat because
    that is what every existing reader expects. This is the translation."""
    fields = row_fields(TriggerSpec.model_validate({"name": "t", **doc}))
    assert fields["trigger_type"] == expected_type
    key, value = check
    assert fields[key] == value


def test_firing_policy_is_general_not_tag_only():
    """`fire_once` and the storm cap are labelled "(TAG only)" on the entity
    because that is where they were implemented — nothing about them is about
    the bus. A watch on a noisy path wants a cap more than a tag does."""
    fields = row_fields(TriggerSpec.model_validate({
        "name": "t", "fire_once": True, "max_fires_per_minute": 5,
        "watch": {"path": "/tmp/x"},
    }))
    assert fields["trigger_type"] == TriggerType.FSOP
    assert fields["fire_once"] is True
    assert fields["max_fires_per_minute"] == 5


# ── the reader ──────────────────────────────────────────────────────────────

def test_a_broken_document_still_emits_a_row_and_says_why(tmp_path):
    """The row is the only way to open the thing and fix it — so the reader
    swallows, but it does not stay silent."""
    folder = tmp_path / "agentic-assets" / "trigger" / "broken"
    folder.mkdir(parents=True)
    (folder / "trigger.json").write_text('{"name": "no kind here"}', encoding="utf-8")

    assert read_trigger(folder) is None
    assert "exactly one of" in trigger_document_problem(folder)

    from flow_sdk.fs_store.fs_ref import FSRef
    records = extract_trigger(FSRef(folder), "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
    assert len(records) == 1
    assert records[0].name == "broken"


def test_a_script_trigger_is_a_tag_row_that_only_its_own_process_fires(tmp_path):
    """The file says `script`; the row is a tag subscription whose target is the row itself, so
    the process can fire its own rule and no other."""
    from flow_sdk.fs_store.fs_ref import FSRef
    from flow_sdk.schema.data_spec.trigger_types import SCRIPT_FIRE_TAG

    doc = {"name": "disk", "script": {"commands": {"linux": "python3 watch.py"}}}
    trigger_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    flat = extract_trigger(FSRef(_write(tmp_path, doc)), trigger_id)[0].meta_dict()
    assert flat["trigger_type"] == TriggerType.TAG
    assert flat["tag_pattern"] == SCRIPT_FIRE_TAG
    assert flat["tag_target"] == f"trigger:{trigger_id}"
    assert flat["script_commands"] == {"linux": "python3 watch.py"}
    assert flat["script_restart"] == "on_exit"
    # Another kind says "no process", so a file edited away from `script` stops the one it had.
    assert row_fields(TriggerSpec.model_validate(TAG_DOC))["script_commands"] == {}
    with pytest.raises(ValueError, match="needs a command"):
        TriggerSpec.model_validate({"name": "disk", "script": {"commands": {}}})


def test_the_row_fields_ride_the_record_FLAT(tmp_path):
    """`Entity.from_record` lifts a NESTED `metadata` onto entity fields only
    for names the type's `meta_model` declares — TRIGGER declares none. So a
    nested payload stays nested and the row silently keeps its DEFAULTS.

    Caught in a container: the trigger indexed cleanly, produced a row, and the
    row came back `trigger_type='hook'` — the enum default — with a tag pattern
    nowhere. Nothing errored, which is what makes it worth a test."""
    from flow_sdk.fs_store.fs_ref import FSRef

    rec = extract_trigger(FSRef(_write(tmp_path, TAG_DOC)), "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")[0]
    flat = rec.meta_dict()
    assert flat["trigger_type"] == TriggerType.TAG, "the kind must not fall back to the default"
    assert flat["tag_pattern"] == "app.ready"
    assert flat["fire_once"] is True


def test_the_asset_ref_is_the_folder_not_the_document(tmp_path):
    from flow_sdk.fs_store.fs_ref import FSRef

    folder = _write(tmp_path, TAG_DOC)
    rec = extract_trigger(FSRef(folder), "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")[0]
    assert rec._asset_ref.path == str(folder.resolve())


# ── the guarantee the index path does not inherit ───────────────────────────

def test_reindexing_never_writes_runtime_state(tmp_path):
    """`_UPSERT_SKIP_KEYS` kept counter/last_run off the seed path. The index
    path has no such list — the guarantee has to come from the extractor never
    producing those fields at all. If this breaks, every re-index re-arms every
    spent fire-once trigger on the machine."""
    from flow_sdk.fs_store.fs_ref import FSRef

    rec = extract_trigger(FSRef(_write(tmp_path, TAG_DOC)), "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")[0]
    produced = rec.meta_dict()
    nested = produced.get("metadata") or {}
    for runtime in ("counter", "last_run", "last_triggered", "next_run",
                    "last_seen_mtime", "last_seen_size"):
        assert runtime not in produced, f"{runtime} must never come off disk"
        assert runtime not in nested, f"{runtime} must never come off disk"


# ── run_agent: the scheduled-agent-run verb ─────────────────────────────────

AGENT_SCHEDULE_DOC = {
    "name": "Morning triage",
    "schedule": {"every": "cron", "expr": "0 9 * * 1-5", "timezone": "Asia/Jerusalem"},
    "actions": [{"run_agent": {"prompt": "Triage yesterday's tickets"}}],
}


def test_run_agent_is_a_verb_and_it_needs_a_prompt():
    """The verb is WHO and WHAT TO ASK. An agent run with nothing to ask is not
    a run, so the document refuses it rather than the fire failing later."""
    assert TriggerActionSpec.model_validate({"run_agent": {"prompt": "go"}}).verb == "run_agent"
    for bad in ({"run_agent": {}}, {"run_agent": {"prompt": "   "}}, {"run_agent": {"prompt": "x", "model": "lg"}}):
        with pytest.raises(ValueError):
            TriggerActionSpec.model_validate(bad)


def test_an_empty_run_agent_means_my_parent():
    """Same containment rule as run_wizard: a schedule nested in an agent folder
    runs that agent; an explicit TypeId runs another one."""
    spec = TriggerSpec.model_validate(AGENT_SCHEDULE_DOC)
    implied = row_fields(spec, parent_type_id="agent-abc")["actions"][0]
    assert implied["action_type"] == "run_agent"
    assert implied["target_type_id"] == "agent-abc"
    assert implied["prompt"] == "Triage yesterday's tickets"

    named = row_fields(TriggerSpec.model_validate(
        {**AGENT_SCHEDULE_DOC, "actions": [{"run_agent": {"agent": "agent-xyz", "prompt": "p"}}]}
    ), parent_type_id="agent-abc")["actions"][0]
    assert named["target_type_id"] == "agent-xyz"


def test_the_schedule_timezone_rides_the_row():
    """A schedule travels with its agent to a sandbox that runs in UTC; the zone
    is how "daily at 09:00" keeps meaning the author's 09:00 there."""
    fields = row_fields(TriggerSpec.model_validate(AGENT_SCHEDULE_DOC))
    assert fields["trigger_type"] == TriggerType.SCHEDULE
    assert fields["timezone"] == "Asia/Jerusalem"
    assert fields["instruction"] is None, "a run_agent schedule must not also spawn the legacy bare process"
