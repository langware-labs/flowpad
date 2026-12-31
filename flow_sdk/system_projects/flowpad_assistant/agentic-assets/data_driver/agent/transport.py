"""``HarnessWorker`` — how the agent source's workers launch on this machine.

The ``agent`` source (``source.py`` beside this module) says WHAT a fetch or a send is; this
module owns HOW it runs here: the named Agent's deployment, the prompt contract, and the run's
two files — the receipt (how it went) and the batch (the messages it read, or the one it sent).

**The worker reads; the engine saves.** The worker writes its batch and stops; the batch comes
back here as items, and the engine places them. A run the engine stops — its time limit or a
person's Stop (``data_driver.json`` ``limits``, enforced by ``ingest/read_run.py``) — therefore
saves nothing, and whatever way a run ends, its worker process is ended with it (``finally``).
How long a run may take and how many run at once are the manifest's ``limits``, never this file's.

Send failures raise ``LaunchError`` — never source health — so one failed reply cannot park a mailbox.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any, Mapping, Optional, Sequence

from flow_sdk.builtin.agentic_process.launch_health import (
    LaunchError,
    LaunchErrorCode,
    emit_launch_failed,
    ensure_launchable,
)
from flow_sdk.ingest.driver_runtime import ingest_run_context, message_files_root
from flow_sdk.ingest.health import SourceError
from flow_sdk.sources import BrowserRefused, MessageItem, ReactionItem, report_progress
from flow_sdk.sources.errors import AccountShared
from flow_sdk.sources.errors import SourceError as ContractError
from flow_sdk.sources.values.items import ReactionData
from flow_sdk.transcript_analyzer import EntryKind

from .source import NOT_SELECTED, PERSON_FIXES, RUN_ITEMS, MachineBrowsers, browser_of, pinned_browser, profile_of

logger = logging.getLogger(__name__)

#: Where the worker leaves its account of a fetch. Named by us, not by it.
RECEIPT_FILENAME = "ingested.json"
#: The send verb's receipt — a separate name so the two verbs never read each other's.
SEND_RECEIPT_FILENAME = "sent.json"
#: Where the worker leaves what it read (a fetch) or the copy of what it sent (a send): the write
#: route's rows, one JSON list. The engine saves them; the worker never does.
BATCH_FILENAME = "batch.json"


class HarnessWorker:
    """The ``WorkerTransport`` the ``agent`` source is handed on this machine."""

    async def fetch(
        self,
        *,
        source_id: str,
        name: str,
        config: Mapping[str, Any],
        mailbox: str,
        since: str,
        account: str = "",
        reads: Optional[str] = None,
        limit: int = 0,
        forward: bool = False,
    ) -> dict:
        harness = config.get("harness") or None
        target = f"data_source:{source_id}"
        # Pre-flight: a missing or logged-out harness costs a 5s probe, not a PTY.
        problem = await ensure_launchable(harness)
        if problem is not None:
            emit_launch_failed(problem, target)
            raise problem.as_source_error()
        try:
            return await self._run_fetch(
                source_id,
                name,
                config,
                harness,
                mailbox,
                since,
                account,
                account if reads is None else reads,
                limit=limit,
                forward=forward,
            )
        except (SourceError, ContractError):  # already says what fixes it: a browser, an account
            raise
        except Exception as exc:  # noqa: BLE001 — classify, never leak
            error = LaunchError.classify(exc, str(harness or ""))
            emit_launch_failed(error, target)
            raise error.as_source_error() from exc

    async def send(
        self,
        *,
        source_id: str,
        config: Mapping[str, Any],
        channel: str,
        thread_key: str,
        to: str,
        text: str,
        subject: str,
        conversation_id: str,
        account: str = "",
        reads: str = "",
        files: tuple[str, ...] = (),
    ) -> dict:
        harness = config.get("harness") or None
        target = f"conversation_send:{source_id}"
        problem = await ensure_launchable(harness)
        if problem is not None:
            emit_launch_failed(problem, target)
            raise problem
        try:
            receipt = await self._run_send(
                source_id,
                config,
                harness,
                thread_key=thread_key,
                to=to,
                text=text,
                subject=subject,
                channel=channel,
                conversation_id=conversation_id,
                account=account,
                reads=reads,
                files=files,
            )
        except LaunchError:
            raise
        except Exception as exc:  # noqa: BLE001 — classify, never leak
            error = LaunchError.classify(exc, str(harness or ""))
            emit_launch_failed(error, target)
            raise error from exc
        return send_result_from(receipt)

    # ── the spawn ─────────────────────────────────────────────────────────────

    async def _run_fetch(
        self,
        source_id: str,
        name: str,
        config: Mapping[str, Any],
        harness: Any,
        mailbox: str,
        since: str,
        account: str,
        reads: str = "",
        *,
        limit: int = 0,
        forward: bool = False,
    ) -> dict:
        """Launch through the NAMED agent, the way every preset launch does, so the Agent's persona
        (worker, model, permission mode, subagents) is what runs."""
        from flow_sdk.builtin.agent_registry import get_agent_local_deployment  # noqa: PLC0415
        from flow_sdk.graph_workflow_manager.manager import execution_base  # noqa: PLC0415

        agent_name = str(config.get("agent") or profile_of(config).agent)
        try:
            deployment = await get_agent_local_deployment(agent_name)
        except LookupError as exc:
            raise SourceError.config("unknown_agent", str(exc)) from exc
        row = SimpleNamespace(id=source_id, account=account, reads=reads)
        machine = await asyncio.to_thread(MachineBrowsers.read) if profile_of(config).browser else MachineBrowsers()
        browser = browser_of(config, machine)  # refused before a worker is spent: none selected
        pinned = pinned_browser(config, machine)
        if browser:
            await refuse_shared(source_id, config, browser, machine)
        options: dict[str, Any] = {
            "name": f"ingest {name or source_id[:8]} · {mailbox}",
            "visible": False,
            # The run's only handle: an ingest worker has no spawning entity to browse from.
            "context_data": {**ingest_run_context(row), **browser_ask(pinned)},
        }
        if harness:
            options["worker_type"] = harness
        proc = await deployment.create_process("", **options)
        if browser:
            browser = await require_browser(proc, pinned)
            await give_tab(proc, browser, source_id, name, config)
        base = execution_base(proc)
        (base / "output").mkdir(parents=True, exist_ok=True)
        receipt_path, batch_path = base / "output" / RECEIPT_FILENAME, base / "output" / BATCH_FILENAME
        instruction = fetch_instruction(
            row, config, receipt_path, batch_path, mailbox=mailbox, since=since, limit=limit, forward=forward
        )
        proc.instruction_content = instruction
        await proc.save()
        try:
            report_progress(worker_id=str(proc.id))  # the read list's "Open worker"
            taken = await proc.send_turn(instruction)
            if not taken.ok:
                raise SourceError.transient("launch_failed", taken.detail or "prompt refused")
            await proc.wait()
        finally:
            # However the run ends — finished, failed, or stopped by the engine — its worker ends with it.
            await _exit_quietly(proc)
        receipt = read_receipt(receipt_path)
        if not receipt.get("error"):
            receipt["items"] = await read_batch(batch_path, source_id, await returned_rows(proc, config))
        receipt.setdefault("last_run_at", datetime.now(timezone.utc).isoformat())
        receipt.setdefault("browser", browser)
        return receipt

    async def _run_send(
        self,
        source_id: str,
        config: Mapping[str, Any],
        harness: Any,
        *,
        thread_key: str,
        to: str,
        text: str,
        subject: str,
        channel: str,
        conversation_id: str,
        account: str,
        reads: str = "",
        files: tuple[str, ...] = (),
    ) -> dict:
        from flow_sdk.builtin.agent_registry import get_agent_local_deployment  # noqa: PLC0415
        from flow_sdk.graph_workflow_manager.manager import execution_base  # noqa: PLC0415

        agent_name = str(config.get("send_agent") or profile_of(config).send_agent)
        try:
            deployment = await get_agent_local_deployment(agent_name)
        except LookupError as exc:
            raise LaunchError.config(LaunchErrorCode.UNKNOWN, str(exc), "") from exc
        row = SimpleNamespace(id=source_id, account=account, reads=reads)
        machine = await asyncio.to_thread(MachineBrowsers.read) if profile_of(config).browser else MachineBrowsers()
        browser = browser_of(config, machine)
        pinned = pinned_browser(config, machine)
        options: dict[str, Any] = {
            "name": f"reply · {to}",
            "visible": False,
            # Provenance: without it a send is an anonymous worker the conversation cannot find again.
            "context_data": {
                **ingest_run_context(row),
                **browser_ask(pinned),
                "channel_send": {
                    "to": to,
                    "thread_key": thread_key,
                    "channel": channel,
                    "conversation_id": conversation_id or "",
                },
            },
        }
        if harness:
            options["worker_type"] = harness
        proc = await deployment.create_process("", **options)
        if browser:
            try:
                got = await require_browser(proc, pinned)
            except ContractError as exc:
                raise LaunchError.config(LaunchErrorCode.UNKNOWN, exc.message, str(harness or "")) from exc
            await give_tab(proc, got, source_id, "", config)
        base = execution_base(proc)
        (base / "output").mkdir(parents=True, exist_ok=True)
        receipt_path, batch_path = base / "output" / SEND_RECEIPT_FILENAME, base / "output" / BATCH_FILENAME
        outbox = await stage_files(files, proc)
        staged = tuple(str(outbox / Path(f).name) for f in files) if outbox else ()
        instruction = send_instruction(
            row,
            config,
            receipt_path,
            batch_path,
            thread_key=thread_key,
            to=to,
            text=text,
            subject=subject,
            files=staged,
        )
        proc.instruction_content = instruction
        await proc.save()
        try:
            taken = await proc.send_turn(instruction)
            if not taken.ok:
                raise LaunchError.config(LaunchErrorCode.UNKNOWN, taken.detail or "prompt refused", "")
            await proc.wait()
        finally:
            await _exit_quietly(proc)
            if outbox:  # the page has the bytes now; the copies were only for its upload
                await asyncio.to_thread(shutil.rmtree, outbox, True)
        receipt = read_receipt(receipt_path)
        if receipt.get("sent") and not receipt.get("drafted"):
            try:
                # The copy the worker wrote, read the way a fetch reads it: its id is the one the reader gives it.
                receipt["item"] = next(iter(await read_batch(batch_path, source_id)), None)
            except SourceError:
                logger.info("ingest/agent: a sent copy's batch could not be read; the send stands", exc_info=True)
        return receipt


async def _exit_quietly(proc: Any) -> None:
    """End a run's process, however the run ended; the receipt is what matters, not how the exit went."""
    try:
        await proc.exit()
    except Exception:  # noqa: BLE001
        logger.debug("ingest/agent: exit failed", exc_info=True)


