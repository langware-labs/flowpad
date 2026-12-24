"""auto-stream-inbox mechanics: one message and its tag, and the automation made from it.

Run with the worker's own interpreter -- ``"$FLOWPAD_PYTHON" <skill>/scripts/auto_stream_inbox_ctl.py <verb> ...``.
Every call goes to THIS instance's backend through the ``flow`` CLI's gate-safe transport.
Output: one JSON object, ``{"ok": true, ...}`` or ``{"ok": false, "error": ...}`` with exit 1.

  ground MESSAGE                     the message's tags, whether its sender is untrusted, the tag tree, whether
                                     the classifier is on, and the automations already on messages
  classify MESSAGE                   where the classifier would put the message today. Writes nothing
  define TAG --meaning TEXT          add TAG to the tree, or rewrite what it means
  tag MESSAGE TAG [--instead OLD]    put TAG on the message (in place of OLD); its other tags stay
  check FILE --message MESSAGE       would the automation in FILE work, and would it catch MESSAGE? Writes nothing
  create FILE --message MESSAGE      check it, then save it, switched on
  update ID FILE --message MESSAGE   check it, then change the automation ID to it

Beside an automation a person has open (its page's helper): they save, so define, tag, create and update refuse.

  form                               the form on their screen, unsaved edits included; the saved automation; what is
                                     missing or wrong in it; its last runs, with their errors
  run RUN                            one of those runs, step by step
  decide [--message MESSAGE]         would the form catch MESSAGE (default: the one they came from), and why
  propose FILE                       put FILE's fields in the form: only those change, and nothing is saved
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

#: Every message that arrives, on any channel or Flowpad conversation.
MESSAGE_ARRIVES = "stream_inbox.*.message.projected"


def _call(method: str, path: str, body: Any = None) -> Any:
    from flow_sdk.cli.commands._common import bad_response_message, discover_port, local_request  # noqa: PLC0415

    resp = local_request(method, f"http://127.0.0.1:{discover_port()}/api/v1{path}", json=body, timeout=60)
    try:
        envelope = resp.json() or {}
    except ValueError:
        raise RuntimeError(bad_response_message(resp)) from None
    if resp.status_code >= 400 or str(envelope.get("status")).lower() == "fail":
        raise RuntimeError(f"HTTP {resp.status_code}: {envelope.get('message') or resp.reason}")
    return envelope.get("data")


def _id(ref: str) -> str:
    """A message or an automation: ``<type>/<id>``, ``<type>-<id>`` or the bare id."""
    for prefix in ("flow_message", "trigger"):
        ref = ref.removeprefix(f"{prefix}/").removeprefix(f"{prefix}-")
    return ref


def _settings() -> dict:
    return _call("GET", "/graph/flow_message/classification-settings") or {}


def _root(settings: dict) -> str:
    return settings.get("root") or "stream_inbox"


def _tags() -> list[dict]:
    return [t for t in _call("GET", "/graph/tag") or [] if not t.get("deprecated") and not t.get("system")]


def _message(message: str) -> dict:
    return _call("GET", f"/graph/flow_message/{message}") or {}


def cmd_ground(args) -> dict:
    settings = _settings()
    root = _root(settings)
    rules = [r for r in _call("GET", "/graph/trigger") or [] if r.get("tag_pattern") == MESSAGE_ARRIVES and (r.get("then") or r.get("message_tags"))]
    message = _message(_id(args.message))
    return {
        "message_tags": list(message.get("tags") or []),
        "sender_untrusted": (message.get("message_processing") or {}).get("classification") == "blocked",
        "classifier_on": bool(settings.get("enabled")),
        "root": root,
        "tree": sorted(({"name": t["name"], "meaning": t.get("description") or ""} for t in _tags()
                        if str(t.get("name", "")).startswith(root + ".")), key=lambda t: t["name"]),
        "automations": [{"id": r["id"], "name": r.get("name"), "on": bool(r.get("enabled")), "message_tags": r.get("message_tags") or [],
                         "condition": (r.get("gate") or {}).get("sentence"), "channels": r.get("tag_scope") or [], "then": r.get("then")}
                        for r in rules],
    }


def cmd_classify(args) -> dict:
    answer = _call("POST", f"/graph/flow_message/{_id(args.message)}/classify", {}) or {}
    return {k: v for k, v in answer.items() if k != "run"}


def cmd_define(args) -> dict:
    root = _root(_settings())
    if not args.tag.startswith(root + "."):
        raise ValueError(f"{args.tag} is outside the tag tree: name it {root}.<something>")
    known = next((t for t in _tags() if t.get("name") == args.tag), None)
    fields = {"name": args.tag, "description": args.meaning, "stream_inbox": True}
    row = _call("PUT", f"/graph/tag/{known['id']}", fields) if known else _call("POST", "/graph/tag", fields)
    return {"tag": args.tag, "id": (row or {}).get("id"), "existed": bool(known)}


def cmd_tag(args) -> dict:
    message = _id(args.message)
    tags = [t for t in _message(message).get("tags") or [] if t not in (args.instead, args.tag)] + [args.tag]
    return {"tags": (_call("POST", f"/graph/flow_message/{message}/set-tags", {"tags": tags}) or {}).get("tags")}


def _name_agents(then: dict, *, keep: tuple[str, ...] = ()) -> None:
    """An agent step given by name (``prompt-runner``) is saved by its id. ``keep``: names left as they are."""
    steps = [then.get("run_agent"), *(op.get("exe_data") for op in (then.get("ops") or {}).values())]
    named = [s for s in steps if s and s.get("agent") and not s["agent"].startswith("agent-") and s["agent"] not in keep]
    if not named:
        return
    ids = {a.get("name"): a["id"] for a in _call("GET", "/graph/agent") or []}
    for step in named:
        if step["agent"] not in ids:
            raise ValueError(f"no agent is named {step['agent']}")
        step["agent"] = f"agent-{ids[step['agent']]}"


def _rule(path: str) -> dict:
    """The automation as its row takes it: FILE's fields over what every message automation shares."""
    given = json.loads(Path(path).read_text(encoding="utf-8"))
    unknown = set(given) - {"name", "message_tags", "condition", "channels", "then", "project_id", "report_to"}
    if unknown:
        raise ValueError(f"not a field of a message automation: {', '.join(sorted(unknown))}")
    if not given.get("message_tags") and not given.get("condition"):
        raise ValueError("say what it catches: message_tags, a condition, or both")
    if not given.get("name") or not given.get("then"):
        raise ValueError("an automation needs a name and a then")
    _name_agents(given["then"])
    return _row(given)


