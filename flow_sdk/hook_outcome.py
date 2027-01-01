"""The answer a hook report brings back to the harness.

Standard library only, outside ``builtin.hooks``: the hook report itself imports it
(``cli/process_hook_report.py``), and importing that package loads the whole entity layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class HookOutcome:
    """What the harness should OBSERVE from a hook handler.

    The pair matters:

    * ``AgentHookResponse`` is semantic and vendor-neutral — what a callback
      decided.
    * ``HookOutcome`` is process-observable and vendor-shaped — how a particular
      harness learns of that decision.

    A hook's answer is not "stdout JSON": measured across the shipped CLIs, each
    harness reads a different combination of the three channels for the same
    semantic. Claude treats exit 2 as a blocking error and feeds the output back
    to the model; codex treats exit 2 as blocking too but reads **stderr** as the
    payload; copilot treats exit 2 as a mere warning unless configured otherwise.
    Only an envelope carrying all three can express that.

    The default is deliberately inert — exit 0, nothing written. Exit 2 is how a
    turn gets BLOCKED on claude and codex, so a non-zero code must always be an
    explicit decision by a vendor renderer, never something that falls out of a
    missing branch.
    """

    exit_code: int = 0
    stdout: Optional[dict[str, Any]] = None
    stderr: str = ""

    @property
    def is_silent(self) -> bool:
        """True when the harness would observe nothing at all."""
        return self.exit_code == 0 and not self.stdout and not self.stderr

    def to_wire(self) -> dict[str, Any]:
        """Serialize for the hook-report response body."""
        return {"exit_code": self.exit_code, "stdout": self.stdout, "stderr": self.stderr}

    @classmethod
    def from_wire(cls, payload: Any) -> "HookOutcome":
        """Parse a wire envelope, falling back to inert on anything malformed.

        The caller is a CLI holding a worker's turn open, so a garbled payload
        must never become a non-zero exit — that would block the turn.
        """
        if not isinstance(payload, dict):
            return cls()
        code = payload.get("exit_code", 0)
        stdout = payload.get("stdout")
        stderr = payload.get("stderr", "")
        return cls(
            exit_code=code if isinstance(code, int) and not isinstance(code, bool) else 0,
            stdout=stdout if isinstance(stdout, dict) else None,
            stderr=stderr if isinstance(stderr, str) else "",
        )


#: Reserved key carrying a :class:`HookOutcome` in the hook-report response body.
HOOK_OUTCOME_KEY = "hook_outcome"
