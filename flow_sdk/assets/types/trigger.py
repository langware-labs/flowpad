"""Filesystem contracts independent of application entities."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from flow_sdk.assets.identity import main_file_mtime
from flow_sdk.fs_store.fs_record import FSRecord
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.schema.data_spec.trigger_spec import TriggerSpec

TRIGGER_JSON = "trigger.json"


def parse_trigger(text: str) -> TriggerSpec:
    """Parse a document, RAISING on anything wrong with it.

    The half of the reader that has an opinion — what lets a caller that WANTS
    the error (a validate action, the problem reporter) get it.
    """
    return TriggerSpec.model_validate_json(text)


def read_trigger_result(trigger_dir: Path) -> "tuple[Optional[TriggerSpec], str]":
    """``(spec, problem)`` from ONE read and ONE parse.

    Both questions a caller can ask — *what does it say* and *why will it not
    load* — come off the same parse, so asking both costs one. Same shape as
    ``read_wizard_result``.
    """
    path = Path(trigger_dir) / TRIGGER_JSON
    try:
        return parse_trigger(path.read_text(encoding="utf-8")), ""
    except FileNotFoundError:
        return None, f"{TRIGGER_JSON} is missing"
    except OSError as exc:
        return None, f"{TRIGGER_JSON} could not be read: {exc}"
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first.get("loc", ())) or "document"
        return None, f"{where}: {first.get('msg', 'is invalid')}"
    except ValueError as exc:
        return None, f"{TRIGGER_JSON} is not valid JSON: {exc}"


def trigger_asset_hash(ref: FSRef) -> int:
    """Freshness is the mtime of ``trigger.json``, and only that file.

    A trigger folder carries an identity capsule beside its document, and a
    capsule stamp must not read as "the trigger changed".
    """
    return main_file_mtime(ref, TRIGGER_JSON)


def row_fields(spec: TriggerSpec, *, parent_type_id: str = "") -> dict:
    """The nested document, flattened onto the row's columns.

    Pure and separately testable, because this is the whole translation and the
    place a new variant is most likely to be forgotten.
    """
    from flow_sdk.schema.data_spec.trigger_types import SCRIPT_FIRE_TAG, TriggerType

    fields: dict = {
        "name": spec.name,
        "description": spec.description,
        # On/off is this machine's (``set_trigger_on``), never the file's. These land only on a rule's
        # FIRST index — off, undecided; both fields are guarded, so a re-index keeps what is stored.
        "enabled": False,
        "decided": False,
        "recommended": spec.recommended,
        # Firing POLICY — general, not per-kind. The entity labels these
        # "(TAG only)" because that is where they were implemented; nothing
        # about them is about the bus.
        "fire_once": spec.fire_once,
        "message_tags": list(spec.message_tags),
        "max_fires_per_minute": spec.max_fires_per_minute,
        "report_to": spec.report_to,
        "confirm": spec.confirm or None,
        "runs_on": spec.place or None,
        # Said for every kind: a file edited from `script` to another kind must stop its process.
        "script_commands": dict(spec.script.commands) if spec.script is not None else {},
        "script_restart": spec.script.restart if spec.script is not None else None,
    }

    if spec.tag is not None:
        fields.update(
            trigger_type=TriggerType.TAG,
            tag_pattern=spec.tag.on,
            tag_target=spec.tag.target or None,
            tag_scope=list(spec.tag.scope),
        )
    elif spec.schedule is not None:
        fields.update(
            trigger_type=TriggerType.SCHEDULE,
            sched_trigger_type=spec.schedule.every,
            expr=spec.schedule.expr,
            timezone=spec.schedule.timezone or None,
            instruction=spec.schedule.instruction or None,
            workdir=spec.schedule.workdir or None,
        )
    elif spec.watch is not None:
        fields.update(
            trigger_type=TriggerType.FSOP,
            watch_path=spec.watch.path,
            recursive=spec.watch.recursive,
            watch_glob=spec.watch.glob or None,
            respect_gitignore=spec.watch.respect_gitignore,
            ignore_patterns=list(spec.watch.ignore_patterns),
            step_ms=spec.watch.step_ms,
            debounce_ms=spec.watch.debounce_ms,
        )
    elif spec.script is not None:
        # A tag row: the process fires it through the bus. Its target is the row's own id, which
        # only the caller knows (``extract_trigger``).
        fields.update(trigger_type=TriggerType.TAG, tag_pattern=SCRIPT_FIRE_TAG)
    else:
        fields.update(
            trigger_type=TriggerType.HOOK,
            hook_events=list(spec.hook.events) if spec.hook else [],
            mask=dict(spec.hook.mask) if spec.hook else {},
            log_mode=spec.hook.log_mode if spec.hook else "activations",
        )

    fields["actions"] = [_action_row(a, parent_type_id=parent_type_id) for a in spec.actions]
    fields["gate"] = gate_row(spec)
    fields["then"] = spec.then.model_dump(mode="json", exclude_defaults=True) if spec.then is not None else None
    return fields


def gate_row(spec: TriggerSpec) -> Optional[dict]:
    """The document's ``if`` as the row's ``gate``: a sentence travels as ``{"sentence": …}`` and the
    row words it on construction (``Trigger._word_gate``); an op is kept as written."""
    gate = spec.gate
    if gate is None:
        return None
    if isinstance(gate, str):
        return {"sentence": gate}
    return gate.model_dump(mode="json", exclude_defaults=False)


def _action_row(action, *, parent_type_id: str = "") -> dict:
    """One ``TriggerActionSpec`` as the row's ``TriggerAction`` shape.

    ``run_wizard`` has no ``ActionType`` of its own: it is delivered as the
    ``builtin_run_wizard`` CALLBACK the runtime already registers, with the
    wizard's TypeId on ``target_type_id``. The DOCUMENT still says "run this
    wizard" rather than naming a Python function — which is the point — and the
    row can now say WHICH, which it could not when the subject rode the
    trigger's generic ``path``.

    An EMPTY ``run_wizard`` in a trigger nested inside a wizard means "my
    parent". That is the ergonomic case and the common one: an author writing
    ``agentic-assets/trigger/on-app-ready/`` inside their wizard should not have
    to paste a uuid they do not have yet. An explicit TypeId is for a standalone
    trigger that launches something elsewhere.
    """
    from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction

    verb = action.verb
    if verb == "run_wizard":
        return TriggerAction(
            action_type=ActionType.CALLBACK,
            callback_name="builtin_run_wizard",
            target_type_id=action.run_wizard or parent_type_id or None,
        ).model_dump()
    if verb == "run_agent":
        # Same "empty means my parent" rule as run_wizard. The indexer stamps the
        # parent only after extraction, so the handler also falls back to the
        # trigger's own `parent_type_id` at fire time.
        return TriggerAction(
            action_type=ActionType.RUN_AGENT,
            target_type_id=action.run_agent.agent or parent_type_id or None,
            prompt=action.run_agent.prompt,
        ).model_dump()
    if verb == "run_script":
        return TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=action.run_script).model_dump()
    if verb == "callback":
        return TriggerAction(action_type=ActionType.CALLBACK, callback_name=action.callback).model_dump()
    return TriggerAction(action_type=ActionType.NOTIFY_ENTITY).model_dump()


def extract_trigger(ref: FSRef, resolved_id: str) -> list[FSRecord]:
    """Parse a trigger folder into one Record row."""
    path = ref._path
    spec, problem = read_trigger_result(path) if path.is_dir() else (None, "not a folder")
    name = (spec.name if spec and spec.name else path.name)

    rec_kwargs: dict = {
        "type": RecordType.TRIGGER,
        "id": resolved_id,
        "name": name,
        "status": "active",
        "content": "\n".join(
            part for part in (name, spec.description if spec else "", _content_hint(spec)) if part
        ),
    }
    if spec is not None:
        if spec.description:
            rec_kwargs["description"] = spec.description
        # TOP LEVEL, not under `metadata`. `meta_dict` emits every non-system
        # attribute flat, and `Entity.from_record` lifts a NESTED `metadata`
        # only for names a type's `meta_model` declares — TRIGGER has none, so
        # nested fields stayed nested and the row kept its defaults. Verified
        # the hard way: the trigger indexed, and came back `trigger_type=hook`.
        rec_kwargs.update(row_fields(spec))
        if spec.script is not None:
            from flow_sdk.schema.data_spec.trigger_types import script_fire_target  # noqa: PLC0415

            rec_kwargs["tag_target"] = script_fire_target(resolved_id)
    rec = FSRecord(**rec_kwargs)
    object.__setattr__(rec, "_asset_ref", FSRef(path.resolve()))
    return [rec]


def _content_hint(spec: Optional[TriggerSpec]) -> str:
    """What a search should match: the thing that makes it fire."""
    if spec is None:
        return ""
    if spec.tag is not None:
        return spec.tag.on
    if spec.schedule is not None:
        return f"{spec.schedule.every} {spec.schedule.expr}"
    if spec.watch is not None:
        return spec.watch.path
    if spec.script is not None:
        return " ".join(spec.script.commands.values())
    return " ".join(spec.hook.events) if spec.hook else ""




def read_trigger(trigger_dir: Path) -> Optional[TriggerSpec]:
    """Parse ``<dir>/trigger.json`` into a ``TriggerSpec``, or ``None``.

    The swallow is load-bearing and matches ``read_wizard``: the indexer walks a
    hundred assets in a repo someone cloned, and one bad document must not wedge
    it. What it must not be is SILENT — that is ``trigger_document_problem``.
    """
    spec, _ = read_trigger_result(trigger_dir)
    return spec


def trigger_document_problem(trigger_dir: Path) -> str:
    """Why this folder declares no trigger, in one line, or ``""``."""
    return read_trigger_result(trigger_dir)[1]
