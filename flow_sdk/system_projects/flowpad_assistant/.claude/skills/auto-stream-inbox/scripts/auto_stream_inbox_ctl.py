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


def _message_tags(message: str) -> list[str]:
    return list(_message(message).get("tags") or [])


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
    tags = [t for t in _message_tags(message) if t not in (args.instead, args.tag)] + [args.tag]
    return {"tags": (_call("POST", f"/graph/flow_message/{message}/set-tags", {"tags": tags}) or {}).get("tags")}


def _name_agents(then: dict) -> None:
    """An agent step given by name (``prompt-runner``) is saved by its id, the only form an automation keeps."""
    steps = [then.get("run_agent"), *(op.get("exe_data") for op in (then.get("ops") or {}).values())]
    named = [s for s in steps if s and s.get("agent") and not s["agent"].startswith("agent-")]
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
    return {
        "name": given["name"], "trigger_type": "tag", "tag_pattern": MESSAGE_ARRIVES, "enabled": True,
        "message_tags": given.get("message_tags") or [],
        "gate": {"sentence": given["condition"]} if given.get("condition") else None,
        "tag_scope": given.get("channels") or [],
        "then": given["then"], "report_to": given.get("report_to") or "conversation",
        **({"project_id": given["project_id"]} if given.get("project_id") else {}),
    }


def _check(rule: dict, message: str) -> dict:
    problems = [f["message"] for f in (_call("POST", "/graph/trigger/check_spec", {"spec": rule}) or {}).get("findings") or [] if not f.get("ok")]
    if rule["message_tags"]:
        tags = _message_tags(message)
        if not _settings().get("enabled"):
            problems.append("The classifier is off, so new messages get no tag and this would never run. Use a condition without tags.")
        if not any(t == r or t.startswith(r + ".") for t in tags for r in rule["message_tags"]):
            problems.append(f"The message carries none of its tags ({', '.join(tags) or 'no tags'}).")
    verdict = None
    if rule["gate"]:
        verdict = _call("POST", "/graph/trigger/decide_spec", {"spec": rule, "message_id": message}) or {}
        if not verdict.get("met"):
            problems.append(f"The condition does not catch the message: {verdict.get('unavailable') or verdict.get('reason') or 'no'}")
    return {"works": not problems, "problems": problems, "sure": (verdict or {}).get("confidence")}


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
    from flow_sdk.cli.commands._common import current_process_id  # noqa: PLC0415

    if process := current_process_id():
        _call("POST", f"/graph/agentic_process/{process}/share-context", {"typeid": f"trigger-{trigger}"})


def cmd_create(args) -> dict:
    return _save(args, "POST", "/graph/trigger")


def cmd_update(args) -> dict:
    known = _id(args.id)
    return _save(args, "PUT", f"/graph/trigger/{known}", known)


_MESSAGE = ("--message", {"required": True})
VERBS = {
    "ground": (cmd_ground, [("message", {})]),
    "classify": (cmd_classify, [("message", {})]),
    "define": (cmd_define, [("tag", {}), ("--meaning", {"required": True})]),
    "tag": (cmd_tag, [("message", {}), ("tag", {}), ("--instead", {})]),
    "check": (cmd_check, [("file", {}), _MESSAGE]),
    "create": (cmd_create, [("file", {}), _MESSAGE]),
    "update": (cmd_update, [("id", {}), ("file", {}), _MESSAGE]),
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
