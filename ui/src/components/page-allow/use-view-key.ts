import { stateKey as appPageKey } from '@sdk/apps/page-key';
import { useEffect, useState } from 'react';
import { probePageKey, vouchedContext } from './probe-page-key';

/**
 * The key a VIEW was opened with by an agent (`STATE_KEY_PARAM`), for an app and for a page by its address. Normally
 * there is none: an app's frame then carries Flowpad's own key, which never changes, so the view keeps one frame however
 * often it is left and returned to, and a page on another port asks for one itself. A key an agent opened it with
 * becomes the view's for its life, once the server vouches for it; one the server does not know is ignored. `checking` holds the frame while the first such key is asked about.
 * `view`: what the key is for. One viewer shows page after page, and a key given to one is never handed to the next.
 */
export function useViewKey(
  dockKey: string | null | undefined,
  view: string,
): { key: string | undefined; checking: boolean } {
  const [held, setHeld] = useState(() => ({ view, key: vouchedContext(dockKey) ? dockKey : undefined }));
  const [refused, setRefused] = useState<string>();
  const own = (held.view === view && held.key) || undefined;
  const candidate = dockKey && dockKey !== appPageKey() && dockKey !== own && dockKey !== refused ? dockKey : null;
  useEffect(() => {
    if (!candidate) return;
    let live = true;
    void probePageKey(candidate)
      .then((answer) => !!answer.probed)
      .catch(() => false)
      .then((known) => live && (known ? setHeld({ view, key: candidate }) : setRefused(candidate)));
    return () => {
      live = false;
    };
  }, [candidate, view]);
  return { key: own, checking: !!candidate && !own };
}
