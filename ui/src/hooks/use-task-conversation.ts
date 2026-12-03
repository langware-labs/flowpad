import { Conversation, FlowMessage, isTypeId, type Task, TaskKind, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

/**
 * The conversation a help task (`kind: vibe`) was asked in, and the message that asked it. Any other
 * task has neither.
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
  const help = task?.kind === TaskKind.VIBE ? task : null;
  const messageTypeId = help?.firstContextOfType?.(FlowMessage.type) ?? null;
  const { data: message } = useEntity<FlowMessage>(messageTypeId, { enabled: !!messageTypeId });
  if (!help) return { conversationId: null, message: null };
  const parent = isTypeId(help.parent_type_id) ? new TypeId(help.parent_type_id as string) : null;
  const conversationId =
    help.origin_conversation ||
    (parent?.type === Conversation.type ? parent.id : null) ||
    help.firstContextOfType?.(Conversation.type)?.id ||
    message?.conversation_id ||
    null;
  return { conversationId, message: message ?? null };
}
