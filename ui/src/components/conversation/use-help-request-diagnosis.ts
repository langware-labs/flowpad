import { useCallback, useEffect, useMemo, useState } from 'react';
import { FlowMessage, type HelpRequestDiagnosis, helpRequestDiagnosis, QueryFilter, QueryRequest } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';

/** A help request's diagnosis state (`help-request-diagnosis`), read on mount and — while the diagnosis still
 *  or its fix runs — again every few seconds until it lands. `reload` reads it now (after Report it). One reader for
 *  every surface that shows it: the diagnosis message's actions and the warning it was started from. A received
 *  request's diagnosis rides in its message's body, which lands later without the state saying so: a body landing
 *  in the conversation reads again. */
export function useHelpRequestDiagnosis(conversationId: string): [HelpRequestDiagnosis | null, () => void] {
  const [state, setState] = useState<HelpRequestDiagnosis | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  const landedRequest = useMemo(
    () =>
      new QueryRequest({
        type: FlowMessage.type,
        name: `bodies-landed:${conversationId}`,
        query: new QueryFilter({
          match: {
            op: '$AND',
            operands: [
              { op: '$EQ', operands: ['conversation_id', conversationId] },
              { op: '$EQ', operands: ['body_downloaded', true] },
            ],
          } as Record<string, unknown>,
        }),
      }),
    [conversationId],
  );
  const { data: landed } = useEntitiesQuery<FlowMessage>(landedRequest, { enabled: !!conversationId });
  const bodiesLanded = landed?.length ?? 0;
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
  }, [conversationId, tick, bodiesLanded]);
  return [state, reload];
}
