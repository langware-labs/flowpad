"""A recap: the digest of a transcript's END, the ``session.recap`` limits, and the agent's reply."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.schema.data_spec.recap_spec import RecapSpec
from flow_sdk.transcript_analyzer.entries.todo_update import TodoUpdateEntry
from flow_sdk.transcript_analyzer.recap import recap_digest, recap_from_reply, recap_prompt, timeout_facts
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile

_RESOURCES = Path(__file__).resolve().parent.parent / "resources" / "transcripts"


@pytest.mark.parametrize(
    ("worker", "name", "last_words"),
    [
        ("claude", "claude_with_exit_plan_mode.jsonl", "tool_use: ExitPlanMode"),
        ("codex", "codex_rollout.jsonl", "add a print_hello function."),
        ("opencode", "opencode_stream_tool_use.jsonl", "assistant: DONE"),
    ],
)
def test_the_digest_ends_where_the_session_ends_for_every_worker(worker, name, last_words):
    digest = recap_digest(AgentTranscriptFile(worker, _RESOURCES / name))
    assert digest.endswith(last_words)


def test_a_small_budget_keeps_the_request_the_plan_and_the_latest_activity(claude_jsonl):
    transcript = AgentTranscriptFile("claude", claude_jsonl)
    digest = recap_digest(transcript, max_chars=175)
    assert "## Last user request\nLorem ipsum" in digest
    assert "## Last plan\n# Sample plan" in digest
    recent = digest.split("## Most recent activity (oldest first)\n")[1].splitlines()
    assert recent == ["shell: echo ok", "tool_use: ExitPlanMode"]  # the oldest lines are the ones dropped


def test_only_the_open_items_of_the_last_todo_list_are_kept(claude_jsonl):
    transcript = AgentTranscriptFile("claude", claude_jsonl)
    transcript.entries.append(TodoUpdateEntry(id="todo-1", session_id="s", timestamp="", worker="claude", items=[
        {"content": "write the parser", "status": "completed"},
        {"content": "run the long tier", "status": "in_progress"},
    ]))
    digest = recap_digest(transcript)
    assert "## Open todo items\n- [in_progress] run the long tier" in digest
    assert "write the parser" not in digest


def test_a_recap_holds_three_suggestions_with_three_word_labels_at_most():
    step = {"label": "Open the PR", "description": "Read the diff before merging."}
    assert len(RecapSpec(summary="Tests pass.", suggestions=[step] * 3).suggestions) == 3
    with pytest.raises(ValidationError):
        RecapSpec(summary="Tests pass.", suggestions=[step] * 4)
    with pytest.raises(ValidationError):
        RecapSpec(summary="Tests pass.", suggestions=[{**step, "label": "Open the pull request"}])


def test_the_prompt_carries_the_digest_and_a_valid_reply_reads_back_as_a_recap():
    assert "<digest>\nuser: ship it\n</digest>" in recap_prompt("user: ship it")
    failed = recap_prompt("", status="error.crashed", failure="Worker exited 1.5s after launch.")
    assert "<status>error.crashed</status>" in failed and "Worker exited 1.5s after launch." in failed
    reply = '''```json
{"summary": "Tests pass; the PR waits for review.",
 "suggestions": [{"label": "Open the PR", "description": "Read the diff before merging."}]}
```'''
    recap = recap_from_reply(reply)
    assert isinstance(recap, RecapSpec)
    assert recap.suggestions[0].label == "Open the PR"


def test_a_suggestion_that_breaks_its_limits_is_dropped_and_the_recap_kept():
    recap = recap_from_reply('{"summary": "Done.", "suggestions": [{"label": "Review rate limit change", "description": "x"},'
                             ' {"label": "Run tests", "description": "Run the unit tests."}]}')
    assert [s.label for s in recap.suggestions] == ["Run tests"]


@pytest.mark.parametrize("reply", ["I could not tell.", '{"summary": ""}'])
def test_a_reply_that_is_not_a_recap_is_refused(reply):
    with pytest.raises(ValueError):
        recap_from_reply(reply)


def test_a_timed_out_turn_gets_its_facts_and_its_verdict_reads_back(tmp_path):
    lines = [
        '{"type":"assistant","timestamp":"2026-12-08T20:29:44Z","message":{"content":[{"type":"tool_use","name":"Bash",'
        '"input":{"command":"pytest","run_in_background":true}}]}}',
        '{"type":"user","timestamp":"2026-12-08T20:29:44Z","message":{"content":[{"type":"tool_result",'
        '"content":"Command running in background with ID: b1"}]}}',
        '{"type":"user","timestamp":"2026-12-08T20:10:55Z","message":{"content":"A session-scoped Stop hook is now active"}}',
    ]
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(lines) + "\n")
    facts = timeout_facts(transcript)
    assert "last tool call: Bash" in facts
    assert "stop hook (goal) holds the turn: yes" in facts
    prompt = recap_prompt("user: run tests", status="error.turn.timeout", timeout=facts)
    assert "<timeout>" in prompt and '"verdict"' in prompt
    assert recap_prompt("x") == recap_prompt("x", timeout="")  # no verdict asked of an ordinary recap

    working = recap_from_reply('{"summary": "Waits on pytest.", "verdict": "working", "extra_minutes": 99}')
    assert (working.verdict, working.extra_minutes) == ("working", 30)
    assert recap_from_reply('{"summary": "Hung.", "verdict": "stuck"}').extra_minutes is None
