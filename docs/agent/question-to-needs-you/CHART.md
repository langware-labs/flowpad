---
id: 39a6ba29-4e90-4423-8ad1-6ee3114e5767
name: question-to-needs-you
description: 'How a worker''s question or plan (AskUserQuestion / ExitPlanMode) reaches
  the Needs you list, as the code does it today. Red path is the gap: a session launched
  without PreToolUse in process_hook_events gets no hook plugin, and Claude keeps
  the pending call out of its transcript, so the status stays working.'
format: sequence
session: 0e38f5fb-42a6-4087-8f20-536cf5656f96
---
Traced on session 0e38f5fb (2026-12-08): the question fired at 12:42:18 per the Claude debug log, the transcript has no AskUserQuestion entry, the process has no process_hook_events, and it never showed in Needs you.
