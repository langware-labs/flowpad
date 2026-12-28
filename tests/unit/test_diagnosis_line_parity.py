"""The words a help request ends with while its diagnosis is coming are written by Python and read back by the UI.

``ask_for_help_action.py`` writes ``Diagnosis: on its way``; the UI replaces that line with what the diagnosis found
once it arrived as a message of its own (``withDiagnosisFound`` in ``flow-message.ts``). No codegen links the two:
if the wording drifts, tickets go back to saying "on its way" after the diagnosis came, and nothing fails.

# do not increase timeout without approval
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from flow_sdk.app.actions.ask_for_help_action import DIAGNOSIS_LINE, diagnosis_line

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

_TS_FILE = Path(__file__).resolve().parents[2] / "ts_sdk" / "src" / "entities" / "flow-message.ts"


def _ts(pattern: str) -> str:
    match = re.search(pattern, _TS_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"{pattern} not found in {_TS_FILE}"
    return match.group(1)


def test_the_ui_reads_the_pending_line_the_backend_writes():
    on_its_way = _ts(r"^export const DIAGNOSIS_ON_ITS_WAY = '([^']+)';")
    pending = _ts(r"^const DIAGNOSIS_PENDING = `([^`]+)`;").replace("${DIAGNOSIS_ON_ITS_WAY}", on_its_way)
    assert pending == diagnosis_line(diagnosing=True, attached=False)
    assert pending.startswith(DIAGNOSIS_LINE)
