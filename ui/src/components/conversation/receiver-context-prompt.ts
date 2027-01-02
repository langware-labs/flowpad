import { Conversation, dataManager, FlowMessage, Spec, Task, TypeId } from '@sdk';
import { ExpansionRequest } from '@sdk/FlowSync/query';
import { AttachmentType } from '@sdk/entities/flow-message';
import { attachmentSummary } from './useAttachments';
import { buildSharedAndPrivateContextSection } from './prompt-building';

/**
 * What a person who received a task is helped to start with ("Implement plan"): the plan, the conversation, its files
 * and everything it links.
 */
export async function buildReceiverContextPrompt(
  task: Task,
  conversationId: string,
  senderName: string | undefined,
): Promise<string> {
  const conv = await dataManager.getByTypeId<Conversation>(new TypeId(Conversation.type, conversationId));
  const pointers = conv?.conversationMessageIds ?? [];

  const messages = await Promise.all(
    pointers.map((ptr) => dataManager.getByTypeId<FlowMessage>(new TypeId(FlowMessage.type, ptr.id))),
  );

  const formatMsg = (fm: FlowMessage | null) => {
    if (!fm) return null;
    const isSender = fm.sender_id && task.shared_by_id && fm.sender_id === task.shared_by_id;
    const label = isSender ? fm.sender_name || senderName || 'Sender' : fm.sender_name || 'You';
    return `[${label}]: ${fm.text || attachmentSummary(fm)}`;
  };

  const allFiles = messages
    .flatMap((fm) => fm?.attachment ?? [])
    .filter((a) => a.attachment_type === AttachmentType.FILE);
  // No transcript carve-out: a shared session is a normal entity attachment
  // now, so its on-disk path arrives with the other entity paths below rather
  // than as a raw FILE named `conversation.jsonl`.
  const otherFileLines = allFiles.map((a) => {
    const absPath = a.local_path ?? a.data;
    const filename = a.data.split('/').pop() ?? a.data;
    return `- ${filename} (path: ${absPath})`;
  });

  // A shared "plan" is either a Spec(spec_type=plan) or the plan-mode artifact
  // (type='plan'); both carry the body the worker should read. Spec wins.
  const specTypeId = task.firstContextOfType('spec') ?? task.firstContextOfType('plan');
  const spec = specTypeId
    ? await dataManager.getByTypeId<Spec>(specTypeId, new ExpansionRequest({ expand: ['blobs'] })).catch(() => null)
    : null;

  const effectiveSpecType = task.spec_type ?? spec?.spec_type ?? 'plan';
  const isSession = effectiveSpecType === 'session';

  const specTitle = spec?.displayName ?? task.displayName;
  const specContent = spec?.content ?? '';
  const senderLabel = senderName ?? 'Sender';
  const msgLines = messages.map(formatMsg).filter(Boolean).join('\n');

  const parts: string[] = [
    isSession
      ? `Below is a session and conversation that ${senderLabel} sent for assistance: "${specTitle}"`
      : `You received a task from ${senderLabel}: "${specTitle}"`,
    '',
  ];

  if (specContent) {
    parts.push(isSession ? `Session content:\n\n${specContent}` : `Here is the plan:\n\n${specContent}`);
  } else {
    parts.push(`Task: ${task.displayName}`);
  }

  if (msgLines) {
    parts.push('', 'Conversation between the two users:', msgLines);
  }
  if (otherFileLines.length > 0) {
    parts.push('', 'Other attachments:', ...otherFileLines);
  }

  // Local on-disk paths for every Flowpad entity referenced in this
  // conversation (what arrived on the FlowMessages and the Task). Same `<recordsRoot>/<type>/<type>-@<id>/metadata.json`
  // convention Approve & Execute uses; the shared helper handles dedupe
  // and the recordsRoot fallback.
  const sharedTypeIds = new Map<string, TypeId>();
  const addShared = (t: TypeId | null | undefined) => {
    if (!t) return;
    const key = t.toString();
    if (!sharedTypeIds.has(key)) sharedTypeIds.set(key, t);
  };
  for (const fm of messages) {
    if (!fm) continue;
    for (const t of fm.sharedContextEntities ?? []) addShared(t);
  }
  for (const t of task.sharedContextEntities ?? []) addShared(t);
  const ctxSection = buildSharedAndPrivateContextSection(Array.from(sharedTypeIds.values()), []);
  if (ctxSection) {
    parts.push('', ctxSection);
  }

  // Closing instruction only fires when an actual Spec is attached — without
  // one there's no "plan" to read or "issue" to triage, so we leave it off
  // and let the user drive the conversation themselves.
  if (spec) {
    parts.push(
      '',
      isSession
        ? 'We are about to assist a user who encountered the following issue. Please read through the above session and conversation carefully and acknowledge you have everything you need.'
        : 'Please read through the above spec/plan and the conversation carefully to get oriented. Do NOT make any changes yet — review it and tell the user what you understand, then wait for their go-ahead before doing anything.',
    );
  }
  return parts.join('\n');
}
