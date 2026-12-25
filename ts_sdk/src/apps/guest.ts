/**
 * What a LOCKED nano-app gets under `/sdk/flowpad-sdk.js`: `nano`, `conversationApp`, the DOM builder `h` and
 * `humanizeSeconds`, and nothing that can reach a network. It is bundled alone (`ui/nano-guest-plugin.ts`) and put into the frame by the host, so it
 * must import only files that import no SDK: `ui/tests/unit/nano-layers.test.ts` holds that.
 */
import { humanizeSeconds } from '../utils/duration';
import { h } from '../viewers/dom';
import { APP_ACTION_FAILED, conversationAppOf, NotDone, type ConversationApp } from './conversation-app';
import { mountSlot, nanoApp, type NanoApp } from './nano-core';
import {
  NANO_ERROR_MESSAGE,
  NANO_INPUT_MESSAGE,
  NANO_READY_MESSAGE,
  NANO_SAVE_MESSAGE,
  onHostMessage,
  postToHost,
  THEME_MESSAGE,
  type NanoOpened,
  type NanoSkin,
} from './nano-protocol';

/**
 * A peer connection is a way out that no content policy covers in Chromium. Its constructors go before the app's
 * first script, and so does the one way to get them back, a frame of the app's own: every string that becomes HTML
 * or a `javascript:` address passes here (Trusted Types), and one that would make a frame is refused.
 */
function closePeerConnections(): void {
  const realm = globalThis as Record<string, unknown>;
  delete realm.RTCPeerConnection;
  delete realm.webkitRTCPeerConnection;
  const refuse = (): never => {
    throw new TypeError('A nano-app has no frames of its own');
  };
  type Rule = (text: string, type: string, sink: string) => string;
  (realm.trustedTypes as { createPolicy(name: string, rules: Record<string, Rule>): void } | undefined)?.createPolicy('default', {
    createHTML: (html, _, sink) => (/<([^\s<>]*:)?i?frame\b|<!ENTITY/i.test(html) || /srcdoc/i.test(sink) ? refuse() : html),
    createScript: (script, _, sink) => (/location/i.test(sink) ? refuse() : script),
    createScriptURL: (url) => url,
  });
}
closePeerConnections();

function wear({ theme, dir, tokens }: NanoSkin): void {
  const root = document.documentElement;
  root.classList.toggle('dark', theme === 'dark');
  root.style.colorScheme = theme;
  root.dir = dir;
  for (const [name, value] of Object.entries(tokens)) root.style.setProperty(name, value);
}

/** Say to the host that the app's script failed: an app that stopped must not look like one with nothing to say. */
const failed = (error: unknown) =>
  postToHost({ type: NANO_ERROR_MESSAGE, message: String((error as Error)?.message ?? error) });
window.addEventListener('error', (event) => failed(event.error ?? event.message));
window.addEventListener('unhandledrejection', ({ reason }) => {
  if (!(reason instanceof NotDone)) failed(reason);
  else running?.emit(APP_ACTION_FAILED, { error: reason.message });
});
let running: NanoApp | undefined;

async function start(): Promise<NanoApp> {
  const opened = await new Promise<NanoOpened>((resolve) => {
    const stop = onHostMessage<NanoOpened & { type: string }>(NANO_INPUT_MESSAGE, (data) => {
      stop();
      resolve(data);
    });
    postToHost({ type: NANO_READY_MESSAGE });
  });
  wear(opened.skin);
  onHostMessage<NanoSkin & { type: string }>(THEME_MESSAGE, wear);
  return (running = nanoApp({
    slot: mountSlot(opened.slot),
    input: opened.input,
    saved: opened.saved,
    save: (saved) => Promise.resolve(postToHost({ type: NANO_SAVE_MESSAGE, saved })),
  }));
}

export { h, humanizeSeconds };
export const nano = { start };
export const conversationApp = { start: async (): Promise<ConversationApp> => conversationAppOf(await start()) };
