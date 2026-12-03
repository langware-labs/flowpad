"""The Desktop strip (tabs with no project) keeps at most MAX_DESKTOP_TABS tabs:
opening one more closes the least recently used, never a terminal/agent session."""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin import tab as tab_module
from flow_sdk.builtin.tab import MAX_DESKTOP_TABS, Tab, ensure_tab

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


async def _hide_all() -> None:
    for tab in await Tab.get_all({"visible": True}):
        tab.visible = False
        await tab.save()


async def _open(n: int) -> list[Tab]:
    tabs = []
    for i in range(n):
        tab = await ensure_tab(f"dock/cap-{uuid.uuid4()}", project_id=None)
        tab.last_active_at = 100 + i
        await tab.save()
        tabs.append(tab)
    return tabs


async def _visible_ids() -> set[str]:
    return {t.id for t in await Tab.get_all({"visible": True})}


async def test_opening_past_the_cap_closes_the_least_recently_used() -> None:
    await _hide_all()
    tabs = await _open(MAX_DESKTOP_TABS)
    newest = await ensure_tab(f"dock/cap-{uuid.uuid4()}", project_id=None)
    visible = await _visible_ids()
    assert tabs[0].id not in visible
    assert newest.id in visible and len(visible) == MAX_DESKTOP_TABS


async def test_cap_never_closes_a_session_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    # A real shell row with no live Shell is reaped as an orphan; protect a stand-in type.
    monkeypatch.setattr(tab_module, "_CAP_PROTECTED_TARGET_TYPES", frozenset({"cap_session"}))
    await _hide_all()
    shell = await ensure_tab(f"dock/cap-{uuid.uuid4()}", target_type="cap_session", project_id=None)
    shell.last_active_at = 1
    await shell.save()
    tabs = await _open(MAX_DESKTOP_TABS)
    visible = await _visible_ids()
    assert shell.id in visible and tabs[0].id not in visible
