"""flow-diagnose reporter — SDK-direct, no HTTP, no hub.

This script lives **next to the flow-diagnose SKILL.md** and is what the skill's
final step (Step 7) runs to record a diagnosis. Run it as a script, e.g.:

    "$FLOWPAD_PYTHON" <skill_dir>/report.py \
        --title "Stale lock blocked startup" \
        --symptoms "App stuck on Starting; backend not responding." \
        --rca "server.lock left by a dead PID blocked the singleton bind." \
        --fix "Cleared the stale server.lock; backend starts now." \
        --summary "Cleared a stale lock; backend starts now." \
        --status fixed \
        --platform macOS \
        --details "<the full == Flowpad Diagnostic Report == block>"

It prints a JSON line with the created ids, always including ``diagnosis_id``.

What it does, all locally (it opens the instance DB itself — works whether or not
the backend is running, which is the point: ``flow diagnose`` runs precisely when
the backend may be down):

  1. Always creates a ``flowpad_diagnosis`` record (title / symptoms / rca / fix /
     summary), stamped with the reporting machine's environment snapshot (who /
     when / OS / app version) so those details survive a forward to another machine.
  2. ONLY when an issue was found (``--status`` in ``fixed | needs_action |
     unrecognized``) it also creates the *support artifact* the report buttons act
     on: a hidden ``Conversation`` + a summary ``FlowMessage`` (carrying the
     diagnosis as a ``TYPE_ID`` attachment). For ``ok`` / ``informational``
     (everything fine / nothing to act on) only the diagnosis record is written.

Posting the diagnosis to the **Home Feed** (a ``message_suggest`` ``FeedEntry``) is
NOT done here — it is owned by the ``flow diagnose`` runner, which posts exactly one
card for EVERY completed run (CLI and the UI modal alike). The UI modal also reuses the
same Conversation/FlowMessage to drive its own report buttons, so the user can act from
either the modal or the Feed card.

The @local user/project are CREATED if they don't exist yet (idempotent).
The `flow diagnose` runner cross-links the diagnosis to the calling process itself.
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime

try:
    from flow_sdk._compat import UTC
except ModuleNotFoundError as exc:  # pragma: no cover — wrong-interpreter path
    if exc.name != "flow_sdk":
        raise  # a genuine dependency break; don't swallow it
    # Say which interpreter to use instead of leaving a bare traceback. Recovery
    # used to be pure improvisation — one run invented a diagnosis_id rather than
    # fail (FLOWPAD-1974). Deliberately mentions no "diagnosis_id": the runner
    # scrapes that token to detect completion, so keeping it out of this message
    # leaves the run incomplete and lets the runner's nudge deliver this text
    # back to the agent.
    raise SystemExit(
        f"report.py needs Flowpad's own interpreter; this one has no flow_sdk:\n"
        f"  ran under:      {sys.executable}\n"
        f"  should run as:  {os.environ.get('FLOWPAD_PYTHON') or '$FLOWPAD_PYTHON (unset!)'}\n"
        f'Re-run the exact same command with "$FLOWPAD_PYTHON" as the interpreter. '
        f"Do not use `uv run` (it resolves an environment from the working directory, "
        f"not PATH) or `python3` (a Windows venv ships no python3.exe)."
    ) from exc

logger = logging.getLogger(__name__)

# Statuses that mean "an issue was found" → create the support Conversation +
# FlowMessage so the user can send the report to support. Everything else (``ok``,
# ``informational``) records the diagnosis for history but creates no support
# artifact — nothing to act on.
_ISSUE_STATUSES = frozenset({"fixed", "needs_action", "unrecognized"})

# Whose problem it is. A report is offered only when someone else owns the fix -- Flowpad, a
# dependency, or nobody could tell; a cause in the person's own project or machine is theirs.
_CAUSES = ("flowpad", "dependency", "project", "machine", "unknown")
_REPORTABLE_CAUSES = frozenset({"flowpad", "dependency", "unknown"})


def _format_message(*, summary: str, status: str, details: str, platform: str) -> str:
    """Compose the FlowMessage body from the report fields."""
    lines: list[str] = [(summary or "").strip()]
    meta: list[str] = []
    if status:
        meta.append(f"Status: {status}")
    if platform:
        meta.append(f"Platform: {platform}")
    if meta:
        lines.append("")
        lines.append(" · ".join(meta))
    if details:
        lines.append("")
        lines.append(details.strip())
    return "\n".join(lines)


def _environment_snapshot() -> dict:
    """Who / when / where, as of the machine that is recording the diagnosis.

    Persisted ONTO the record rather than computed when it is read, because both
    read surfaces are potentially on someone else's machine: Ask for help can be
    sent by a helper the diagnosis was forwarded to, and the details
    the receiver sees must still describe the reporter's Windows box, not theirs.
    """
    # The same snapshot every diagnosis carries (``flow_sdk.diagnose.baseline``), so the record and
    # its ``diagnosis`` value never disagree about who, when or where.
    from flow_sdk.diagnose.baseline import environment

    env = environment()
    return {
        "reported_by": env.reported_by or "unknown",
        "occurred_at": env.occurred_at,
        "os": env.os,
        "app_version": env.app_version,
    }


async def _create_diagnosis_record(*, title: str, symptoms: str, rca: str, fix: str, summary: str) -> str:
    """Create + persist a ``flowpad_diagnosis`` record; return its id."""
    import flow_sdk.models.entities  # noqa: F401 — registers entity classes
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.fs_store.fs_record import FSRecord
    from flow_sdk.fs_store.schema_registry import SchemaRegistry
    from flow_sdk.schema.type_info import register_all
    from flow_sdk.schema.types import EntityType

    register_all()
    info = SchemaRegistry.get(EntityType.FLOWPAD_DIAGNOSIS)
    assert info and info.meta_model, f"{EntityType.FLOWPAD_DIAGNOSIS} type is not registered"
    meta = info.meta_model(
        name=title,
        title=title,
        symptoms=symptoms,
        rca=rca,
        fix=fix,
        summary=summary,
        **_environment_snapshot(),
    )
    rec = FSRecord(EntityType.FLOWPAD_DIAGNOSIS, id=mint_uuid(), **meta.model_dump(exclude_none=True))
    rec.save()
    await rec.sync_to_db()
    return rec.id


async def create_support_conversation(
    *,
    summary: str,
    status: str = "informational",
    details: str = "",
    platform: str = "",
    attachment_type_id: str | None = None,
) -> dict:
    """Persist the diagnosis's *support artifact* — a hidden ``Conversation`` + a
    summary ``FlowMessage`` — via the SDK. Returns ``{conversation_id,
    flow_message_id}``. Creates the @local user/project if missing, so it always
    records.

    This is what the action buttons (Ask for help / Forward) in the Feed card and
    the UI diagnose modal act on. It does NOT create a Feed ``FeedEntry``: posting
    the Home-Feed card is the CLI runner's job (CLI surface only).

    ``attachment_type_id`` — an optional ``"<type>-<id>"`` TypeId (e.g. a
    ``flowpad_diagnosis-<id>``) attached to the summary message as a ``TYPE_ID``
    attachment, so the support card can carry the structured diagnosis entity.
    """
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import Attachment, AttachmentType, FlowMessage
    from flow_sdk.db.database import init_db
    from flow_sdk.fs_store.operations.conversation import (
        append_message_pointer,
        default_jsonl_path,
        from_jsonl,
        project_pointers_to_entity,
    )
    from flow_sdk.fs_store.record_types import RecordType
    from flow_sdk.server.routes.bootstrap import (
        get_or_create_local_project,
        get_or_create_local_user,
    )

    # Open the instance DB in-process (idempotent; creates tables if missing).
    await init_db()

    # Ensure the @local user/project exist — CREATE them if missing (idempotent)
    # rather than skipping. On a fresh checkout the app may not have completed a
    # first run, but the report must still be recorded so it shows once the app
    # launches. (Skipping here was the cause of "no result recorded" on a clean
    # Windows install.)
    user = await get_or_create_local_user()
    project = await get_or_create_local_project(desktop_user=user)
    owner = user.typeid

    # 1) Conversation — created normally, hidden at the end (step 3) so the
    #    message it carries can't auto-revive it in the Recent strip.
    title = f"Flowpad diagnostics — {datetime.now(UTC).strftime('%Y-%m-%d %H:%M')}"
    conv = Conversation.model_validate({"project_id": project.id, "members": [], "title": title, "name": title})
    conv.id = Conversation.allocate_id(conv.model_dump())
    conv = await conv.save(owner)
    await project.attach_child(conv)

    rec = from_jsonl(default_jsonl_path(conv.id), project.id, conv.id, parent_type=RecordType.PROJECT)
    rec.save()

    # 2) Summary FlowMessage, appended to the conversation (local pointer path —
    #    NOT the hub add_message, which needs cloud login).
    body = _format_message(summary=summary, status=status, details=details, platform=platform)
    msg = FlowMessage(
        text=body,
        conversation_id=conv.id,
        sender_id=user.id,
        sender_name=getattr(user, "name", None) or "Flowpad Diagnostics",
        attachment=(
            [Attachment(attachment_type=AttachmentType.TYPE_ID, data=attachment_type_id)] if attachment_type_id else []
        ),
        # Not outbound: nothing ever sends this conversation (it has no members; Report emails the
        # team, and "Send to …" writes its own conversation -- flow_sdk.diagnose.share). Marked
        # outbound, the outbox counted it as owed on every flush, forever.
    )
    msg = await msg.save(owner)

    append_message_pointer(rec, msg.id, datetime.now(UTC).isoformat())
    await project_pointers_to_entity(rec, notify=False)

    # 3) Hide from the strip until it is sent. Stamp dismissed_at AFTER the
    #    message so it is newer than the latest message ts (no auto-revive).
    conv = await Conversation.get_one({"id": conv.id})
    conv.dismissed_at = datetime.now(UTC)
    await conv.save(owner)

    logger.info(
        "[diagnose-report] created support conversation=%s flow_message=%s",
        conv.id,
        msg.id,
    )
    return {
        "conversation_id": conv.id,
        "flow_message_id": msg.id,
    }


async def record_diagnosis(
    *,
    title: str,
    symptoms: str = "",
    rca: str = "",
    fix: str = "",
    summary: str = "",
    status: str = "informational",
    details: str = "",
    platform: str = "",
    cause: str = "unknown",
    cause_asset: str = "",
    local_fix: bool = False,
    proven: bool = False,
    bug_package: str = "",
    bug_version: str = "",
    bug_suspected: str = "",
) -> dict:
    """Record a flow-diagnose result.

    Always creates the ``flowpad_diagnosis`` record. ONLY when an issue was found
    (``status`` in ``_ISSUE_STATUSES``) it also creates the support artifact
    (hidden Conversation + summary FlowMessage) the report buttons act on — when
    the sweep was clean (``ok`` / ``informational``) only the diagnosis record is
    written. Posting the Home-Feed card is the CLI runner's job, not this script's.

    Returns ``{diagnosis_id, conversation_id, flow_message_id, has_issue}``; the
    conversation/message ids are ``None`` for a clean sweep. The JSON is composed of
    UUIDs/booleans only (no free text) so the runner can scrape it safely from the
    agent's transcript stream.
    """
    from flow_sdk.db.database import init_db
    from flow_sdk.schema.types import EntityType

    await init_db()
    diagnosis_id = await _create_diagnosis_record(
        title=title, symptoms=symptoms, rca=rca, fix=fix, summary=summary or title
    )

    result: dict = {
        "diagnosis_id": diagnosis_id,
        "conversation_id": None,
        "flow_message_id": None,
        "has_issue": False,
        # The verdict, for the runner's merged ``diagnosis`` (the record keeps no status field).
        "status": status,
        "cause": cause if cause in _CAUSES else "unknown",
        "cause_asset": cause_asset,
        # Flat on purpose: the runner reads this line with a pattern that takes no nested object.
        "local_fix": bool(local_fix),
        "proven": bool(proven),
        **{
            f"bug_{k}": v.replace("{", "(").replace("}", ")")
            for k, v in (("package", bug_package), ("version", bug_version), ("suspected", bug_suspected))
        },
    }
    if status in _ISSUE_STATUSES and result["cause"] in _REPORTABLE_CAUSES:
        support = await create_support_conversation(
            summary=summary or title,
            status=status,
            details=details,
            platform=platform,
            attachment_type_id=f"{EntityType.FLOWPAD_DIAGNOSIS}-{diagnosis_id}",
        )
        result.update(support)
        result["has_issue"] = True
    return result


def _parse_args(argv: list[str] | None = None):
    import argparse

    p = argparse.ArgumentParser(description="Record a flow-diagnose result to the local store.")
    # Diagnosis record fields.
    p.add_argument("--title", required=True, help="Short diagnosis title.")
    p.add_argument("--symptoms", default="", help="What the user saw / the symptom.")
    p.add_argument("--rca", default="", help="Root cause found.")
    p.add_argument("--fix", default="", help="What was done / what the user should do.")
    # Feed/report fields (used only when an issue was found).
    p.add_argument("--summary", default="", help="One-paragraph human summary (defaults to title).")
    p.add_argument(
        "--status",
        default="informational",
        help="fixed | needs_action | unrecognized (→ Feed entry) | informational | ok (→ no Feed entry)",
    )
    p.add_argument("--details", default="", help="Full diagnostic report block.")
    p.add_argument("--platform", default="", help="macOS | Windows | Linux.")
    p.add_argument(
        "--cause",
        default="unknown",
        choices=_CAUSES,
        help="Whose problem it is: flowpad | dependency | project | machine | unknown.",
    )
    p.add_argument("--cause-asset", default="", help="With --cause dependency: the dependency's name.")
    p.add_argument(
        "--local-fix",
        default="no",
        choices=("yes", "no"),
        help="yes: --fix is something YOU can apply on this machine, safely and reversibly, when asked to.",
    )
    p.add_argument(
        "--proven",
        default="no",
        choices=("yes", "no"),
        help="yes: --rca is proven to be what caused this, not only likely.",
    )
    p.add_argument("--bug-package", default="", help="A component bug was found: the package or component.")
    p.add_argument("--bug-version", default="", help="...its version.")
    p.add_argument("--bug-suspected", default="", help="...the suspected bug, in one or two sentences.")
    return p.parse_args(argv)


async def _amain(argv: list[str] | None = None) -> int:
    import json

    args = _parse_args(argv)
    res = await record_diagnosis(
        title=args.title,
        symptoms=args.symptoms,
        rca=args.rca,
        fix=args.fix,
        summary=args.summary,
        status=args.status,
        details=args.details,
        platform=args.platform,
        cause=args.cause,
        cause_asset=args.cause_asset,
        local_fix=args.local_fix == "yes",
        proven=args.proven == "yes",
        bug_package=args.bug_package,
        bug_version=args.bug_version,
        bug_suspected=args.bug_suspected,
    )
    # The JSON line IS the completion signal: it flows through the agent's
    # transcript, and the `flow diagnose` runner detects the run is done (and reads
    # the ids) by parsing it from the stream it is already consuming — no
    # cross-process DB poll or marker file needed.
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    import asyncio

    sys.exit(asyncio.run(_amain()))
