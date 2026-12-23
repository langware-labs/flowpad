"""`flow tab close` closes the calling session's OWN tab, and nothing else."""

from typer.testing import CliRunner

from flow_sdk.cli.commands import _common, tab_cmd

ME = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
# `list_all` answers visible tabs only.
TABS = [
    {"id": "t-other", "target_type": "agentic_process", "target_id": OTHER, "visible": True},
    {"id": "t-shown", "target_type": "markdown", "target_id": ME, "visible": True},
    {"id": "t-me", "target_type": "agentic_process", "target_id": ME, "visible": True},
]


def _run(monkeypatch, process_id, tabs, asked="close yourself"):
    posted = []
    monkeypatch.setattr(_common, "current_process_id", lambda: process_id)
    monkeypatch.setattr(tab_cmd, "discover_port", lambda: 1)
    monkeypatch.setattr(tab_cmd, "get_graph_json", lambda url, **_: {"tabs": tabs})
    def post(url, payload, **_):
        posted.append((url, payload))
        return {"running": [{"tab_id": "t-me", "generation": "own"}, {"tab_id": "t-child", "generation": "other"}]}

    monkeypatch.setattr(tab_cmd, "post_graph_json", post)
    result = CliRunner().invoke(tab_cmd.tab_app, ["--asked", asked])  # one command: the group IS it
    return result, posted


def test_closes_only_its_own_process_tab(monkeypatch):
    result, posted = _run(monkeypatch, ME, TABS)
    assert result.exit_code == 0, result.output
    assert posted == [
        ("http://127.0.0.1:1/api/v1/graph/tab/close_preview", {"tab_ids": ["t-me"]}),
        ("http://127.0.0.1:1/api/v1/graph/tab/t-me/close", {"disposition": "stop", "confirmed": {"t-me": "own"}}),
    ]


def test_outside_a_session_refuses(monkeypatch):
    result, posted = _run(monkeypatch, None, TABS)
    assert result.exit_code == 2
    assert posted == []


def test_session_without_a_tab_is_not_found(monkeypatch):
    result, posted = _run(monkeypatch, ME, TABS[:2])
    assert result.exit_code == 4
    assert posted == []


def test_without_the_users_words_refuses(monkeypatch):
    result, posted = _run(monkeypatch, ME, TABS, asked="  ")
    assert result.exit_code == 2
    assert posted == []
