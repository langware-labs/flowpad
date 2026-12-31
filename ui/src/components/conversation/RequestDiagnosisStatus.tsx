import { DiagnosisAvailability, diagnosisArrival } from '@sdk';
import { diagnosisFoundIn } from '@sdk/entities/flow-message';
import { useConversationMessages } from './conversation-messages-query';
import { DiagnosisAvailabilityLine } from './DiagnosisSummary';

/** Under a help request sent before its diagnosis ended: on its way, until the diagnosis lands in the conversation;
 *  then what it found. */
export function RequestDiagnosisStatus({ conversationId }: { conversationId: string }) {
  const messages = useConversationMessages(conversationId);
  const availability = diagnosisArrival(messages);
  return (
    <div className="mt-1.5 text-sm">
      <DiagnosisAvailabilityLine
        availability={availability}
        found={availability === DiagnosisAvailability.READY ? diagnosisFoundIn(messages) : null}
      />
    </div>
  );
}
