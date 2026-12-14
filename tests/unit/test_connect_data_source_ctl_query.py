"""connect-data-source's scripts speak the list contract: paging INSIDE `filter`, next to a `match`.
A top-level `limit` is refused with a FAIL envelope, which the scripts read back as "no rows"."""
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SCRIPTS = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/connect-data-source/scripts"


def test_get_puts_limit_inside_filter_with_a_match(monkeypatch):
    sys.path.insert(0, str(SCRIPTS))
    try:
        import _ctl_common as ctl
    finally:
        sys.path.remove(str(SCRIPTS))
    from flow_sdk.cli.commands import _common

    seen = {}
    monkeypatch.setattr(ctl, "api_base", lambda: "http://x/api/v1")
    monkeypatch.setattr(_common, "local_get", lambda url: seen.setdefault("url", url))
    monkeypatch.setattr(ctl, "envelope", lambda resp: None)

    ctl.get("/graph/source_item", data_source_id="s1", limit=5)
    query = parse_qs(urlsplit(seen["url"]).query)
    assert set(query) == {"filter"}
    assert json.loads(query["filter"][0]) == {"match": {"data_source_id": "s1"}, "limit": 5}
