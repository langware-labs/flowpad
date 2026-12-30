import { Trans } from '@lingui/react/macro';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';
import type { IActionSpec } from '@sdk/models/ChannelSpec';
import type { AppAction } from '@sdk/apps/conversation-app';
import { ActionButtons } from '@src/components/action-buttons/ActionButtons';
import type { ConversationAppView } from '@src/components/conversation-app/useConversationApp';
import { formatTimeAgo } from '@src/utils/format-time-ago';

/** Whether an action is offered in this state of the conversation (`when` defaults to open). */
const offered = (action: IActionSpec, ended: boolean) =>
  (action.when ?? 'open') === 'any' || (action.when ?? 'open') === (ended ? 'ended' : 'open');

const sentAt = (m: FlowMessage) => new Date(m.sent_at ?? m.created_date ?? 0).getTime();

/** The newest MARKED message this account wrote — what an action's `done_mark` reads. A plain comment
 * or an assignment after an approval does not take the approval back, so unmarked messages are skipped. */
function newestOurs(messages: ReadonlyArray<FlowMessage>, selfIds: ReadonlyArray<string | null | undefined>) {
  let newest: FlowMessage | null = null;
  for (const m of messages) {
    if (m.mark && authoredBy(senderOf(m), selfIds) && (!newest || sentAt(m) > sentAt(newest))) newest = m;
  }
  return newest;
}

/**
 * What a person can do to the whole conversation: its app's toolbar (`conversation-app/`), else its channel's own
 * verbs (`channel_spec.actions`), so a channel's verb never depends on an app. Each action says whether it belongs
 * to an open or an ended conversation. An action whose `done_mark` is the mark on the newest message we sent
 * ("approved") is drawn done instead of as a button.
 */
export function ConversationActions({
  conversation,
  messages = [],
  selfIds = [],
  app,
  onDone,
}: {
  conversation: Conversation;
  /** The conversation's messages, as the view already holds them. */
  messages?: ReadonlyArray<FlowMessage>;
  /** The signed-in account's ids (cloud + local user). */
  selfIds?: ReadonlyArray<string | null | undefined>;
  /** The conversation's app, when it has one. */
  app?: Pick<ConversationAppView, 'shown' | 'press' | 'failure'>;
  onDone?: () => void;
}) {
  const ended = !!conversation.ended_at;
  const toolbar = app?.shown?.toolbar;
  const offers: AppAction[] = (toolbar?.buttons ?? conversation.channel_spec?.actions ?? []).filter((a) => offered(a, ended));
  if (offers.length === 0 && !app?.failure) return null;
  const ours = newestOurs(messages, selfIds);
  const mark = ours?.mark;
  const actions = offers.map((a) =>
    mark && a.done_mark === mark.key ? { ...a, done: { label: mark.label, at: new Date(sentAt(ours)).toISOString() } } : a,
  );
  return (
    <ActionButtons
      actions={actions}
      className="items-end"
      failure={app?.failure}
      run={async (action, words) => {
        if (toolbar) await app!.press(action, words);
        else await conversation.act(action.id, words);
        onDone?.();
      }}
    />
  );
}

/** The muted line under an ended conversation. The composer stays — a reply may reopen it. */
export function ConversationEndedLine({ endedAt }: { endedAt: string | Date | null | undefined }) {
  if (!endedAt) return null;
  const when = formatTimeAgo(endedAt) ?? '';
  return (
    <p data-testid="conversation-ended" className="text-center text-[11px] text-muted-foreground/70">
      <Trans>Ended · {when}</Trans>
    </p>
  );
}
