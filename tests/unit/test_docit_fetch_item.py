"""`docit fetch`'s writer: template, placement by source, no asset look-alikes."""

import importlib.util
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "fetch_item", REPO / ".claude/skills/docit/scripts/fetch_item.py"
)
fetch_item = importlib.util.module_from_spec(_spec)
sys.modules["fetch_item"] = fetch_item   # pydantic resolves the annotations through it
# The script loads `.env.local` over the environment at import (it runs standalone, against the
# developer's instance). Inside a test run that would re-target every test collected with it.
_skip_dotenv = os.environ.get("FLOWPAD_SKIP_DOTENV")
os.environ["FLOWPAD_SKIP_DOTENV"] = "true"
try:
    _spec.loader.exec_module(fetch_item)
finally:
    if _skip_dotenv is None:
        del os.environ["FLOWPAD_SKIP_DOTENV"]
    else:
        os.environ["FLOWPAD_SKIP_DOTENV"] = _skip_dotenv


def _run(root: Path, item: dict) -> Path:
    return fetch_item.write_item(root, "demo", fetch_item.FetchInput.model_validate(item))


def _email(attachment: Path, body: str = "Please check the invoice.") -> dict:
    return {
        "title": "Acme invoice dispute", "channel": "email", "provider": "gmail", "ref": "conv-1",
        "participants": ["Ada <ada@x.io>", "Eran"], "occurred": "2026-11-28 → 2026-11-30",
        "messages": [
            {"at": "2026-11-28 09:14", "author": "Ada <ada@x.io>", "body": body, "files": [str(attachment)]},
            {"at": "2026-11-28 11:02", "author": "Eran", "body": "Looking."},
        ],
    }


def test_email_renders_the_template_and_copies_the_attachment(tmp_path):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    folder = _run(tmp_path / "notes", _email(pdf))

    assert folder == tmp_path / "notes/demo/email/2026-11-28-acme-invoice-dispute"
    assert (folder / "invoice.pdf").read_bytes() == b"%PDF-1.4"
    md = (folder / "item.md").read_text()
    header = fetch_item._read_header(folder / "item.md")
    assert header["channel"] == "email" and header["source_ref"] == "conv-1"
    assert "id" not in header
    for part in ("# Acme invoice dispute", "**Channel:** email", "## Conversation",
                 "### 2026-11-28 09:14 — Ada <ada@x.io>", "📎 [invoice.pdf](invoice.pdf)",
                 "## Files", "| [invoice.pdf](invoice.pdf) | attachment of message 1 | 8 |"):
        assert part in md


def test_refetch_of_the_same_source_updates_its_folder(tmp_path):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"x")
    first = _run(tmp_path / "notes", _email(pdf))
    again = _email(pdf, body="Updated body.")
    again["title"] = "Renamed thread"
    second = _run(tmp_path / "notes", again)

    assert second == first
    assert "Updated body." in (first / "item.md").read_text()
    assert len(list((tmp_path / "notes/demo/email").iterdir())) == 1


def test_chart_never_copies_its_marker_and_raw_folders_are_hand_kept(tmp_path):
    chart = tmp_path / "flow-chart"
    (chart / "assets").mkdir(parents=True)
    (chart / "CHART.md").write_text("---\nid: 11111111-1111-4111-8111-111111111111\n---\n# Flow\n")
    (chart / "chart.json").write_text("{}")
    (chart / "assets/logo.svg").write_text("<svg/>")
    note = tmp_path / "notes.md"
    note.write_text("---\nid: 22222222-2222-4222-8222-222222222222\ntitle: n\n---\nbody\n")

    folder = _run(tmp_path / "notes", {
        "title": "Flow", "channel": "chart", "provider": "chartit", "ref": str(chart),
        "content": "A sends B", "files": [{"path": str(chart / "CHART.md")}, {"path": str(chart)},
                                          {"path": str(note)}],
    })

    assert not list(folder.rglob("CHART.md"))
    assert (folder / "flow-chart/chart.json").exists()
    assert "manual: true" in (folder / "flow-chart/assets/index.md").read_text()
    assert "id:" not in (folder / "notes.md").read_text()
    md = (folder / "item.md").read_text()
    assert "## Content\n\nA sends B" in md and "## Conversation" not in md
    assert json.loads((folder / "flow-chart/chart.json").read_text()) == {}
