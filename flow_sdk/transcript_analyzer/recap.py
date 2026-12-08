"""The digest a recap is written from: the END of a session, under a size budget.

``worker_summary_log`` renders a transcript from its start, for search. A recap asks
the opposite question — where does this session stand now — so this walks the entries
backwards and stops at the budget: the cost does not grow with the session's length.
Pure parsing, any worker; the model that reads the digest is the caller's business.
"""

from __future__ import annotations

from flow_sdk.core.compute.declared_value import value_from_reply
from flow_sdk.schema.data_spec.recap_spec import MAX_SUGGESTIONS, RecapSpec, RecapSuggestion

from .entries.todo_update import TodoUpdateEntry
from .entry import EntryKind, TranscriptEntry
from .summary import _SEARCHABLE_KINDS
from .transcript import AgentTranscriptFile

_DEFAULT_MAX_CHARS = 6000
_PART_CHARS = 1200  # one message, plan or command inside the digest


def _head(text: str, limit: int = _PART_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _tail(text: str, limit: int = _PART_CHARS) -> str:
    """The END of a long answer: that is where a worker says what it did and what is left."""
    text = text.strip()
    return text if len(text) <= limit else "…" + text[-limit:]


def _line(entry: TranscriptEntry) -> str:
    kind = entry.kind
    if kind is EntryKind.USER_MESSAGE:
        text = (getattr(entry, "text", "") or "").strip()
        return f"user: {_head(text)}" if text else ""
    if kind is EntryKind.ASSISTANT_MESSAGE:
        text = (getattr(entry, "text", "") or "").strip()
        return f"assistant: {_tail(text)}" if text else ""
    if kind is EntryKind.SHELL_COMMAND:
        code = getattr(entry, "exit_code", None)
        said = "shell" if code is None else f"shell (exit {code})"
        line = f"{said}: {_head(getattr(entry, 'command', '') or '', 200)}"
        error = (getattr(entry, "stderr_preview", "") or "").strip()
        return f"{line}\n  {_head(error, 300)}" if code and error else line
    if kind is EntryKind.TOOL_RESULT or kind is EntryKind.TODO_UPDATE:
        return ""  # a result is folded into its call; the todo list has its own section
    target = getattr(entry, "path", "") or getattr(entry, "tool_name", "") or ""
    return f"{kind.value}: {target}".rstrip(": ")


def _open_todos(entries: list[TranscriptEntry]) -> str:
    last = next((e for e in reversed(entries) if isinstance(e, TodoUpdateEntry)), None)
    if last is None:
        return ""
    waiting = [
        f"- [{item.get('status', 'pending')}] {item.get('content', '')}"
        for item in last.items
        if isinstance(item, dict) and item.get("status") != "completed"
    ]
    return "\n".join(waiting)


def recap_digest(transcript: AgentTranscriptFile, *, max_chars: int = _DEFAULT_MAX_CHARS) -> str:
    """What a recap needs of ``transcript``, in at most about ``max_chars``; ``""`` for an empty one.

    Always there when the session has them: the last thing the user asked, the todo
    items still open, the last plan. The rest of the budget is the most recent
    activity, oldest first.
    """
    entries = transcript.entries
    sections: list[str] = []
    prompts = transcript.prompts
    if prompts:
        sections.append(f"## Last user request\n{_head(prompts[-1].text or '')}")
    todos = _open_todos(entries)
    if todos:
        sections.append(f"## Open todo items\n{_head(todos)}")
    plan = transcript.latest_plan
    plan_text = str(plan.tool_input.get("plan") or "") if plan is not None else ""
    if plan_text.strip():
        sections.append(f"## Last plan\n{_head(plan_text)}")

    left = max_chars - sum(len(s) for s in sections)
    recent: list[str] = []
    for entry in reversed(entries):
        if entry.kind not in _SEARCHABLE_KINDS or entry.is_sidechain:
            continue
        line = _line(entry)
        if not line:
            continue
        if len(line) > left:
            break
        recent.append(line)
        left -= len(line)
    if recent:
        sections.append("## Most recent activity (oldest first)\n" + "\n".join(reversed(recent)))
    return "\n\n".join(sections)


#: The agent that writes a recap (``agentic-assets/agent/recap``): the small model, one reply.
RECAP_AGENT = "recap"


def recap_prompt(digest: str, *, status: str = "", failure: str = "") -> str:
    """The one prompt the recap agent gets: everything travels in it, so there is nothing to open.

    ``status`` is the session's saved status (``waiting.plan``, ``error.crashed``…) and ``failure``
    what stopped it, when something did: a session whose worker never started has no digest at all.
    """
    state = f"<status>{status}</status>\n" if status else ""
    state += f"<failure>\n{failure}\n</failure>\n" if failure else ""
    return (
        "Write the recap of the session whose digest follows.\n\n"
        f"{state}<digest>\n{digest}\n</digest>\n\n"
        'Answer with the JSON object only: {"summary": "...", "suggestions": [{"label": "...", "description": "..."}]}'
    )


def recap_from_reply(reply: str) -> RecapSpec:
    """The recap in the agent's reply; ``ValueError`` when the reply has no summary.

    A suggestion that breaks its limits (a four-word label) is dropped, not the recap:
    the summary line is what the person came for.
    """
    value = value_from_reply(reply)
    if not isinstance(value, dict):
        raise ValueError("the reply is not a recap")
    suggestions = []
    for raw in value.get("suggestions") or []:
        try:
            suggestions.append(RecapSuggestion.model_validate(raw))
        except ValueError:
            continue
    # A pydantic ValidationError is a ValueError.
    return RecapSpec(summary=value.get("summary") or "", suggestions=suggestions[:MAX_SUGGESTIONS])
