"""Claude's launch screens and auth refusals — the driver's ``launch_screen`` hook (ANSI-stripped text)."""

from __future__ import annotations

import asyncio
import re

_PROMPT = re.compile(
    r"(Yes, I trust this folder|Is this a (?:project|directory) you created or one you trust)"
    r"|(running in Bypass Permissions mode)"
    r"|(Choose the text style that looks best|Select login method|Press Enter to continue)"
    r"|(Make auto mode your default permission mode|No, keep bypass permissions)"
    r'|(❯ (?:Try "|─{3,}))'
)
_CODES = ("folder_not_trusted", "bypass_warning", "first_run_setup", "auto_mode_nudge", "ready")
# Headless only: a stderr line or an error result's text. Never TUI screen text — that is the transcript.
_AUTH = re.compile(r'(?:API error \(attempt \d+/\d+\): |API Error: )(40[13])\b(?:.*?"message":"([^"]*)"|([^·\n{]*))|(Not logged in)')


def classify(text: str) -> str | None:  # the latest prompt on screen, ``ready`` for the composer
    last = None
    for last in _PROMPT.finditer(re.sub(r"\s+", " ", text)):
        pass
    return last and _CODES[last.lastindex - 1]


def classify_auth(item: str | dict) -> tuple[str, str] | None:  # headless stream event or stderr line
    if isinstance(item, dict):
        status = item.get("error_status") or item.get("status")
        if item.get("subtype") in ("api_retry", "api_error") and status in (401, 403):
            return "key_rejected", f"{status} {item.get('error') or ''}".strip()
        item = str(item.get("result") or "") if item.get("type") == "result" and item.get("is_error") else ""
    if m := _AUTH.search(item):
        return ("signed_out", item.strip()[:200]) if m.group(4) else ("key_rejected", f"{m.group(1)} {(m.group(2) or m.group(3) or '').strip()}".strip())
    return None


def trust_prompt_folder(text: str) -> str | None:
    # The workspace prompt says "Accessing workspace:", the --add-dir one (Claude 2.1.326+) "Adding a new directory:".
    found = re.findall(r"(?:Accessing workspace|Adding a new directory):\s*\n\s*(\S[^\n]*)", text)
    return found[-1].strip() if found else None


async def auto_dismiss(shell, verdict: str) -> bool:
    """Dismiss non-blocking Claude CLI informational prompts that stall interactive PTY input."""
    if verdict != "auto_mode_nudge":
        return False
    # Option 1 ("Yes, set auto mode...") is highlighted by default; Down + Enter selects
    # option 2 ("No, keep bypass permissions") and records hasSeenAutoDefaultNudge.
    try:
        await shell.write_raw(b"\x1b[B")
        await asyncio.sleep(0.15)
        await shell.write_raw(b"\r")
    except Exception:
        return False
    return True


async def apply_launch_fix(fix: str, folder: str | None) -> None:
    from flow_sdk.fs_store.operations.claude_settings import write_claude_flags  # noqa: PLC0415

    await asyncio.to_thread(write_claude_flags, trust_folders=[folder] if fix == "trust_folder" and folder else [],
                            onboarding=fix == "finish_setup", bypass=fix == "accept_bypass")

