"""Filesystem contracts independent of application entities."""

import re
from typing import Optional

from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.schema.data_spec.spec import DataSpec


class ActionType(StrEnum):
    """Types of actions that can be triggered."""

    NOP = "nop"
    NOTIFY_ENTITY = "notify_entity"
    RUN_SCRIPT = "run_script"
    CALLBACK = "callback"
    RUN_AGENT = "run_agent"
    #: Send ``prompt`` into the EXISTING session ``target_type_id`` names (started if stopped,
    #: delivered when idle). Row-only: a session id is one machine's, so no ``trigger.json`` says it.
    PROMPT_PROCESS = "prompt_process"
    #: A person's reminder (``builtin/reminder.py``): what ``target_type_id`` names is back on "needs you";
    #: a session then gets ``prompt`` (optional) as the person's own words. Row-only, like ``PROMPT_PROCESS``.
    REMIND = "remind"

    @classmethod
    def _missing_(cls, value: object) -> "ActionType | None":
        return cls.REMIND if value in STORED_REMIND else None


#: What a reminder is stored as; the second is from while only a session could have one.
STORED_REMIND = (ActionType.REMIND.value, "remind_process")


class TriggerAction(DataSpec):
    """Action to be executed when a trigger matches.

    A ``DataSpec``, not a bare ``BaseModel``: it is stored on a trigger record
    and read back, so it travels — and it lives in ``data_spec``, where the
    rule is that every value is one. The practical difference is
    ``extra="forbid"``: a misspelled key now fails instead of yielding an
    action with an empty field.
    """

    action_type: ActionType
    # RUN_SCRIPT delivery: external script path on disk (preferred if it exists).
    script_path: Optional[str] = None
    # RUN_SCRIPT delivery: filename inside the trigger record's data folder
    # (`record.data_dir / script_filename`). Used when `script_path` is None or
    # the file doesn't exist on disk. Editable via flowpad's file editor.
    script_filename: Optional[str] = None
    # CALLBACK delivery: name registered via `@trigger_callbacks.register("name")`.
    callback_name: Optional[str] = None
    # WHAT the action acts on, as a TypeId (`wizard-<uuid>`).
    #
    # A callback used to name only a Python function, so "run a wizard" had to
    # carry its subject on the TRIGGER's generic `path` — a field a HOOK trigger
    # uses for its record.json, and which is Sharing.PRIVATE, so a shared trigger
    # lost its target entirely. An action that cannot say what it acts on cannot
    # be validated, cannot be searched for, and reads as "callback" in the UI.
    target_type_id: Optional[str] = None
    # RUN_AGENT / PROMPT_PROCESS delivery: the prompt the agent runs with.
    prompt: Optional[str] = None


#: An email with nothing a shell reads: it is pasted into a command line the agent is told to run.
_EMAIL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+-]*@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def delivery_address(value: object) -> str:
    """*value* as who a run's result goes to — an email or a hub user id; ``""`` for nobody.
    Raises ``ValueError`` for anything else."""
    address = str(value or "").strip()
    if not address or _EMAIL.fullmatch(address) or is_valid_entity_id(address):
        return address
    raise ValueError(f"deliver_to must be an email or a hub user id, not {address!r}")
