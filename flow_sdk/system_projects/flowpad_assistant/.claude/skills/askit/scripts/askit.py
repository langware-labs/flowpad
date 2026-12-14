"""askit: turn a list of questions into the one page the person answers.

Usage: "$FLOWPAD_PYTHON" -I askit.py <questions.json> [--out <folder>]

questions.json (kind ``askit.questions``):
    {"title": "...", "slug"?: "...",
     "questions": [{"id": "q1", "question": "...", "why"?: "...", "options": ["A", "B"], "recommended"?: "A"}]}

- Each question is answered by ONE of its options; the page adds "Other" (the person's note is then the answer).
- ``recommended`` is one of the options, word for word. It is marked on the page, never chosen for the person.
- The page names the session it answers: the caller's own agentic process (``FLOWPAD_EXECUTION_SCOPE``), written
  INTO the page. ``--session <id>`` names another one.
- Writes ``<out>/askit-<slug>.html`` (default out: the system temp folder) and prints ``{ok, page, questions}``.
  Show it with ``flow show file <page>``.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
PAGE = SKILL / "askit.html"
SESSION_LINK = SKILL.parent / "flow-js" / "assets" / "session-link.js"
FIELDS = ("id", "question", "why", "options", "recommended")   # a question, as the askit.questions kind declares it


def problems(spec: dict) -> list[str]:
    """Everything wrong with a questions value, each by name; empty when it is good."""
    found = []
    if not isinstance(spec, dict) or not str(spec.get("title") or "").strip():
        found.append("`title` is missing")
    questions = spec.get("questions") if isinstance(spec, dict) else None
    if not isinstance(questions, list) or not questions:
        return [*found, "`questions` is missing or empty"]
    seen: set[str] = set()
    for n, q in enumerate(questions, 1):
        qid = str(q.get("id") or "") if isinstance(q, dict) else ""
        name = f"question {n}" + (f" ({qid})" if qid else "")
        if not isinstance(q, dict):
            found.append(f"{name}: not an object")
            continue
        if not qid:
            found.append(f"{name}: `id` is missing")
        elif qid in seen:
            found.append(f"{name}: the id `{qid}` is used twice")
        seen.add(qid)
        if not str(q.get("question") or "").strip():
            found.append(f"{name}: `question` is missing")
        options = q.get("options")
        if not isinstance(options, list) or len(options) < 2 or not all(isinstance(o, str) and o.strip() for o in options):
            found.append(f"{name}: `options` needs at least two answers to pick from")
            continue
        if len(set(options)) != len(options):
            found.append(f"{name}: an option is listed twice")
        if any(o.strip().lower() == "other" for o in options):
            found.append(f"{name}: drop the `Other` option — the page adds it")
        recommended = q.get("recommended")
        if isinstance(recommended, list):
            found.append(f"{name}: `recommended` is ONE option, not a list")
        elif recommended and recommended not in options:
            found.append(f"{name}: `recommended` ({recommended!r}) is not one of its options")
        unknown = set(q) - set(FIELDS)
        if unknown:
            found.append(f"{name}: unknown field(s) {sorted(unknown)}")
    return found


def caller_session() -> str:
    """The agentic process this script runs in — never a path or the browser tab's context."""
    try:
        scope = json.loads(os.environ["FLOWPAD_EXECUTION_SCOPE"])
        return next(str(s["id"]) for s in scope if s.get("type") == "agentic_process")
    except (KeyError, ValueError, TypeError, AttributeError, StopIteration):
        return ""


def session_name(session: str) -> str:
    try:
        from flow_sdk import local_client as lc  # noqa: PLC0415

        proc = lc.graph_get(f"agentic_process/{session}") or {}
        name = str(proc.get("name") or proc.get("title") or "").strip()
        # A session nobody named carries its first prompt as its name (and a fork inherits it as if pinned):
        # not something to print on the page.
        prompt = (proc.get("naming_state") or {}).get("phase") == "prompt_fallback"
        return name if not prompt and len(name) <= 48 and "/" not in name and "\n" not in name else ""
    except Exception:  # noqa: BLE001 — the name is decoration; the page works without it
        return ""


def build(spec: dict, session: str, name: str = "") -> tuple[str, str]:
    """The page for *spec*, answering *session*: (slug, html)."""
    title = spec["title"].strip()
    slug = spec.get("slug") or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "questions"
    questions = [{k: q[k] for k in FIELDS if q.get(k)} for q in spec["questions"]]
    # The draft's key: the same questions keep their answers across a rebuild; changed questions start clean.
    digest = hashlib.sha256(json.dumps(questions, sort_keys=True).encode()).hexdigest()[:10]
    data = {"id": f"{slug}-{digest}", "slug": slug, "title": title, "session": session, "session_name": name, "questions": questions}
    html = PAGE.read_text()
    html = html.replace("/*ASKIT_DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    html = html.replace("/*SESSION_LINK*/", SESSION_LINK.read_text().replace("</", "<\\/"))
    return slug, html


def main() -> None:
    parser = argparse.ArgumentParser(prog="askit.py", description="Build the askit page for a questions file.")
    parser.add_argument("questions")
    parser.add_argument("--out", default="", help="folder for the page (default: the system temp folder)")
    parser.add_argument("--session", default="", help="the agentic process to answer (default: the caller's)")
    a = parser.parse_args()
    try:
        spec = json.loads(Path(a.questions).read_text())
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": f"cannot read {a.questions}: {exc}"}))
        sys.exit(1)
    found = problems(spec)
    session = a.session or caller_session()
    if not session:
        found.append("no session to answer: run this inside a Flowpad session, or pass --session <agentic process id>")
    if found:
        print(json.dumps({"ok": False, "error": "; ".join(found), "problems": found}))
        sys.exit(1)
    slug, html = build(spec, session, session_name(session))
    folder = Path(a.out or tempfile.gettempdir())
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / f"askit-{slug}.html"
    page.write_text(html)
    print(json.dumps({"ok": True, "page": str(page), "questions": len(spec["questions"]), "session": session}))


if __name__ == "__main__":
    main()
