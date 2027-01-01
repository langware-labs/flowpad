"""Keep garbage collections short: what stays in memory is not walked again and again.

A full pass walks every object Python tracks, and no thread runs meanwhile. A server that has been up for a
while tracks about a gigabyte: half a second of work about once a minute, and seconds once the machine has moved
that memory to swap. ``gc.freeze`` takes everything alive out of later passes; right after a pass that is
what the pass has just found in use.

A frozen object is still freed when its last reference goes. Only a reference cycle among frozen objects stays
for good, so what the server drops all the time must not be one (``db/tracked_collections.py``), and a freeze
has to be worth the few cycles that are in use at that moment (about 10 KB of running queries).
"""

from __future__ import annotations

import gc
import time

#: CPU time full passes may cost before what is alive is frozen. Not wall time: a busy machine makes any pass long.
BUDGET_S = 0.25

_began = _spent = 0.0


def _on_pass(phase: str, info: dict) -> None:
    global _began, _spent
    if info["generation"] < 2:
        return
    if phase == "start":
        _began = time.thread_time()
        return
    _spent += time.thread_time() - _began
    if _spent > BUDGET_S:
        gc.freeze()
        _spent = 0.0


def start() -> None:
    if _on_pass not in gc.callbacks:
        gc.callbacks.append(_on_pass)


def stop() -> None:
    if _on_pass in gc.callbacks:
        gc.callbacks.remove(_on_pass)