def _row(form: dict) -> dict:
    """The automation's row from its fields as a person names them."""
    return {
        "name": form.get("name") or "Untitled automation", "trigger_type": "tag", "tag_pattern": MESSAGE_ARRIVES, "enabled": True,
        "message_tags": form.get("message_tags") or [],
        "gate": {"sentence": form["condition"]} if form.get("condition") else None,
        "tag_scope": form.get("channels") or [],
        "then": form.get("then"), "report_to": form.get("report_to") or "conversation",
        **({"project_id": form["project_id"]} if form.get("project_id") else {}),
    }


def _form_of(row: dict) -> dict:
    """The other way: a saved automation as the form shows it."""
    return {"name": row.get("name"), "message_tags": row.get("message_tags") or [], "condition": (row.get("gate") or {}).get("sentence") or "",
            "channels": row.get("tag_scope") or [], "then": row.get("then"), "report_to": row.get("report_to") or "conversation"}


def _findings(rule: dict) -> list[dict]:
    """What Check finds wrong in it: ``{area, message}``; ``area`` is ``if``, ``then``, ``when``, ``decider``."""
    return [f for f in (_call("POST", "/graph/trigger/check_spec", {"spec": rule}) or {}).get("findings") or [] if not f.get("ok")]


def _check(rule: dict, message: str) -> dict:
    caught = _caught(rule, message)
    problems = [f["message"] for f in _findings(rule)] + caught["problems"]
    return {"works": not problems, "problems": problems, "sure": caught["sure"]}


def _caught(rule: dict, message: str) -> dict:
    """Would it run on ``message``: what stands in the way (its channel, its tags, the condition: the app's own
    test) and whether new messages get tags at all. Runs nothing."""
    problems = []
    if rule["message_tags"] and not _settings().get("enabled"):
        problems.append("The classifier is off, so new messages get no tag and this would never run. Use a condition without tags.")
    verdict = _call("POST", "/graph/trigger/decide_spec", {"spec": rule, "message_id": message}) or {}
    if not verdict.get("met"):
        why = verdict.get("unavailable") or verdict.get("reason") or verdict.get("detail") or "no"
        problems.append(f"It does not catch the message: {why}")
    return {"problems": problems, "sure": verdict.get("confidence")}


def cmd_check(args) -> dict:
    return _check(_rule(args.file), _id(args.message))


def _save(args, method: str, path: str, known: str | None = None) -> dict:
    rule = _rule(args.file)
    checked = _check(rule, _id(args.message))
    if not checked["works"]:
        raise ValueError("not saved: " + " ".join(checked["problems"]))
    row = _call(method, path, rule) or {}
    trigger = known or row["id"]
    _link(trigger)
    return {"id": trigger, "name": rule["name"], "on": True}


def _link(trigger: str) -> None:
    """Put the automation in this session's context: the message's chip reads "ready" from it."""
    if process := _session():
        _call("POST", f"/graph/agentic_process/{process}/share-context", {"typeid": f"trigger-{trigger}"})


def cmd_create(args) -> dict:
    return _save(args, "POST", "/graph/trigger")


def cmd_update(args) -> dict:
    known = _id(args.id)
    return _save(args, "PUT", f"/graph/trigger/{known}", known)


