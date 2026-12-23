import { useCallback, useEffect, useState } from 'react';
import {
  attachmentDataString,
  DIAGNOSIS_FILE,
  type FlowMessage,
  type HelpRequestDiagnosis,
  helpRequestDiagnosis,
  isAttachmentMissing,
} from '@sdk';
import { useConversationMessages } from './conversation-messages-query';

/** The message carries a diagnosis and its file is on this machine. */
const hasDiagnosisFile = (fm: FlowMessage) =>
  !!fm.body_downloaded &&
  (fm.attachment ?? []).some(
    (a) => attachmentDataString(a).split('/').pop() === DIAGNOSIS_FILE && !isAttachmentMissing(fm, a),
  );

/** A help request's diagnosis state (`help-request-diagnosis`), read on mount and — while the diagnosis still
 *  or its fix runs — again every few seconds until it lands. `reload` reads it now (after Report it). One reader for
 *  every surface that shows it: the diagnosis message's actions and the warning it was started from. A received
 *  request's diagnosis is a file of its message, which lands later without the state saying so: while there is no
 *  diagnosis the conversation's messages are watched, and the file landing reads again. */
export function useHelpRequestDiagnosis(conversationId: string): [HelpRequestDiagnosis | null, () => void] {
  const [state, setState] = useState<HelpRequestDiagnosis | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  useEffect(() => {
    if (!conversationId) return;
    let live = true;
    let timer: number | undefined;
    const load = () =>
      helpRequestDiagnosis(conversationId)
        .then((s) => {
          if (!live) return;
          setState(s);
          if (s.state === 'diagnosing' || s.state === 'fixing') timer = window.setTimeout(load, 3000);
        })
        .catch(() => live && setState(null));
    void load();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [conversationId, tick]);

  const landed = useConversationMessages(state && !state.diagnosis ? conversationId : null).some(hasDiagnosisFile);
  useEffect(() => {
    if (landed) reload();
  }, [landed, reload]);
  return [state, reload];
}