# ── the browser a browser-read connector runs on ─────────────────────────────


def browser_ask(pinned: str) -> dict[str, str]:
    """The session's browser, named by its launch (``context_data["browser"]`` with its source) when the
    channel is pinned to one; a channel on the default names none, so the session gets the browser
    selected on this computer by the one rule every session follows (``browser_choice.decide``)."""
    return {"browser": pinned, "browser_source": "launch"} if pinned else {}


#: Why a session got no browser (``BrowserLaunch.reason``): the channel's error code, and its words.
_REFUSALS = {
    "nothing_selected": ("browser_not_selected", NOT_SELECTED),
    "not_on_this_computer": ("browser_not_found", "{name} is not on this computer"),
    "setup_required": ("browser_setup_required", "{name} needs setup"),
    "worker_cannot_use": ("browser_worker_cannot_use", "the worker cannot use {name}"),
}


async def give_tab(proc: Any, browser: str, source_id: str, name: str, config: Mapping[str, Any]) -> None:
    """The channel's one tab in ``browser`` (its ``BrowserTab``), made ready before the worker starts and
    handed to the run's session: its browser tools see only that tab, so the run never picks a tab and
    never raises the window. A browser that cannot give it leaves the run as before (it finds its tab)."""
    from flow_sdk.core import browser_tabs  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    page = profile_of(config).page
    if not page:
        return
    try:
        tab = await browser_tabs.acquire(browser, str(TypeId(type="data_source", id=source_id)), page, name=name)
    except Exception:  # noqa: BLE001 -- a run without its own tab still runs, as it did before tabs had owners
        logger.info("ingest/agent: no tab of its own for %s", source_id, exc_info=True)
        return
    if tab.target and tab.state == "ready":
        browser_tabs.hand_to(proc, tab.target)