def _session() -> str:
    from flow_sdk.cli.commands._common import current_process_id  # noqa: PLC0415

    return current_process_id() or ""


def _proposed() -> dict | None:
    """What was proposed for the form beside this session (``form``, ``at``, ``version``); None = beside no form."""
    process = _session()
    return ((_call("GET", f"/graph/agentic_process/{process}") or {}).get("context_data") or {}).get("automation_form") if process else None


def _page() -> dict:
    """What the automation page last said about itself: ``automation``, ``form``, ``unsaved``, ``message``, …"""
    process = _session()
    data = (_call("GET", f"/graph/agentic_process/{process}/display-context") or {}).get("data") if process else None
    if not data or "form" not in data:
        raise ValueError("no automation is open beside this session")
    # The page takes a proposal a moment after it is made. Until it says so (``took``), the form is both.
    proposed, took = _proposed() or {}, data.pop("took", 0)
    new = {f: v for f, v in (proposed.get("form") or {}).items() if (proposed.get("at") or {}).get(f, 0) > took}
    return {**data, "form": {**data["form"], **new}, "unsaved": sorted({*(data.get("unsaved") or []), *new})}


def _person_saves(fn):
    """A verb that writes. Beside an open automation the person presses Save, so there it refuses."""
    def verb(args) -> dict:
        if _proposed() is not None:
            raise ValueError("not here: the person has this automation open and saves it themselves. "
                             "Use propose, then tell them to press Save.")
        return fn(args)
    return verb


def cmd_form(_args) -> dict:
    page = _page()
    known = (page.get("automation") or {}).get("id")
    saved = _call("GET", f"/graph/trigger/{known}") if known else None
    runs = _call("GET", f"/graph/trigger/runs?trigger_id={known}&limit=5&include_declined=true") if known else []
    kept = ("id", "ts", "status", "is_test", "why", "reason_code", "error", "subject_id", "agentic_process_id")
    return {
        **page,
        "saved": saved and {**_form_of(saved), "on": bool(saved.get("enabled"))},
        "problems": [f["message"] for f in _findings(_row(page["form"]))],
        "last_runs": [{**{k: r[k] for k in kept if r.get(k)}, **({"decision": r["decision"].get("reason")} if r.get("decision") else {})}
                      for r in runs or []],
    }


def cmd_run(args) -> dict:
    return {"run": _call("GET", f"/graph/trigger/run?id={args.run}")}


def cmd_decide(args) -> dict:
    page = _page()
    message = _id(args.message or page.get("message") or "")
    if not message:
        raise ValueError("say which message: --message flow_message/<id>")
    caught = _caught(_row(page["form"]), message)
    return {"message": message, "would_run": not caught["problems"], "why_not": caught["problems"], "sure": caught["sure"]}


def cmd_propose(args) -> dict:
    page = _page()
    given = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if given.get("then"):
        _name_agents(given["then"], keep=("prompt-runner",))   # the form's own "Prompt" step
    found = _findings(_row({**page["form"], **given}))
    about = {area for field, area in (("then", "then"), ("condition", "if")) if given.get(field)}
    if broken := [f["message"] for f in found if f["area"] in about]:
        raise ValueError("not put in the form: " + " ".join(broken))
    _call("POST", "/graph/trigger/propose", {"process_id": _session(), "form": given})
    return {"in_the_form": sorted(given), "saved": False, "problems": [f["message"] for f in found]}


_MESSAGE = ("--message", {"required": True})
VERBS = {
    "ground": (cmd_ground, [("message", {})]),
    "classify": (cmd_classify, [("message", {})]),
    "define": (_person_saves(cmd_define), [("tag", {}), ("--meaning", {"required": True})]),
    "tag": (_person_saves(cmd_tag), [("message", {}), ("tag", {}), ("--instead", {})]),
    "check": (cmd_check, [("file", {}), _MESSAGE]),
    "create": (_person_saves(cmd_create), [("file", {}), _MESSAGE]),
    "update": (_person_saves(cmd_update), [("id", {}), ("file", {}), _MESSAGE]),
    "form": (cmd_form, []),
    "run": (cmd_run, [("run", {})]),
    "decide": (cmd_decide, [("--message", {})]),
    "propose": (cmd_propose, [("file", {})]),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subs = parser.add_subparsers(dest="verb", required=True)
    for name, (_fn, params) in VERBS.items():
        sub = subs.add_parser(name)
        for flag, kwargs in params:
            sub.add_argument(flag, **kwargs)
    args = parser.parse_args(argv)
    try:
        payload = VERBS[args.verb][0](args)
    except Exception as exc:  # noqa: BLE001 -- the contract is one JSON object, always
        print(json.dumps({"ok": False, "error_code": type(exc).__name__, "error": str(exc)}))  # noqa: T201
        return 1
    print(json.dumps({"ok": True, **payload}, default=str, ensure_ascii=False))  # noqa: T201 -- the contract IS stdout
    return 0


if __name__ == "__main__":
    sys.exit(main())
