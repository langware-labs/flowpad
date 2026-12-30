import { useEffect, useMemo, useState } from 'react';
import { FlowMessage, fsManager } from '@sdk';
import { withStateKey } from '@sdk/apps/page-key';
import { dockPointerForLocalFile } from '@src/components/conversation/attachment-url';
import { STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { NanoFrame } from './NanoFrame';
import { hostSkin } from './skin';

/** A message's key is the same for as long as the backend runs: asked once per message, not once per mount. */
const keys = new Map<string, Promise<string>>();
function appKeyOf(messageId: string): Promise<string> {
  let asked = keys.get(messageId);
  if (!asked) {
    asked = FlowMessage.appKey(messageId);
    keys.set(messageId, asked);
    asked.catch(() => keys.delete(messageId));
  }
  return asked;
}

/**
 * A nano-app (one `.html` file, `ts_sdk/src/apps/nano.ts`) a message of THIS computer carries, shown in place: its
 * `block` slot. When the app asks for its page the file opens in a tab — the host navigates, the app never does.
 *
 * The app is handed ONE thing: the state key of the message that carries it (`FlowMessage.appKey`). The key
 * names the message, and the app reads what it was opened on through it — so the frame loads once the key is
 * here, and the page tab is opened with the same key. `path` is the app file's machine path on this computer.
 */
export function NanoAppFrame({ path, messageId, title }: { path: string; messageId: string; title?: string }) {
  const { navigation } = useDockNavigation();
  // The theme in the address is for the first paint only; a later change is pushed to the frame, so the address —
  // and with it the loaded app — stays the same.
  const [firstTheme] = useState(() => hostSkin().theme);
  const [key, setKey] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    setKey(null);
    void appKeyOf(messageId).then((minted) => current && setKey(minted));
    return () => void (current = false);
  }, [messageId]);
  const src = useMemo(() => {
    const query = new URLSearchParams({ slot: 'block', theme: firstTheme });
    return key ? withStateKey(`${fsManager.getServeUrl(LOCAL_COMPUTE_NODE, path)}?${query}`, key) : undefined;
  }, [path, key, firstTheme]);

  return (
    <NanoFrame
      source={{ mode: 'own', src }}
      slot="block"
      title={title ?? 'App'}
      testId="nano-app-frame"
      className="rounded-md border border-border"
      // The page opens with the same key as the block, so on the same message.
      onOpen={(slot) => slot === 'page' && navigation.openDock(dockPointerForLocalFile(path).withOption(STATE_KEY_PARAM, key))}
    />
  );
}