async def require_browser(proc: Any, pinned: str) -> str:
    """The browser the run's session got -- refused when it got none, or (a pinned channel) another
    one: any other browser is another account. The process is neither saved nor started yet, so
    refusing leaves nothing behind."""
    from flow_sdk.builtin.agentic_process.browser_choice import resolve_for  # noqa: PLC0415

    got = await resolve_for(proc)
    if got.browser and (not pinned or got.browser == pinned):
        return got.browser
    asked = got.asked or pinned
    code, words = _REFUSALS.get(got.reason, _REFUSALS["worker_cannot_use"])
    raise BrowserRefused(words.format(name=got.name or asked or "this browser"), code=code, browser=asked)


async def refuse_shared(source_id: str, config: Mapping[str, Any], browser: str, machine: MachineBrowsers) -> None:
    """Two channels of one service on one browser read ONE signed-in account into two channels: only
    the first keeps it, the rest are refused before a worker is spent. First is the one pinned to the
    browser, then the oldest."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    connector = str(config.get("connector") or "")

    def on_it(row: Any) -> bool:
        theirs = dict(row.config or {})
        if str(theirs.get("connector") or "") != connector or getattr(row, "status", "") == "disabled":
            return False
        try:
            return browser_of(theirs, machine) == browser
        except ContractError:
            return False

    rows = [r for r in await DataSource.get_all({"provider": "agent"}) or [] if str(r.id) == source_id or on_it(r)]
    first = min(
        rows,
        key=lambda r: (not pinned_browser(dict(r.config or {}), machine), str(getattr(r, "created_date", "") or "")),
        default=None,
    )
    if first is not None and str(first.id) != source_id:
        raise BrowserRefused(
            f"{first.name} already reads through this browser: pick another one", code="browser_shared", browser=browser
        )


async def refuse_same_account(source_id: str, config: Mapping[str, Any], account: str) -> None:
    """Two channels of one service that read ONE account ingest every message twice: only the first keeps
    it, the other is refused before anything it read is used. First is the oldest of the same owner's
    channels that already read this account; a channel reading it for the first time is never first."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

    connector = str(config.get("connector") or "")
    wanted = account.strip().casefold()

    def reads_it(row: Any) -> bool:
        if str((row.config or {}).get("connector") or "") != connector or getattr(row, "status", "") == "disabled":
            return False
        return wanted in {str(v).strip().casefold() for v in getattr(row, "account_identities", None) or []}

    rows = await DataSource.get_all({"provider": "agent"}) or []
    mine = next((r for r in rows if str(r.id) == source_id), None)
    owner = await owner_of(mine) if mine is not None else None
    others = [
        r for r in rows if str(r.id) != source_id and reads_it(r) and (mine is None or await owner_of(r) == owner)
    ]
    if not others:
        return
    first = min(others, key=lambda r: str(getattr(r, "created_date", "") or ""))
    if (
        mine is not None
        and reads_it(mine)
        and str(getattr(mine, "created_date", "") or "") <= str(getattr(first, "created_date", "") or "")
    ):
        return  # this one is the oldest: the other is the one refused, on its own read
    raise AccountShared(
        f"{first.name} already reads this account ({account}): one channel per account", account=account
    )


