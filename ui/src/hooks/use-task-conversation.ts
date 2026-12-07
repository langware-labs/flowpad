import { Conversation, FlowMessage, isTypeId, type Task, TaskKind, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

/** The conversation a task names by itself: its local link, its parent, or its shared context. */
export function taskConversationId(task: Task): string | null {
  const parent = isTypeId(task.parent_type_id) ? new TypeId(task.parent_type_id as string) : null;
  return (
    task.origin_conversation ||
    (parent?.type === Conversation.type ? parent.id : null) ||
    task.firstContextOfType?.(Conversation.type)?.id ||
    null
  );
}

/**
 * The conversation a task lives in — a help task's, or one made from a message ("Task it") — and, for a
 * help task, the message that asked it. The link travels between machines as `conversation-<id>` in the
 * task's shared context (the backend's `Task.sync_conversation_link`), so both sides find the same one.
 *
 * The asker's task names the conversation itself (`origin_conversation`, a private field that never
 * leaves that machine; the hub also echoes the task back as the conversation's child, and a shared
 * task carries the conversation in its context). The helper's received copy has none of those: what
 * travels with it is the request's message, in its shared context — and the message knows its
 * conversation. So the message is read on both sides, and settles the conversation where nothing
 * nearer does.
 */
export function useTaskConversation(task: Task | null | undefined): {
  conversationId: string | null;
  message: FlowMessage | null;
} {
  const messageTypeId = (task?.kind === TaskKind.VIBE ? task : null)?.firstContextOfType?.(FlowMessage.type) ?? null;
  const { data: message } = useEntity<FlowMessage>(messageTypeId, { enabled: !!messageTypeId });
  if (!task) return { conversationId: null, message: null };
  const conversationId = taskConversationId(task) || message?.conversation_id || null;
  return { conversationId, message: message ?? null };
}
