/**
 * A page and the Vibe chat it sits beside work on the same thing: the page tells the chat what it shows
 * (`useTellChat`), and reads what the chat put on the process for it (`useChatBeside().context_data`).
 */
import { AgenticProcess, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { useEffect, useMemo, useRef } from 'react';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/** The chat this page is open beside, live; null for a page on its own. */
export function useChatBeside(): AgenticProcess | null {
  const host = useDockNavigation().currentDock?.hostProcessId ?? null;
  const typeId = useMemo(() => (host ? new TypeId(host) : null), [host]);
  const { data } = useEntity<AgenticProcess>(typeId, { watch: true });
  return data ?? null;
}

/** Tells the chat what the page shows (null: nothing yet): at once when the page opens, then whenever the person
 *  pauses. The agent gets it with their next message, and any time from `flow context display`. */
export function useTellChat(chat: AgenticProcess | null, state: object | null): void {
  const shown = JSON.stringify(state);
  const told = useRef<string | null>(null);
  // One write at a time: an older state must not land after a newer one.
  const writes = useRef<Promise<unknown>>(Promise.resolve());
  useEffect(() => {
    if (!chat || shown === 'null') return;
    const tell = () => {
      told.current = chat.id;
      writes.current = writes.current
        .then(() => chat.setDisplayContext(JSON.parse(shown) as Record<string, unknown>))
        .catch((e) => console.error('[useTellChat] could not tell the chat', e));
    };
    if (told.current !== chat.id) return tell();
    const pause = setTimeout(tell, 300);
    return () => clearTimeout(pause);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the process object is new on every update
  }, [chat?.id, shown]);
}