# ── the contract a worker is handed ──────────────────────────────────────────


def accepted_fields() -> str:
    """A batch row's field names, read off the schema that enforces them — so the next rename
    cannot silently reopen the gap the hand-written names once opened."""
    from flow_sdk.schema.data_spec.source_item_spec import SourceItemSpec  # noqa: PLC0415

    return ", ".join(f"`{name}`" for name in SourceItemSpec.model_fields)


def _run_prefix(source: Any, config: Mapping[str, Any]) -> list[str]:
    profile = profile_of(config)  # every prompt re-asserts the invariant it prints
    lines = [f"- data-source id (`data_source_id`): `{source.id}`", f"- provider: `{config.get('connector')}`"]
    if profile.browser:
        lines.append(
            f"- the page-batch command — run it as written, adding `--in <observed file> --out <batch file>`: `{page_batch_command(source, config)}`"
        )
    return lines


def page_batch_command(source: Any, config: Mapping[str, Any]) -> str:
    """The batch script's whole command line but its two files: a worker that assembles flags from
    prose gets one wrong."""
    import shlex  # noqa: PLC0415

    argv = [
        "python3",
        str(Path(__file__).with_name("page_batch.py")),
        "--source",
        str(source.id),
        "--provider",
        str(config.get("connector")),
        "--kind",
        profile_of(config).kind,
        *(("--account", source.account) if source.account else ()),
        "--media",
        str(message_files_root(source.id)),
    ]
    return shlex.join(argv)


