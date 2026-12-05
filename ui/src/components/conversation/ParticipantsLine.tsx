import { Trans } from '@lingui/react/macro';
import { dataContext, type Conversation, type TypeId } from '@sdk';
import { useParticipants, useTrust } from '@src/hooks/use-participants';
import { SourceChip, useChannelAttribution } from './channel-attribution';
import { TrustButton, TrustedCheck, UntrustedBadge } from './trust-marks';

/**
 * Who a conversation is with, one line, the same on every channel: name, address, and the user's
 * trust in each person — a green check, or "untrusted" with an inline Trust. Trust is kept on the
 * person's own machine, so a runtime with no local store or nobody at it (the hub, an agent's box)
 * draws the people without it.
 */
export function ParticipantsLine({ conversation, typeId }: { conversation: Conversation; typeId: TypeId | null }) {
  const showTrust = dataContext.caps.localFiles && dataContext.caps.attended;
  const participants = useParticipants(conversation, typeId, showTrust);
  const { trust } = useTrust();
  const { attributionForConversation } = useChannelAttribution();
  if (!participants.length) return null;
  return (
    <div
      className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-0.5 border-b px-3 py-1 text-xs"
      data-testid="participants-line"
    >
      <span className="text-muted-foreground">
        <Trans>Participants:</Trans>
      </span>
      {conversation.isChannel && <SourceChip attribution={attributionForConversation(conversation)} />}
      {participants.map((p) => (
        <span key={p.key} className="inline-flex min-w-0 items-center gap-1" data-testid="participant">
          <span className="truncate font-medium text-foreground">{p.name}</span>
          {p.address && p.address !== p.name && (
            <span className="truncate text-muted-foreground">&lt;{p.address}&gt;</span>
          )}
          {p.isSelf ? (
            <span className="text-[10px] text-muted-foreground">
              <Trans>you</Trans>
            </span>
          ) : !showTrust ? null : p.trusted ? (
            <TrustedCheck />
          ) : (
            <>
              <UntrustedBadge />
              <TrustButton onTrust={() => trust(p)} />
            </>
          )}
        </span>
      ))}
    </div>
  );
}
