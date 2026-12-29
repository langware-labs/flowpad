import { diagnosisArrival } from '@sdk';
import { useConversationMessages } from './conversation-messages-query';
import { DiagnosisAvailabilityLine } from './DiagnosisSummary';

/** Under a help request sent before its diagnosis ended: on its way, until the diagnosis lands in the conversation. */
export function RequestDiagnosisStatus({ conversationId }: { conversationId: string }) {
  const messages = useConversationMessages(conversationId);
  return (
    <div className="mt-1.5 text-sm">
      <DiagnosisAvailabilityLine availability={diagnosisArrival(messages)} />
    </div>
  );
}