def _run_suffix(receipt_path: Any, batch_path: Any) -> list[str]:
    return [
        f"- receipt path: `{receipt_path}`",
        f"- batch path — write the messages here, as one JSON list; Flowpad records them after you finish: `{batch_path}`",
        f"- the ONLY field names a batch row may carry, from its schema: {accepted_fields()}. Any other key fails "
        "the whole batch — send no others, and spell these exactly.",
    ]


def _subagent_prompt(name: str) -> str:
    from flow_sdk.builtin.subagent_loading import load_subagent  # noqa: PLC0415

    try:
        agent = load_subagent(name)
        data = (getattr(agent, "data", None) or {}) if agent else {}
        return str(data.get("prompt") or data.get("prompt_text") or "")
    except Exception:  # noqa: BLE001 — the addendum alone is still runnable
        logger.debug("ingest/agent: subagent %s unavailable", name, exc_info=True)
        return ""


def page_clock(since: str) -> list[str]:
    """Now and the floor on the clock a page prints — this machine's local time, weekday named: a
    page says "Friday 11:55 PM", and a worker resolving that against a UTC date is a day off around midnight."""
    from flow_sdk.utils.serialization import iso_to_utc  # noqa: PLC0415

    form = "%A %Y-%m-%d %H:%M (UTC%z)"
    lines = [f"- now, on the page's clock (local time): `{datetime.now().astimezone().strftime(form)}`"]
    if floor := iso_to_utc(since):
        lines.append(f"- the floor on the page's clock: `{floor.astimezone().strftime(form)}`")
    return lines


def epoch_clock(since: str) -> list[str]:
    """The floor as a connector's tools take it (Slack's ``ts``, a search's ``after``). A reader left to
    convert it itself was hours off, and read the wrong day."""
    from flow_sdk.utils.serialization import iso_to_utc  # noqa: PLC0415

    floor = iso_to_utc(since)
    return [f"- the floor in epoch seconds: `{floor.timestamp():.6f}`"] if floor else []


