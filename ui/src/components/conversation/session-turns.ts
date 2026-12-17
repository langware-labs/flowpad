import { AttachmentType, PROMPT_RUN_SUMMARY_TYPE, type FlowMessage, type PromptRunSummary } from '@sdk';
import { attachmentDataString, carriedValue } from '@sdk/entities/flow-message';
import { truncate } from '@src/components/hooks/event-summaries';
import { REPLY_MARKER_TYPE } from './attachment-plumbing';
import {
  PROMPT_FILE_PREFIX,
  isPromptMessage,
  promptAttachmentsOf,
  promptEntityIdOf,
} from './attachment-actions/prompt-attachment';

/** The key a session lifecycle line's carrier marker names its event under
 *  (mirror of ``LIVE_SESSION_EVENT_MARKER_KEY`` in flow_message.py). */
const EVENT_MARKER_KEY = 'live_session_event';

/** The prompt a message carries to the host, or its body when it carries none. */
export function promptTextOf(fm: FlowMessage): string {
  for (const a of promptAttachmentsOf(fm)) {
    if (promptEntityIdOf(a) && a.prompt_preview) return a.prompt_preview;
    const data = attachmentDataString(a);
    if (a.attachment_type === AttachmentType.PROMPT && data && !data.startsWith(PROMPT_FILE_PREFIX)) return data;
  }
  return fm.text ?? '';
}

/** A session reply's text, or null when the message is not a reply. */
export function resultTextOf(fm: FlowMessage): string | null {
  const reply = (fm.attachment ?? []).find(
    (a) => a?.attachment_type === AttachmentType.TYPE_ID && attachmentDataString(a).startsWith(`${REPLY_MARKER_TYPE}-`),
  );
  return reply ? (reply.prompt_preview ?? fm.text ?? '') : null;
}

/** What a session message's carrier says about its turn: the kind it runs (a prompt when it names
 *  none) and, on an answer, a command's exit code (a script: 0 returned, 1 threw). */
export function turnOf(fm: FlowMessage): { kind: string; exitCode: number | null } {
  for (const a of fm.attachment ?? []) {
    if (a?.attachment_type !== AttachmentType.TYPE_ID || !(a.data ?? '').startsWith('remote_worker_session-')) continue;
    try {
      const turn = (JSON.parse(a.prompt_preview ?? '') as { turn?: { kind?: unknown; exit_code?: unknown } })?.turn;
      if (typeof turn?.kind === 'string') {
        return { kind: turn.kind, exitCode: typeof turn.exit_code === 'number' ? turn.exit_code : null };
      }
    } catch {
      // not a marker
    }
  }
  return { kind: 'prompt', exitCode: null };
}

/** A session lifecycle line's event ("approved", "failed", …), or null. */
export function sessionEventOf(fm: FlowMessage): string | null {
  for (const a of fm.attachment ?? []) {
    if (a?.attachment_type !== AttachmentType.TYPE_ID || !(a.data ?? '').startsWith('remote_worker_session-')) continue;
    try {
      const marker = JSON.parse(a.prompt_preview ?? '') as Record<string, unknown>;
      const event = marker?.[EVENT_MARKER_KEY];
      if (typeof event === 'string') return event;
    } catch {
      // not a marker
    }
  }
  return null;
}

/** The session's last prompt, the `failed` line that follows it (if any), and
 *  whether anything — a reply or a failure — answered it. `messages` in time order. */
function lastTurnOf(messages: FlowMessage[]): {
  prompt: FlowMessage | null;
  failedLine: FlowMessage | null;
  answered: boolean;
} {
  let prompt: FlowMessage | null = null;
  let failedLine: FlowMessage | null = null;
  let answered = false;
  for (const fm of messages) {
    if (resultTextOf(fm) !== null) {
      failedLine = null;
      answered = true;
    } else if (sessionEventOf(fm) === 'failed') {
      if (prompt) failedLine = fm;
      answered = true;
    } else if (isPromptMessage(fm)) {
      prompt = fm;
      failedLine = null;
      answered = false;
    }
  }
  return { prompt, failedLine, answered };
}

/**
 * The prompt the host failed to run and nobody has answered since: the session's
 * LAST prompt, when a `failed` line follows it and no reply does — with that line,
 * which is where the session view offers Retry. A retry is a newer prompt, so
 * once one is sent this answers null.
 */
export function failedPromptOf(
  messages: FlowMessage[],
): { message: FlowMessage; text: string; line: FlowMessage } | null {
  const { prompt, failedLine } = lastTurnOf(messages);
  if (!prompt || !failedLine) return null;
  const text = promptTextOf(prompt).trim();
  return text ? { message: prompt, text, line: failedLine } : null;
}

/** The prompt the host is working on: the session's LAST prompt while nothing
 *  answered it — what the session names while it runs. */
export function pendingPromptOf(messages: FlowMessage[]): string | null {
  const { prompt, answered } = lastTurnOf(messages);
  return (prompt && !answered && promptTextOf(prompt).trim()) || null;
}

/** The session's newest reply — with `sent`, the newest one that went out (a held draft is skipped). */
function newestReplyOf(messages: FlowMessage[], sent: boolean): FlowMessage | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const fm = messages[i];
    if (resultTextOf(fm) !== null && !(sent && fm.is_draft)) return fm;
  }
  return null;
}

/** The session's newest answered turn: what was sent and what came back. A held draft is not an answer. An answer
 *  does not say which prompt it is to, and one the host discarded leaves no trace: with several prompts waiting
 *  the prompt is left out ('') rather than guessed. */
export function lastAnsweredTurnOf(messages: FlowMessage[]): { prompt: string; answer: string } | null {
  const waiting: string[] = [];
  let last: { prompt: string; answer: string } | null = null;
  for (const fm of messages) {
    const answer = resultTextOf(fm);
    if (answer !== null) {
      const prompt = waiting.length === 1 ? waiting[0] : '';
      waiting.shift();
      if (!fm.is_draft) last = { prompt, answer: answer.trim() };
    } else if (sessionEventOf(fm) === 'failed') {
      waiting.shift();
    } else if (isPromptMessage(fm)) {
      waiting.push(promptTextOf(fm).trim());
    }
  }
  return last;
}

/** The answer the host SENT back — the newest non-draft reply's text (a held draft is not an update). */
export function sentResultOf(messages: FlowMessage[]): string | null {
  const reply = newestReplyOf(messages, true);
  return reply ? resultTextOf(reply) : null;
}

/** The answer the host holds back — its newest reply while that is still a draft ("Run", review
 *  before sending). Null once it was sent, and on the guest, which never gets a draft. */
export function heldResultOf(messages: FlowMessage[]): string | null {
  const reply = newestReplyOf(messages, false);
  return reply?.is_draft ? resultTextOf(reply) : null;
}

/** What the host's run did, as sent back with its answer. Null for an answer from a host that sends none. */
export function sentRunSummaryOf(messages: FlowMessage[]): PromptRunSummary | null {
  const reply = newestReplyOf(messages, true);
  return carriedValue<PromptRunSummary>(reply?.attachment, PROMPT_RUN_SUMMARY_TYPE)?.value ?? null;
}

/** A prompt as one line: its first line, truncated. */
export function sessionTitle(prompt: string, max = 80): string {
  return truncate(prompt.trim().split('\n')[0] ?? '', max - 1);
}
