import { FlowMessage, type Task, TaskKind } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

/**
 * The conversation a task lives in — a help task's, or one made from a message ("Task it") — and, for a
 * help task, the message that asked it. The link is the `conversation-<id>` entry of the task's shared
 * context: it travels with the task, so both sides find the same conversation.
 */
export function useTaskConversation(task: Task | null | undefined): {
  conversationId: string | null;
  message: FlowMessage | null;
} {
  const messageTypeId = (task?.kind === TaskKind.VIBE ? task : null)?.firstContextOfType?.(FlowMessage.type) ?? null;
  const { data: message } = useEntity<FlowMessage>(messageTypeId, { enabled: !!messageTypeId });
  if (!task) return { conversationId: null, message: null };
  return { conversationId: task.conversationId, message: message ?? null };
}