def fetch_instruction(
    source: Any,
    config: Mapping[str, Any],
    receipt_path: Any,
    batch_path: Any,
    *,
    mailbox: str,
    since: str,
    limit: int = 0,
    forward: bool = False,
) -> str:
    """The subagent markdown leads; only the per-run addendum is built here. ``forward``: ``since`` is
    where the last run stopped, so this one takes the messages right after it — a run that took the
    newest ``limit`` instead would skip, for good, whatever arrived between the two."""
    profile = profile_of(config)
    limit = limit or int(config.get("max_items") or RUN_ITEMS)
    order = (
        f"- record at most {limit} messages, oldest first: the {limit} that come right after the floor, skipping none. "
        "The next run continues after the last message you record, so the receipt's `high_water` is that message's time"
        if forward and since
        else f"- record at most {limit} messages, newest first"
    )
    body = _subagent_prompt(str(config.get("subagent") or profile.subagent))
    run_lines = [
        *_run_prefix(source, config),
        f"- {profile.mailbox_noun}: `{mailbox}`",
        f"- fetch messages newer than: `{since or '(no floor — fetch the most recent)'}`",
        *(page_clock(since) if profile.browser else epoch_clock(since)),
        order,
        *account_lines(source),
        *_run_suffix(receipt_path, batch_path),
    ]
    return f"{body}\n\n---\n## This run\n\n" + "\n".join(run_lines) + "\n"


def account_lines(source: Any) -> list[str]:
    """Who the channel reads as: the worker names the signed-in account in its receipt (``account``),
    and checks it FIRST -- another account reads nothing (two accounts never mix in one channel)."""
    lines = ["- before reading, find the account this session is signed in as and put it in the receipt as `account`"]
    if reads := getattr(source, "reads", source.account):
        lines.append(
            f"- this channel reads `{reads}`: signed in as anyone else, read nothing and write the receipt "
            'with `"error": "account_changed"` and that `account`'
        )
    return lines


async def stage_files(files: Sequence[str], proc: Any) -> Optional[Path]:
    """The folder holding a copy of each file where the worker's browser may read it: a browser's
    file-upload tool takes only paths under the worker's own folder, so a file elsewhere is refused."""
    if not files:
        return None
    if not proc.workdir:
        await proc.get_project()  # resolves the worker's folder
    if not proc.workdir or not Path(proc.workdir).is_dir():
        raise LaunchError.config(
            LaunchErrorCode.UNKNOWN, "the sender has no working folder to hand its browser the files", ""
        )
    outbox = Path(proc.workdir) / ".playwright-mcp" / "outbox" / str(proc.id)

    def copy() -> None:
        outbox.mkdir(parents=True, exist_ok=True)
        for path in files:
            shutil.copyfile(path, outbox / Path(path).name)

    await asyncio.to_thread(copy)
    return outbox


def send_instruction(
    source: Any,
    config: Mapping[str, Any],
    receipt_path: Any,
    batch_path: Any,
    *,
    thread_key: str,
    to: str,
    text: str,
    subject: str,
    files: Sequence[str] = (),
) -> str:
    """The send contract plus this run's facts; the body is fenced so the model sees exactly where the
    user's words start and stop — it must send them verbatim."""
    body = _subagent_prompt(str(config.get("send_subagent") or profile_of(config).send_subagent))
    lines = [
        "",
        "---",
        "## This run",
        "",
        *_run_prefix(source, config),
        f"- reply into thread (`thread_key`): `{thread_key or '(none — start a new thread)'}`",
        f"- send to: `{to}`",
        *(
            [
                f'- this channel\'s own account: `{own}` (its "message yourself" chat is the target only when `send to` is this number)'
            ]
            if (own := getattr(source, "reads", ""))
            else []
        ),
        f"- subject: `{subject or '(reuse the thread’s subject)'}`",
        *_run_suffix(receipt_path, batch_path),
        "",
        "### The message body — send exactly this, and nothing else",
        "",
        "```",
        text,
        "```",
        "",
        *(
            [
                "### Files to attach — exactly these, in this order, the body as their caption",
                "",
                *(f"- `{f}` ({Path(f).name})" for f in files),
                "",
                "The send is done only when the sent message shows every one of these files.",
                "",
            ]
            if files
            else []
        ),
    ]
    return (body + "\n\n" + "\n".join(lines)) if body else "\n".join(lines)


# ── the receipt ──────────────────────────────────────────────────────────────


