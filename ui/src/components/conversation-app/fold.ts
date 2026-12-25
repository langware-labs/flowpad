import { APP_FILE, AttachmentType, FlowMessageKind, messageKind, type FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';

/** The kinds that only tell a person something. Every other kind is a card or a line of its own. */
const TELLS: ReadonlySet<string> = new Set([
  FlowMessageKind.USER,
  FlowMessageKind.DIAGNOSIS,
  FlowMessageKind.AUTOMATION_RESULT,
]);

/**
 * Whether an app may have this message drawn folded. Flowpad's say, over the app's: never what the person wrote,
 * what only they see, or what asks them for something (`asks`: a prompt to approve, a form; a prompt, an invite or
 * an app it carries). A diagnosis is written under their id by the machine, so it is not theirs.
 */
export function mayFold(
  fm: FlowMessage,
  selfIds: ReadonlyArray<string | null | undefined>,
  asks: (messageId: string) => boolean,
): boolean {
  const kind = messageKind(fm) || FlowMessageKind.USER;
  if (!TELLS.has(kind) || fm.is_draft || fm.is_private || fm.invite || fm.app || asks(fm.id ?? '')) return false;
  if (kind !== FlowMessageKind.DIAGNOSIS && authoredBy(senderOf(fm), selfIds)) return false;
  return !(fm.attachment ?? []).some(({ attachment_type: type, data }) => {
    const carried = String(data ?? '');
    return type === AttachmentType.PROMPT || carried.startsWith('prompt-') || carried.split('/').pop() === APP_FILE;
  });
}

/** A run of folded messages, drawn as one line where they are. */
export interface FoldedRun<T> {
  folded: T[];
  key: string;
}
export const isFoldedRun = <T>(entry: T | FoldedRun<T>): entry is FoldedRun<T> =>
  typeof entry === 'object' && entry !== null && 'folded' in entry;

/** The feed with every run of folded neighbours drawn as one line, where they are. */
export function foldFeed<T extends { key: string }>(items: readonly T[], folded: (item: T) => boolean): (T | FoldedRun<T>)[] {
  const feed: (T | FoldedRun<T>)[] = [];
  for (const item of items) {
    const last = feed[feed.length - 1];
    if (!folded(item)) feed.push(item);
    else if (last && isFoldedRun(last)) last.folded.push(item);
    else feed.push({ folded: [item], key: `folded:${item.key}` });
  }
  return feed;
}
