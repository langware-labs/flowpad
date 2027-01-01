import { Trans } from '@lingui/react/macro';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { ActionButtons } from '@src/components/action-buttons/ActionButtons';
import { offered } from '@src/components/conversation-app/offered';
import type { ConversationAppView } from '@src/components/conversation-app/useConversationApp';
import { formatTimeAgo } from '@src/utils/format-time-ago';

/**
 * What a person can do to the whole conversation: its app's toolbar (`conversation-app/`), else its channel's own
 * verbs (`channel_spec.actions`), so a channel's verb never depends on an app.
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
  const toolbar = app?.shown?.toolbar;
  const actions = toolbar ?? offered(conversation.channel_spec?.actions ?? [], !!conversation.ended_at, messages, selfIds);
  if (actions.length === 0 && !app?.failure) return null;
  return (
    <ActionButtons
      actions={actions}
      className="items-end"
      failure={app?.failure}
      run={async (action, words) => {
        if (toolbar) await app.press(action, words);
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
