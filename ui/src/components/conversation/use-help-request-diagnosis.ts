import { useCallback, useEffect, useState } from 'react';
import { type HelpRequestDiagnosis, helpRequestDiagnosis } from '@sdk';

/** A help request's diagnosis state (`help-request-diagnosis`), read on mount and — while the diagnosis still
 *  or its fix runs — again every few seconds until it lands. `reload` reads it now (after Report it). One reader for
 *  every surface that shows it: the diagnosis message's actions and the warning it was started from. A caller
 *  whose diagnosis can arrive later without the state saying so (a received request's files landing) passes
 *  `readAgainOn`: a change of it reads again. */
export function useHelpRequestDiagnosis(
  conversationId: string,
  readAgainOn?: unknown,
): [HelpRequestDiagnosis | null, () => void] {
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
  }, [conversationId, tick, readAgainOn]);
  return [state, reload];
}
