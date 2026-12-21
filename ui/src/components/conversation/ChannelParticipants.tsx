import type { Conversation } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { SourceChip, channelLabel, useChannelAttribution } from './channel-attribution';

/**
 * A CHANNEL conversation's mark — in the place a Flowpad conversation shows its members and Invite. A channel's
 * people are on that channel, not on the Flowpad roster; who they are, and adding one where the channel can, is
 * the conversation's `ParticipantsLine`. Clicking the mark opens the channel's data source and its connection.
 */
export function ChannelParticipants({ conversation }: { conversation: Conversation }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { attributionForConversation } = useChannelAttribution();
  const attribution = attributionForConversation(conversation);
  const label = attribution?.label || channelLabel(conversation.channel);
  const sourceId = attribution?.sourceId;
  const title = t`This conversation is on ${label}: the people in it are on ${label}, not Flowpad members.`;
  const open = sourceId
    ? () => navigation.openDock(DockPointer.forDataSources({ section: 'source', id: sourceId, tab: null }))
    : undefined;
  const Tag = open ? 'button' : 'span';
  return (
    <Tag
      type={open ? 'button' : undefined}
      onClick={open}
      className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground enabled:cursor-pointer enabled:hover:opacity-80"
      data-testid="channel-participants"
      title={title}
    >
      <SourceChip attribution={attribution} />
    </Tag>
  );
}
