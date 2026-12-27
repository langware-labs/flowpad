import type { FlowMessage } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';

/** The message a link is about, and — from a list (`from`: the Stream Inbox) — the page to come `back` to; without it
 *  the way back is the message in its conversation. */
export function messageTagContext(message: FlowMessage, from?: DockPointer | null): Record<string, string> {
  return {
    ...(message.id ? { message: message.id } : {}),
    ...(message.conversation_id ? { conversation: message.conversation_id } : {}),
    ...(from && from.viewType !== ViewType.CONVERSATION ? { back: from.withOption('message_tags', null).toUrl() } : {}),
  };
}

/** A new automation started from this message: its first tag is filled in. */
export function newMessageAutomation(message: FlowMessage, from?: DockPointer | null): DockPointer {
  const tag = message.tags?.[0];
  return DockPointer.forAutomations({ creating: 'message', ...(tag ? { tag } : {}), ...messageTagContext(message, from) });
}

export function tagReturnContext(options?: Record<string, string>): Record<string, string> {
  return Object.fromEntries(['message', 'conversation', 'back', 'origin_tag'].flatMap((key) => options?.[key] ? [[key, options[key]]] : []));
}

/** Explicit return context survives reload and Back without hidden global selection state. */
export function messageTagReturn(options: Record<string, string> | undefined, panel: 'picker' | 'queue'): DockPointer | null {
  if (!options?.message || !options?.conversation) return null;
  const page = options.back
    ? DockPointer.fromUrl(options.back)
    : DockPointer.forConversation(options.conversation, { messageId: options.message });
  return page.withOption('message_tags', `${options.message}:${panel}`);
}

/** The Stream Inbox tag editor, opened from a message so its Try pane is about it. */
export function messageTagEditor(message: FlowMessage, originTag: string, extra: Record<string, string> = {}): DockPointer {
  return DockPointer.forTagGraph(null, {
    carry: { ...messageTagContext(message), origin_tag: originTag, manage: 'stream_inbox', ...extra },
  });
}
