/**
 * A nano-app's start: ONE `.html` file that is a whole app (`flow_sdk/core/webapp/nano.py`).
 *
 * The file declares its slots and the host says which one it wants in `?slot=`:
 *
 *   <template data-slot="header">…</template>   one line of text — filled by the backend, never mounted here
 *   <template data-slot="block">…</template>    inside a message or a section
 *   <template data-slot="panel">…</template>    beside what it is about, as tall as the place it is given
 *   <main data-slot="page">…</main>             a tab; the default, and what a bare browser shows
 *
 * `const app = await nano.start()` — theme, the slot mounted, the SDK started, the value it was opened
 * on read, and (in the block slot) its height reported so the host sizes the frame.
 *
 * The STATE KEY is the one thing an opener hands the file (`?state=<key>`): it names what the app was opened
 * on, and the value and what the app saved come from the backend through it. So the same file
 * opens in a message, in a tab, and as a `file://` in a browser — there with `&api=<backend origin>` so it
 * can load this SDK: `await import((new URLSearchParams(location.search).get('api') ?? '') + '/sdk/flowpad-sdk.js')`.
 *
 * This is the app of THIS computer, which gets the SDK. The same file shown locked gets `guest.ts` under the
 * same import, and `nano.start()` there answers the same app, handed everything by its host.
 */
import { sdkConfig } from '../config/index';
import { FlowMessage } from '../entities/flow-message';
import { initSdk } from '../main';
import { askForAccess } from './page-access';
import { stateKey } from './page-key';
import { showPageStateError } from './page-notice';
import { readValue } from '../viewers/kinds';
import { appOption, applyHostTheme } from './host';
import { mountSlot, nanoApp, type NanoApp } from './nano-core';
import { NANO_READY_MESSAGE, postToHost } from './nano-protocol';

export type { NanoApp } from './nano-core';
export * from './nano-protocol';

/** A page the backend does not serve (a file in a browser): its `/sdk/…` sheets are not there, so the backend's are
 *  linked; and with no key in its address it can ask the backend nothing — said in the page, not left blank. */
function asBareFile(): void {
  if (sdkConfig.apiUrl === location.origin) return;
  for (const sheet of document.querySelectorAll<HTMLLinkElement>('link[href^="/sdk/"]')) sheet.href = `${sdkConfig.apiUrl}${sheet.getAttribute('href')}`;
  if (!stateKey()) {
    showPageStateError('missing');
    void askForAccess();
    throw new Error('This page was opened without a state key.');
  }
}

async function start(): Promise<NanoApp> {
  applyHostTheme();
  const slot = mountSlot(appOption('slot'));
  asBareFile();
  await initSdk({ setupWorkspace: false });
  // What the key names carries the value and what the app kept: a message, or the `app.html` an agent showed.
  const data = await FlowMessage.appData();
  const read = data.input ? readValue(data.input) : null;
  postToHost({ type: NANO_READY_MESSAGE });
  return nanoApp({
    slot,
    input: read && { kind: read.kind, value: read.value as Record<string, unknown> },
    saved: data.saved,
    save: (saved) => FlowMessage.saveAppData(saved),
  });
}

export const nano = { start };
