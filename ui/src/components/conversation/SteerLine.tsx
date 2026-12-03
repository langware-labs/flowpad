import { useLingui } from '@lingui/react/macro';
import { SteerStatus, type SteerMeta } from '@sdk';
import { AgentCard } from './AgentCard';

/**
 * The internal agent's steer into the support agent's ticket process, as the team conversation shows it: a card in
 * the sender's name saying what was sent to whom and how the delivery ended. The status is all that ever comes
 * back; the support agent's words never do.
 */
export function SteerLine({
  steer,
  senderName,
  senderId,
  text,
  timestamp,
}: {
  steer: SteerMeta;
  senderName: string;
  senderId?: string | null;
  text: string;
  timestamp?: string;
}) {
  const { t } = useLingui();
  const status = {
    [SteerStatus.SENDING]: t`Status: sending`,
    [SteerStatus.RAN]: t`Status: ran`,
    [SteerStatus.HELD]: t`Status: not sent to the customer, a person handles this ticket. The reply comes here as a draft`,
    [SteerStatus.FAILED]: t`Status: not delivered`,
    [SteerStatus.BUSY]: t`Status: the support agent was busy`,
    [SteerStatus.CAPPED]: t`Status: not run, the turn limit for this ticket was reached`,
  }[steer.status];
  return (
    <AgentCard
      senderName={senderName || t`Team agent`}
      senderId={senderId}
      timestamp={timestamp}
      kind={t`Steer → @Support agent`}
      data-testid="steer-line"
      data-status={steer.status}
    >
      {text && <p className="whitespace-pre-wrap text-sm">{text}</p>}
      <span className="text-xs italic text-muted-foreground" data-testid="steer-status">
        {status}
      </span>
    </AgentCard>
  );
}