def read_receipt(path: Path) -> dict[str, Any]:
    """A missing receipt is a failed run, never an empty one: reading "nothing" as "nothing changed"
    would advance the cursor past mail that was never read."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise SourceError.transient("no_receipt", f"the worker wrote no receipt at {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise SourceError.transient("bad_receipt", f"receipt is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SourceError.transient("bad_receipt", "receipt is not a JSON object")
    return data


async def returned_rows(proc: Any, config: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """The messages the connector returned to the run's worker, as batch rows by id — read from the run's
    transcript. A worker that typed 25 whole mails would run out of its time limit, and would not type them
    exactly."""
    profile = profile_of(config)
    if profile.rows_of is None:
        return {}
    transcript = await asyncio.to_thread(proc._load_transcript)
    answered: list[dict] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            answered.append(value)
            value = list(value.values())
        for child in value if isinstance(value, list) else ():
            collect(child)

    for entry in transcript.entries if transcript else ():
        if entry.kind is EntryKind.TOOL_RESULT and entry.tool_output.startswith("{"):
            try:
                collect(json.loads(entry.tool_output))
            except ValueError:
                continue  # not an answer of the connector, or a cut one
    return {
        key: {**row, "provider": str(config.get("connector")), "kind": profile.kind}
        for key, row in profile.rows_of(answered).items()
    }


async def read_batch(
    path: Path, source_id: str, returned: Mapping[str, Mapping[str, str]] = MappingProxyType({})
) -> list[MessageItem | ReactionItem]:
    """The worker's batch as items: each row lifted the way the write route lifts one, so a message
    keeps the identity it had when the worker recorded it itself. No batch is nothing read.
    ``returned``: what the connector said of a message, by its id, over what the worker wrote."""
    from flow_sdk.ingest.ingestor import lift_page  # noqa: PLC0415
    from flow_sdk.schema.data_spec.source_item_spec import SourceItemSpec  # noqa: PLC0415

    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SourceError.transient("bad_batch", f"the batch at {path} could not be read: {exc}") from exc
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("not a JSON list")
        specs = [
            SourceItemSpec.model_validate(
                {**row, **returned.get(str(row.get("external_id")), {}), "data_source_id": source_id}
            )
            for row in rows
        ]
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceError.transient("bad_batch", f"the worker's batch is not valid: {exc}") from exc
    return [
        (ReactionItem if isinstance(spec.data, ReactionData) else MessageItem)(origin=spec.origin, data=spec.data)
        for spec in await lift_page(specs)
    ]


def send_result_from(receipt: dict) -> dict:
    """A send receipt, confirmed. Every failure is CONFIG health: no error, no send and no draft is
    ambiguous, and ambiguity must never read as success."""
    reported = receipt.get("error")
    # A confirmed send whose copy could not be written is still sent: an error here would invite a re-send.
    if reported and not receipt.get("sent"):
        code = LaunchErrorCode.NOT_AUTHENTICATED if str(reported) in PERSON_FIXES else LaunchErrorCode.UNKNOWN
        raise LaunchError.config(code, PERSON_FIXES.get(str(reported), str(reported)), "")
    drafted = bool(receipt.get("drafted"))
    if not receipt.get("sent") and not drafted:
        raise LaunchError.config(
            LaunchErrorCode.UNKNOWN, "the worker returned a receipt that confirms neither a send nor a draft", ""
        )
    return {
        "external_id": str(receipt.get("external_id") or receipt.get("draft_id") or ""),
        "drafted": drafted,
        # The sent copy, as the reader will see it (``read_batch``); a draft has reached nobody and has none.
        "item": None if drafted else receipt.get("item"),
    }


__all__ = [
    "BATCH_FILENAME",
    "RECEIPT_FILENAME",
    "SEND_RECEIPT_FILENAME",
    "HarnessWorker",
    "accepted_fields",
    "fetch_instruction",
    "read_batch",
    "read_receipt",
    "returned_rows",
    "send_instruction",
    "send_result_from",
]
