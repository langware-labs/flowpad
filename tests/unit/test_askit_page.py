"""askit: the questions value is checked by name, and the page carries the session it answers."""
import importlib.util
import json
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills"
_spec = importlib.util.spec_from_file_location("askit_script", SKILLS / "askit/scripts/askit.py")
askit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(askit)

GOOD = {"title": "Task, process, message", "questions": [
    {"id": "truth", "question": "List or edge?", "why": "Today the list.", "options": ["List", "Edge"], "recommended": "List"},
    {"id": "ticket", "question": "Is a ticket a task?", "options": ["Yes", "No"]}]}


def test_a_good_value_builds_a_page_that_names_its_session():
    assert askit.problems(GOOD) == []
    slug, html = askit.build(GOOD, "0e1f2b2f-f687-43b0-a308-155b4b34f0b0", "triad design")
    assert slug == "task-process-message"
    data = json.loads(html.split("window.ASKIT = ", 1)[1].split(";</script>", 1)[0])
    assert data["session"] == "0e1f2b2f-f687-43b0-a308-155b4b34f0b0" and data["session_name"] == "triad design"
    assert [q["id"] for q in data["questions"]] == ["truth", "ticket"] and "why" not in data["questions"][1]
    assert "window.FlowpadSessionLink" in html and "/*SESSION_LINK*/" not in html
    # the draft follows the questions: the same ones keep their key, changed ones start clean
    assert askit.build(GOOD, "s")[1].count(data["id"]) == 1
    changed = {**GOOD, "questions": [{**GOOD["questions"][0], "options": ["List", "Edge", "Both"]}, GOOD["questions"][1]]}
    assert data["id"] not in askit.build(changed, "s")[1]


def test_each_bad_value_is_refused_by_name():
    def bad(**change):
        first = {**GOOD["questions"][0], **change}
        return " | ".join(askit.problems({**GOOD, "questions": [first, GOOD["questions"][1]]}))

    assert "`title` is missing" in askit.problems({"questions": GOOD["questions"]})[0]
    assert "`questions` is missing or empty" in askit.problems({"title": "t", "questions": []})[0]
    assert "at least two answers" in bad(options=["Only"])
    assert "not one of its options" in bad(recommended="Both")
    assert "ONE option, not a list" in bad(recommended=["List", "Edge"])
    assert "page adds it" in bad(options=["List", "Other"], recommended="List")
    assert "used twice" in bad(id="ticket")
    assert "unknown field" in bad(multi=True)
