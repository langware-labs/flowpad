/** Conversation id -> the machine (compute_node id) it drives. A conversation never changes its machine. */
const machineOfConversation = new Map<string, string>();

/** A machine answered which conversation is its Remote control conversation: kept for every later open. */
export function rememberRemoteControlMachine(conversationId: string, node: string): void {
  machineOfConversation.set(conversationId, node.replace(/^compute_node-/, ''));
}

export function remoteControlMachineOf(conversationId: string | null): string | null {
  return conversationId ? (machineOfConversation.get(conversationId) ?? null) : null;
}
